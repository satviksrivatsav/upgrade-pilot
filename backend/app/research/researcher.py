"""Release Researcher (Task 10).

Fetches official migration guide + changelog + release notes (web; project repo;
PyPI) via httpx, extracts ``breaking_changes`` with traceable citations, merges
the mechanical API diff (Task 9), surfaces conflicts, caches fetches, and
degrades gracefully offline. No LLM-memory-as-evidence: every breaking change
carries a citation; no-official-guide falls back to changelog + mechanical diff
+ signature-change inference. Nothing is silently skipped.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.apidiff import APIDiff, diff_api, download_version, public_api
from app.contracts import (
    BreakingChange,
    Citation,
    Direction,
    ReleaseResearchOutput,
    WarningLabel,
)

PYPI_JSON = "https://pypi.org/pypi/{dep}/json"

_BREAKING_SUBSECTION = re.compile(r"breaking|removed|incompatible", re.IGNORECASE)
_CHANGED_SUBSECTION = re.compile(r"changed|deprecat", re.IGNORECASE)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*)$")
_KEYWORD = re.compile(
    r"breaking change|removed|no longer|renamed|deprecated|deprecat|incompatible",
    re.IGNORECASE,
)
_BACKTICK = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*)`")

_CHANGELOG_KEY = re.compile(
    r"changelog|change.?log|history|news|changes", re.IGNORECASE
)
_GUIDE_KEY = re.compile(r"migration|upgrad|guide|doc|documentation", re.IGNORECASE)
_RELEASE_KEY = re.compile(r"release|news", re.IGNORECASE)
_SOURCE_KEY = re.compile(r"source|repo|repository|github|code", re.IGNORECASE)


def _now() -> str:
    return datetime.now(UTC).isoformat()


# -- HTTP + cache ------------------------------------------------------------


def _cache_path(cache_dir: Path, url: str) -> Path:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    return cache_dir / "http" / digest


def _fetch(client: httpx.Client, url: str, cache_dir: Path) -> str | None:
    """Fetch ``url`` text, writing to cache; on network error try cache; None if both fail."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = _cache_path(cache_dir, url)
    try:
        resp = client.get(url, timeout=15)
        resp.raise_for_status()
        body = resp.text
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(body, encoding="utf-8")
        return body
    except httpx.HTTPError, OSError:
        if cache_file.is_file():
            try:
                return cache_file.read_text(encoding="utf-8")
            except OSError:
                return None
        return None


# -- source discovery --------------------------------------------------------


def _project_urls(pypi: dict) -> list[tuple[str, str]]:
    """Return [(kind_label, url)] from PyPI project_urls + home_page."""
    out: list[tuple[str, str]] = []
    info = pypi.get("info", {}) or {}
    urls = info.get("project_urls", {}) or {}
    if isinstance(urls, dict):
        for label, url in urls.items():
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                out.append((str(label), url))
    home = info.get("home_page") or info.get("package_url")
    if isinstance(home, str) and home.startswith(("http://", "https://")):
        out.append(("homepage", home))
    return out


def _pick(urls: list[tuple[str, str]], pattern: re.Pattern[str]) -> list[str]:
    return [u for label, u in urls if pattern.search(label) or pattern.search(u)]


def _pypi_page_url(dep: str) -> str:
    return PYPI_JSON.format(dep=re.sub(r"[^A-Za-z0-9._-]", "", dep))


# -- breaking change extraction ----------------------------------------------


def _classify_kind(text: str) -> str:
    t = text.lower()
    if "remov" in t:
        return "removed"
    if "renam" in t:
        return "renamed"
    if "deprecat" in t:
        return "deprecated"
    if "no longer" in t or "chang" in t:
        return "changed"
    if "incompatible" in t:
        return "changed"
    return "other"


def _extract_symbols(text: str) -> list[str]:
    return _BACKTICK.findall(text)


