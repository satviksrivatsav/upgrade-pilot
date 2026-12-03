"""Per-change evidence + final status + originals proof (Task 15).

Every applied change maps to a pinned :class:`app.contracts.Evidence` record:
``{breaking_change, citation, usage, confidence, before->after, why_safe,
tests_added, verification_result}``. Nothing is silently dropped; a change with
no matched usage gets a synthesized :class:`Usage` flagged ``unresolved=True``
(line=0 fallback, honest symbol/snippet from ``before``). Evidence is produced
whether verification passed or the run ends ``needs-manual-review``. No
contracts are modified.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from app.checks import original_tests_hash
from app.contracts import (
    AppliedChange,
    BreakingChange,
    Confidence,
    Evidence,
    FailureAnalysis,
    FailureClass,
    MigrationEngineerOutput,
    RunStatus,
    Usage,
    UsageKind,
    VerificationOutput,
    WarningLabel,
)
from app.gitwork import Worktree, gitcmd, original_tree_untouched
from app.secrets import safe_subprocess_env

# ---------------------------------------------------------------- constants

VERIFICATION_PASSED = "passed"
VERIFICATION_FAILED = "failed"
VERIFICATION_NEEDS_MANUAL_REVIEW = "needs-manual-review"

_TEST_PATTERNS = ("test_*.py", "*_test.py")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# statuses surfaced as a warning when computing success-with-warnings
_WARNING_STATUS_VALUES = {
    FailureClass.PRE_EXISTING,
    FailureClass.FLAKY,
    FailureClass.UNRELATED,
}


def _norm_status(value: object) -> str | None:
    """Normalize a retry status (enum or raw string) to its value."""
    if value is None:
        return None
    if isinstance(value, RunStatus):
        return value.value
    val = getattr(value, "value", value)  # enum-like (incl. RetryStatus alias)
    return str(val)


def _norm_confidence(value: object) -> Confidence:
    if isinstance(value, Confidence):
        return value
    if isinstance(value, str):
        try:
            return Confidence(value)
        except ValueError:
            return Confidence.UNVERIFIED
    return Confidence.UNVERIFIED


# ------------------------------------------------------------- usage match


def _norm_path(p: str) -> str:
    s = p.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _match_usage(change: AppliedChange, usages: list[Usage]) -> Usage | None:
    """First usage whose file matches the change file (never silently dropped)."""
    target = _norm_path(change.file)
    for u in usages:
        if _norm_path(u.file) == target:
            return u
    # tolerate absolute-vs-relative reporting
    for u in usages:
        un = _norm_path(u.file)
        if un.endswith("/" + target) or target.endswith("/" + un):
            return u
    return None


def _symbol_from_before(before: str) -> str:
    """Honest symbol name extracted from `before` (no invention)."""
    s = before.strip()
    if _IDENT.fullmatch(s):
        return s
    m = _IDENT.search(s)
    if m:
        return m.group(0)
    return s or "unknown"


def _synthesized_usage(change: AppliedChange) -> Usage:
    """Unresolved fallback usage; line=0; symbol/snippet honest from `before`."""
    return Usage(
        file=change.file,
        line=0,
        symbol=_symbol_from_before(change.before),
        kind=UsageKind.OTHER,
        confidence=Confidence.UNVERIFIED,
        unresolved=True,
        snippet=change.before,
    )


# ----------------------------------------------------------- applied change


def _applied_list(
    applied_changes: list[AppliedChange] | MigrationEngineerOutput | None,
) -> list[AppliedChange]:
    if applied_changes is None:
        return []
    if isinstance(applied_changes, MigrationEngineerOutput):
        return list(applied_changes.applied_changes)
    return [c for c in applied_changes if isinstance(c, AppliedChange)]


# --------------------------------------------------------------- verification


def _per_change_verification_result(
    *,
    explicit: Any,
    index: int,
    needs_manual_review: bool,
    verification: VerificationOutput | None,
) -> str:
    if explicit is not None:
        if isinstance(explicit, list):
            if not explicit:
                pass
            else:
                return str(explicit[min(index, len(explicit) - 1)])
        else:
            return str(explicit)
    if needs_manual_review:
        return VERIFICATION_NEEDS_MANUAL_REVIEW
    if verification is None:
        # cannot honestly claim verification ran
        return VERIFICATION_NEEDS_MANUAL_REVIEW
    if verification.passed:
        return VERIFICATION_PASSED
    return VERIFICATION_FAILED


def _verification_summary(verification: VerificationOutput | None) -> str:
    if verification is None:
        return "no verification result"
    n = len(verification.per_check_results)
    passed_checks = sum(1 for r in verification.per_check_results if r.passed)
    state = "passed" if verification.passed else "failed"
    return f"verification {state} ({passed_checks}/{n} checks passed)"


# --------------------------------------------------------------- build_evidence


def build_evidence(
    applied_changes: list[AppliedChange] | MigrationEngineerOutput | None,
    *,
    breaking_changes: list[BreakingChange] | None = None,
    usages: list[Usage] | None = None,
    verification: VerificationOutput | None = None,
    tests_added: list[str] | None = None,
    confidence: Confidence | str | None = None,
    verification_result: str | list[str] | None = None,
    needs_manual_review: bool = False,
    retry_status: object = None,
    **_: Any,
) -> list[Evidence]:
    """Map applied changes (Task 12) to per-change :class:`Evidence` records.

    ``breaking_change_id`` -> ``BreakingChange.summary`` when provided; citation
    from ``AppliedChange.citation``; usage = matched ``Usage`` (file match) else
    a synthesized ``unresolved`` usage; ``before_after`` = ``"<before> -> <after>"``;
    ``why_safe`` = ``AppliedChange.why`` + verification; ``tests_added`` for this
    change/run; honest per-change ``verification_result``
    (passed/failed/needs-manual-review). Evidence is produced on
    ``needs-manual-review`` too; nothing is silently dropped.
    """
    changes = _applied_list(applied_changes)
    usages_list = list(usages or [])
    tests = list(tests_added or [])
    breaking_map = {b.id: b.summary for b in (breaking_changes or [])}

    nmr = bool(needs_manual_review) or (
        _norm_status(retry_status) == RunStatus.NEEDS_MANUAL_REVIEW.value
    )
    summary = _verification_summary(verification)

    out: list[Evidence] = []
    for i, change in enumerate(changes):
        usage = _match_usage(change, usages_list)
        usage_resolved = usage is not None
        if usage is None:
            usage = _synthesized_usage(change)

        if confidence is not None:
            conf = _norm_confidence(confidence)
        elif usage_resolved:
            conf = usage.confidence
        else:
            conf = Confidence.UNVERIFIED

        vr = _per_change_verification_result(
            explicit=verification_result,
            index=i,
            needs_manual_review=nmr,
            verification=verification,
        )

        breaking = breaking_map.get(change.breaking_change_id) or (
            change.breaking_change_id or "unspecified breaking change"
        )
        why = change.why.strip() or "no rationale provided"
        why_safe = f"{why} {summary}; result={vr}."

        out.append(
            Evidence(
                breaking_change=breaking,
                citation=change.citation,
                usage=usage,
                confidence=conf,
                before_after=f"{change.before} -> {change.after}",
                why_safe=why_safe,
                tests_added=list(tests),
                verification_result=vr,
            )
        )
    return out


# ---------------------------------------------------------------- originals


def _is_test_name(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    return any(fnmatch(base, pat) for pat in _TEST_PATTERNS)


def _blob_bytes(root: Path, commit: str, rel: str) -> bytes | None:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{commit}:{rel}"],
        check=False,
        capture_output=True,
        env=safe_subprocess_env(),
    )
    return proc.stdout if proc.returncode == 0 else None


def _original_tests_at_base(root: Path, base: str) -> tuple[dict[str, bytes], bool]:
    """Test files (test_*.py / *_test.py) at ``base``; rel -> base bytes.

    Returns ``(originals, ok)``. ``ok`` is False if ``ls-tree`` fails or any
    original test at base has unreadable bytes (``git show`` fails): a base read
    failure is NOT silently treated as "no originals, byte-identical". A
    legitimately test-less base returns ``({}, True)`` and remains byte-identical.
    """
    try:
        raw = gitcmd.git_output(root, "ls-tree", "-r", "-z", "--full-tree", base)
    except Exception:  # noqa: BLE001 - base unreadable -> NOT byte-identical; not silent
        return {}, False
    ok = True
    originals: dict[str, bytes] = {}
    for entry in raw.split("\0"):
        if not entry:
            continue
        meta, _, rel = entry.partition("\t")
        if not rel:
            continue
        fields = meta.split()
        if len(fields) < 3 or fields[1] != "blob":
            continue
        if not _is_test_name(rel):
            continue
        data = _blob_bytes(root, base, rel)
        if data is None:
            # original test at base whose bytes cannot be read -> NOT silent
            ok = False
            continue
        originals[rel] = data
    return originals, ok


def _originals_byte_identical(root: Path, originals: dict[str, bytes]) -> bool:
    for rel, base_bytes in originals.items():
        p = root / rel
        if not p.is_file():
            return False
        try:
            if p.read_bytes() != base_bytes:
                return False
        except OSError:
            return False
    return True


def _hash_originals(originals: dict[str, bytes]) -> str:
    """SHA-256 over sorted originals, matching app.checks ordering (sorted)."""
    h = hashlib.sha256()
    for rel in sorted(originals):
        h.update(originals[rel])
    return h.hexdigest()


def _hash_originals_via_checks(originals: dict[str, bytes]) -> str:
    """Use :func:`app.checks.original_tests_hash` on a dir of ONLY originals."""
    if not originals:
        return _hash_originals({})
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, data in originals.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return original_tests_hash(root)


def _current_originals(root: Path, originals: dict[str, bytes]) -> dict[str, bytes]:
    cur: dict[str, bytes] = {}
    for rel in originals:
        p = root / rel
        try:
            cur[rel] = p.read_bytes() if p.is_file() else b""
        except OSError:
            cur[rel] = b""
    return cur


def _tests_added(root: Path, base_originals: dict[str, bytes]) -> list[str]:
    """Test files present in the worktree that were not originals at base."""
    added: list[str] = []
    for pattern in _TEST_PATTERNS:
        for f in root.rglob(pattern):
            try:
                rel = f.relative_to(root).as_posix()
            except ValueError:
                continue
            if ".venv" in Path(rel).parts or ".git" in Path(rel).parts:
                continue
            if rel in base_originals:
                continue
            if not f.is_file():
                continue
            added.append(rel)
    return sorted(set(added))


def originals_proof(
    worktree: Worktree | str | Path,
    *,
    base: str | None = None,
    repo: object = None,
    original_tests_hash_baseline: str | None = None,
    original_tests_hash_current: str | None = None,
    tests_added: list[str] | tuple[str, ...] | None = None,
    per_attempt_commits: list[str] | tuple[str, ...] | None = None,
    verification: VerificationOutput | None = None,
    **_: Any,
) -> dict[str, Any]:
    """Originals byte-identical + original-checkout-untouched proof (no silent).

    Original tests = test files at ``base`` (default worktree commit). Added
    NEW test files are allowed; originals must be present + byte-identical.
    Re-checks ``app.gitwork.original_tree_untouched`` and hashes via
    ``app.checks.original_tests_hash``. Uses ``app.gitwork.gitcmd``; honors
    ``app.verification`` semantics (only originals checked; added tests OK).
    """
    root = Path(getattr(worktree, "path", worktree)).resolve()
    wt_repo = repo or getattr(worktree, "repo", None) or root
    base_ref = base or getattr(worktree, "commit", None) or _rev_parse(root, "HEAD")

    originals, base_readable = _original_tests_at_base(root, base_ref)
    # base read failure -> NOT byte-identical; originals-modified; not silent
    byte_identical = bool(base_readable) and _originals_byte_identical(root, originals)

    cur = _current_originals(root, originals)
    baseline_hash = (
        original_tests_hash_baseline
        if original_tests_hash_baseline is not None
        else _hash_originals_via_checks(originals)
    )
    current_hash = (
        original_tests_hash_current
        if original_tests_hash_current is not None
        else _hash_originals_via_checks(cur)
    )

    try:
        tree_untouched = original_tree_untouched(wt_repo)
    except Exception:  # noqa: BLE001 - untouched check failed -> not untouched
        tree_untouched = False

    added = sorted(set(tests_added or []) | set(_tests_added(root, originals)))
    originals_intact = bool(tree_untouched) and byte_identical

    return {
        "original_tree_untouched": bool(tree_untouched),
        "originals_byte_identical": byte_identical,
        "original_tests_hash_baseline": baseline_hash,
        "original_tests_hash_current": current_hash,
        "originals_modified": (not byte_identical),
        "originals_intact": originals_intact,
        "tests_added": list(added),
        "per_attempt_commits": list(per_attempt_commits or []),
    }


def _rev_parse(root: Path, ref: str) -> str:
    try:
        return gitcmd.git_output(root, "rev-parse", ref)
    except Exception:  # noqa: BLE001 - rev-parse failed; return ref unchanged
        return ref


# ------------------------------------------------------------- warning label


def warning_label(
    kind: str, message: str, details: dict[str, object] | None = None
) -> WarningLabel:
    """Persistent :class:`WarningLabel` builder; nothing is silently swallowed."""
    return WarningLabel(kind=kind, message=message, details=dict(details or {}))


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, FailureAnalysis):
        return value.model_dump(mode="json")
    if isinstance(value, WarningLabel):
        return value.model_dump(mode="json")
    if isinstance(value, Usage):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="json")
        except Exception:  # noqa: BLE001 - honest string fallback
            return str(value)
    return str(value)


def _pre_existing_list(items: list[FailureAnalysis] | None) -> list[Any]:
    return [_jsonable(x) for x in (items or [])]


def persistent_warning(
    *,
    status: RunStatus,
    pre_existing: list[FailureAnalysis] | None,
    unresolved: list[str] | None,
    needs_manual_review: bool,
    originals_proof: dict[str, Any],
    warnings: list[WarningLabel] | None,
    tests_added: list[str] | None,
    recommended_manual_fixes: list[str] | None,
) -> WarningLabel:
    """The always-present persistent warning label.

    Contents include pre-existing + unresolved + needs-manual-review + originals
    proof + accurate status. No silent anything.
    """
    pre = _pre_existing_list(pre_existing)
    unr = list(unresolved or [])
    others = [w.model_dump(mode="json") for w in (warnings or [])]
    details = {
        "status": status.value,
        "pre_existing": pre,
        "pre_existing_count": len(pre),
        "unresolved": unr,
        "unresolved_count": len(unr),
        "needs_manual_review": bool(needs_manual_review),
        "originals_proof": _jsonable(originals_proof),
        "originals_byte_identical": originals_proof.get("originals_byte_identical"),
        "originals_modified": originals_proof.get("originals_modified"),
        "original_tree_untouched": originals_proof.get("original_tree_untouched"),
        "originals_are_byte_identical_proven": (
            originals_proof.get("originals_byte_identical") is True
            and originals_proof.get("originals_modified") is False
        ),
        "tests_added": list(tests_added or []),
        "recommended_manual_fixes": list(recommended_manual_fixes or []),
        "warnings": others,
        "warning_count": len(others),
        "no_silent_anything": True,
    }
    message = (
        f"status={status.value}; "
        f"pre-existing={len(pre)} (not blocking, not counted as regression, "
        f"never hidden); unresolved={len(unr)}; "
        f"needs-manual-review={bool(needs_manual_review)}; "
        f"originals-byte-identical={details['originals_byte_identical']}; "
        f"originals-modified={details['originals_modified']}; "
        f"original-tree-untouched={details['original_tree_untouched']}"
    )
    return warning_label("persistent-warning", message, details)


# ------------------------------------------------------------ determine_status


def determine_status(
    verification: VerificationOutput | None,
    *,
    retry_status: object = None,
    extra_warnings: list[WarningLabel] | list[object] | None = None,
    unresolved: list[object] | None = None,
    c_strict: bool = False,
    originals_intact: bool = True,
    original_suite_green_after: bool | None = None,
    needs_manual_review: bool = False,
    pre_existing: list[FailureAnalysis] | None = None,
    proceed_with_pre_existing: bool = True,
) -> RunStatus:
    """Final :class:`RunStatus` per Q11.1; needs-manual-review never success.

    needs-manual-review (incl. Task 14 ``RetryStatus.NEEDS_MANUAL_REVIEW``,
    originals not intact, c-strict original-suite-green-after failure,
    verification not passed) -> ``NEEDS_MANUAL_REVIEW``; then
    ``SUCCESS_WITH_WARNINGS`` if any warnings/pre-existing/unresolved/flaky/
    unrelated surfaced; else ``SUCCESS``. Pre-existing (baseline) failures are
    not blocking, not counted as regression; ``proceed_with_pre_existing``
    records the Q11 modal choice: **abort (proceed_with_pre_existing=False) with
    pre-existing -> ``CANCELLED``**; **proceed -> ``SUCCESS_WITH_WARNINGS``**.
    ``error`` is not produced here. c-strict (default off) additionally requires
    original-suite-green-after + originals byte-identical.
    """
    verification_failed = verification is None or not verification.passed
    retry_nmr = _norm_status(retry_status) == RunStatus.NEEDS_MANUAL_REVIEW.value

    nmr = bool(needs_manual_review)
    nmr = nmr or retry_nmr
    nmr = nmr or (not originals_intact)
    nmr = nmr or verification_failed
    # c-strict: require original-suite-green-after AND originals byte-identical
    if c_strict and (not originals_intact or original_suite_green_after is not True):
        nmr = True
    if nmr:
        return RunStatus.NEEDS_MANUAL_REVIEW

    # collect everything surfaced (no silent anything)
    surfaced: list[Any] = list(extra_warnings or [])
    surfaced.extend(unresolved or [])
    surfaced.extend(pre_existing or [])
    if verification is not None:
        surfaced.extend(verification.warnings or [])
        surfaced.extend(verification.pre_existing or [])
        for fa in verification.failure_analysis or []:
            if fa.classification in _WARNING_STATUS_VALUES:
                surfaced.append(fa)

    has_pre_existing = bool(pre_existing) or (
        verification is not None and bool(verification.pre_existing)
    )
    # Q11 pre-existing-failures modal: pre-existing is NOT blocking and NOT
    # counted as regression; **abort -> cancelled**; **proceed -> continue**.
    # proceeding past pre-existing yields success-with-warnings.
    if has_pre_existing and not proceed_with_pre_existing:
        # caller aborted at the Q11 pre-existing modal
        return RunStatus.CANCELLED
    # pre-existing is not blocking; not counted as regression; proceed -> warnings

    if surfaced or has_pre_existing:
        return RunStatus.SUCCESS_WITH_WARNINGS
    return RunStatus.SUCCESS