def _extract_breaking_changes(
    text: str,
    *,
    source_kind: str,
    url: str,
    version: str,
    accessed_at: str,
    dep: str,
    affected_versions: list[str],
    citation_kind: str,
) -> list[BreakingChange]:
    """Extract breaking changes from markdown/text, keeping only breaking sections + keyword lines."""
    changes: list[BreakingChange] = []
    lines = text.splitlines()
    in_breaking = False
    in_changed = False
    n = 0

    def add(
        summary: str,
        kind: str,
        line_no: int,
        snippet: str,
        *,
        verified_mech: bool = False,
    ) -> None:
        nonlocal n
        summary = summary.strip().strip("-*+").strip()
        if not summary or len(summary) < 3:
            return
        n += 1
        changes.append(
            BreakingChange(
                id=f"{dep}-{kind}-{n}",
                summary=summary,
                affected_versions=list(affected_versions),
                source=source_kind,
                citation=Citation(
                    url_or_path=url,
                    kind=citation_kind,
                    version=version,
                    snippet=snippet.strip()[:300],
                    accessed_at=accessed_at,
                ),
                kind=kind,
            )
        )

    for i, line in enumerate(lines):
        h = _HEADING.match(line)
        if h:
            title = h.group(2).strip()
            level = len(h.group(1))
            if level <= 2:
                in_breaking = False
                in_changed = False
            else:
                in_breaking = bool(_BREAKING_SUBSECTION.search(title))
                in_changed = bool(_CHANGED_SUBSECTION.search(title)) and not in_breaking
            continue
        bullet = _BULLET.match(line)
        if bullet:
            content = bullet.group(1).strip()
            if in_breaking or in_changed or _KEYWORD.search(content):
                add(content, _classify_kind(content), i, line)
            continue
        # plain keyword line outside bullets (for migration guides w/o bullets)
        stripped = line.strip()
        if stripped and _KEYWORD.search(stripped) and not in_breaking:
            # avoid double-counting headers
            add(stripped, _classify_kind(stripped), i, stripped)
    return changes


def _mechanical_changes(
    mech: APIDiff, accessed_at: str, version: str
) -> list[BreakingChange]:
    out: list[BreakingChange] = []
    url = f"mechanical-diff:{mech.dep}@{mech.to_version}"

    def cite(snippet: str) -> Citation:
        return Citation(
            url_or_path=url,
            kind="mechanical",
            version=version,
            snippet=snippet[:300],
            accessed_at=accessed_at,
        )

    def add(symbol: str, kind: str, summary: str, snippet: str) -> None:
        out.append(
            BreakingChange(
                id=f"{mech.dep}-mech-{kind}-{symbol}",
                summary=summary,
                affected_versions=[mech.from_version, mech.to_version],
                source="mechanical",
                citation=cite(snippet),
                kind=kind,
            )
        )

    for sym in mech.removed:
        add(sym, "removed", f"`{sym}` removed", sym)
    for sym, (before, after) in mech.changed.items():
        add(
            sym,
            "changed-signature",
            f"`{sym}` signature changed: {before} -> {after}",
            f"{before} -> {after}",
        )
    for sym, (before, after) in mech.changed_defaults.items():
        add(
            sym,
            "changed-default",
            f"`{sym}` default changed: {before} -> {after}",
            f"{before} -> {after}",
        )
    for sym, msg in mech.deprecated.items():
        add(sym, "deprecated", f"`{sym}` deprecated: {msg}", msg)
    return out


def _symbol_in_mech(symbol: str, mech_names: set[str]) -> bool:
    s = symbol.lower()
    return any(
        s == m.lower() or m.lower().endswith("." + s) or s in m.lower()
        for m in mech_names
    )


def _detect_conflicts(
    documented: list[BreakingChange], mech: APIDiff | None
) -> list[WarningLabel]:
    """Surface disagreement between documented breaking changes and mechanical diff."""
    if mech is None:
        return []
    conflicts: list[WarningLabel] = []
    mech_removed_changed = (
        {m.lower() for m in mech.removed}
        | {m.lower() for m in mech.changed}
        | {m.lower() for m in mech.changed_defaults}
        | {m.lower() for m in mech.deprecated}
    )
    mech_tail = {m.split(".")[-1].lower() for m in mech_removed_changed}
    mech_all = mech_removed_changed | mech_tail
    doc_symbols: set[str] = set()
    for bc in documented:
        if bc.source == "mechanical":
            continue
        syms = _extract_symbols(bc.summary)
        doc_symbols.update(s.lower() for s in syms)
        # documented removal/change of symbol not in mechanical diff -> conflict
        if bc.kind in (
            "removed",
            "changed-signature",
            "changed",
            "changed-default",
            "renamed",
            "deprecated",
        ):
            for sym in syms:
                if not _symbol_in_mech(sym, mech_all):
                    conflicts.append(
                        WarningLabel(
                            kind="conflict",
                            message=f"documented breaking change mentions `{sym}` but mechanical diff does not flag it",
                            details={
                                "symbol": sym,
                                "documented_kind": bc.kind,
                                "source": bc.source,
                            },
                        )
                    )
    # mechanical removal/change not documented -> conflict
    for name in sorted(mech_all):
        if (
            name
            and name not in doc_symbols
            and not any(name.endswith("." + s) for s in doc_symbols)
            and not any(name in w.message.lower() for w in conflicts)
        ):
            conflicts.append(
                WarningLabel(
                    kind="conflict",
                    message=f"mechanical diff flags `{name}` but no documented breaking change mentions it",
                    details={"symbol": name},
                )
            )
    return conflicts


# -- mechanical diff (Task 9) ------------------------------------------------


def _mechanical_diff(
    dep: str, from_version: str, to_version: str, client: httpx.Client | None = None
) -> APIDiff | None:
    """Compute Task 9 mechanical diff between two versions; None if offline/unavailable."""
    try:
        cur_dir = download_version(dep, from_version)
        tgt_dir = download_version(dep, to_version)
    except Exception:  # noqa: BLE001 - mechanical diff is best-effort; offline flagged
        return None
    if not cur_dir or not tgt_dir:
        return None
    try:
        current = public_api(cur_dir, dep, from_version)
        target = public_api(tgt_dir, dep, to_version)
        return diff_api(current, target)
    except Exception:  # noqa: BLE001 - never let mechanical analysis block research
        return None


# -- public API --------------------------------------------------------------


def research(
    dep: str,
    from_version: str,
    to_version: str,
    direction: Direction,
    *,
    client: httpx.Client | None = None,
    cache_dir: str | Path | None = None,
    offline: bool = False,
    skip_mechanical: bool = False,
) -> ReleaseResearchOutput:
    """Research the breaking changes for ``dep`` ``from_version`` -> ``to_version``.

    Fetches official migration guide + changelog + release notes + PyPI
    metadata, extracts breaking changes with citations, merges the Task 9
    mechanical diff, surfaces conflicts + gaps, caches, and degrades offline.
    """
    owns_client = client is None
    client = client or httpx.Client(follow_redirects=True)
    cache = (
        Path(cache_dir)
        if cache_dir is not None
        else Path.home() / ".cache" / "upgradepilot" / "research"
    )
    accessed_at = _now()
    warnings: list[WarningLabel] = []
    gaps: list[str] = []
    citations: list[Citation] = []
    documented: list[BreakingChange] = []
    affected = [from_version, to_version]

    # --- PyPI metadata + source discovery ---
    pypi_url = _pypi_page_url(dep)
    pypi_text = None if offline else _fetch(client, pypi_url, cache)
    pypi: dict = {}
    if pypi_text:
        try:
            pypi = json.loads(pypi_text)
        except json.JSONDecodeError, ValueError:
            pypi = {}
    urls = _project_urls(pypi)
    pypi_version = (pypi.get("info", {}) or {}).get("version", to_version)
    if pypi_text:
        citations.append(
            Citation(
                url_or_path=pypi_url,
                kind="pypi",
                version=str(pypi_version),
                snippet=f"PyPI metadata for {dep}",
                accessed_at=accessed_at,
            )
        )
    else:
        warnings.append(
            WarningLabel(
                kind="offline",
                message=f"could not reach PyPI for {dep}; source discovery limited (offline/cached)",
                details={"url": pypi_url},
            )
        )
        gaps.append(
            f"PyPI metadata for {dep} unavailable (offline); cannot confirm sources"
        )

    changelog_urls = _pick(urls, _CHANGELOG_KEY)
    guide_urls = _pick(urls, _GUIDE_KEY)
    release_urls = _pick(urls, _RELEASE_KEY)
    repo_urls = _pick(urls, _SOURCE_KEY)

    # no-official-guide detection
    has_guide = bool(changelog_urls or guide_urls or release_urls)
    if not has_guide:
        warnings.append(
            WarningLabel(
                kind="no-official-guide",
                message="no official migration guide / changelog found; falling back to mechanical diff + signature-change inference",
                details={"dep": dep},
            )
        )
        gaps.append(
            "no official migration guide found; breaking changes inferred from mechanical diff where possible"
        )

    # --- fetch + extract from sources ---
    sources: list[tuple[str, str, str]] = []  # (source_kind, citation_kind, url)
    for u in guide_urls:
        sources.append(("migration-guide", "migration-guide", u))
    for u in changelog_urls:
        sources.append(("changelog", "changelog", u))
    for u in release_urls:
        sources.append(("release-notes", "release-notes", u))
    # common changelog locations on a project repo
    for u in repo_urls[:1]:
        sources.append(("changelog", "changelog", u.rstrip("/") + "/CHANGELOG.md"))

    for source_kind, citation_kind, url in sources:
        if offline:
            text = _fetch(
                client, url, cache
            )  # cache-only effectively; but offline flag handled by caller
        else:
            text = _fetch(client, url, cache)
        if not text:
            warnings.append(
                WarningLabel(
                    kind="offline",
                    message=f"could not fetch {source_kind} at {url} (offline/cached/missing)",
                    details={"url": url, "source_kind": source_kind},
                )
            )
            gaps.append(f"{source_kind} unavailable at {url}")
            continue
        extracted = _extract_breaking_changes(
            text,
            source_kind=source_kind,
            url=url,
            version=to_version,
            accessed_at=accessed_at,
            dep=dep,
            affected_versions=affected,
            citation_kind=citation_kind,
        )
        documented.extend(extracted)
        citations.append(
            Citation(
                url_or_path=url,
                kind=citation_kind,
                version=to_version,
                snippet=(extracted[0].summary if extracted else text[:200]),
                accessed_at=accessed_at,
            )
        )

    # --- mechanical diff (Task 9) ---
    mech: APIDiff | None = None
    if not skip_mechanical and not offline:
        mech = _mechanical_diff(dep, from_version, to_version, client)
    api_diff: dict[str, object] = {"source": "mechanical"}
    if mech is not None:
        api_diff["mechanical"] = mech.model_dump()
        api_diff["offline"] = False
        documented.extend(_mechanical_changes(mech, accessed_at, to_version))
        citations.append(
            Citation(
                url_or_path=f"mechanical-diff:{dep}",
                kind="mechanical",
                version=to_version,
                snippet="Task 9 mechanical API diff",
                accessed_at=accessed_at,
            )
        )
    else:
        api_diff["mechanical"] = None
        api_diff["offline"] = True
        warnings.append(
            WarningLabel(
                kind="mechanical-unavailable",
                message="mechanical API diff unavailable (offline/unsupported); breaking changes from prose only, unverified",
                details={"dep": dep},
            )
        )
        gaps.append(
            "mechanical API diff unavailable; mechanical+verification outrank prose not satisfied"
        )

    # --- conflicts + confidence ---
    conflicts = _detect_conflicts(documented, mech)
    warnings.extend(conflicts)
    for c in conflicts:
        gaps.append(c.message)

    if not documented:
        gaps.append(
            "no breaking changes extracted from any source; verify manually (no-official-guide fallback)"
        )

    # offline flag
    if offline or (not pypi_text and not documented and not mech):
        warnings.append(
            WarningLabel(
                kind="offline",
                message="operating offline; results may be incomplete",
                details={},
            )
        )
        gaps.append("offline mode: no network; results flagged as incomplete")

    if owns_client:
        client.close()

    # de-dup gaps preserving order
    seen: set[str] = set()
    uniq_gaps: list[str] = []
    for g in gaps:
        if g not in seen:
            seen.add(g)
            uniq_gaps.append(g)

    return ReleaseResearchOutput(
        dep=dep,
        from_version=from_version,
        to_version=to_version,
        direction=direction,
        breaking_changes=documented,
        citations=citations,
        api_diff=api_diff,
        gaps=uniq_gaps,
        warnings=warnings,
    )
