"""Current version, declared dependencies, and index-backed available versions."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from importlib.metadata import distributions
from pathlib import Path
from typing import Self

from app.uv.command import as_worktree_path
from app.uv.errors import UvError
from app.uv.lockfile import lock_versions
from app.uv.models import Dependency
from app.uv.names import normalize, require_name
from app.uv.pyproject import (
    configured_index,
    declared_requirements,
    parse_requirement,
    read_pyproject,
)


class AvailableVersions(list[str]):
    """Version list used by the target dropdown; ``cached`` flags offline fallback."""

    def __new__(
        cls,
        versions=(),
        *,
        cached: bool = False,
        index: str = "",
        error: str = "",
    ) -> Self:
        obj = super().__new__(cls, versions)
        obj.cached = cached
        obj.index = index
        obj.error = error
        return obj


def _vkey(version: str) -> tuple[int, ...]:
    core = version.split("+", 1)[0].split("!", 1)[-1]
    parts: list[int] = []
    for token in re.split(r"[.\-_]", core):
        match = re.match(r"^(\d+)", token)
        if not match:
            break
        parts.append(int(match.group(1)))
    return tuple(parts or (0,))


def _compare(left: str, right: str) -> int:
    a, b = _vkey(left), _vkey(right)
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return (a > b) - (a < b)


_CHECKS = {
    "==": lambda c: c == 0,
    "!=": lambda c: c != 0,
    ">=": lambda c: c >= 0,
    "<=": lambda c: c <= 0,
    ">": lambda c: c > 0,
    "<": lambda c: c < 0,
}


def satisfies(version: str, specifier: str) -> bool:
    """Conservative check for the common ``== != >= <= > < ~=`` specifiers."""
    for clause in specifier.split(","):
        clause = clause.strip()
        if not clause:
            continue
        match = re.fullmatch(r"(==|!=|>=|<=|~=|>|<)\s*([^\s]+)", clause)
        if not match:
            raise UvError(f"unsupported version specifier: {specifier!r}")
        operator, target = match.groups()
        comparison = _compare(version, target)
        if operator == "==" and target.endswith(".*"):
            if not version.startswith(target[:-1]):
                return False
        elif operator == "~=":
            upper = target.rsplit(".", 1)
            upper[-1] = str(int(upper[-1]) + 1)
            if comparison < 0 or _compare(version, ".".join(upper)) >= 0:
                return False
        elif not _CHECKS[operator](comparison):
            return False
    return True


def installed_version(worktree: str | Path, dep: str) -> str | None:
    """Read the installed version from the worktree's ``.venv`` (no network)."""
    venv = as_worktree_path(worktree) / ".venv"
    if not venv.is_dir():
        return None
    sites = [str(p) for p in venv.glob("lib/python*/site-packages")]
    sites += [str(p) for p in venv.glob("Lib/site-packages")]
    if not sites:
        return None
    key = normalize(require_name(dep))
    for dist in distributions(path=sites):
        name = dist.metadata.get("Name")
        if name and normalize(name) == key:
            return dist.version
    return None


def read_current_version(worktree: str | Path, dep: str) -> str:
    """Locked version for ``dep``, validated against manifest and installed bytes."""
    wt = as_worktree_path(worktree)
    name = require_name(dep)
    key = normalize(name)
    _path, _text, data = read_pyproject(wt)
    declared = [
        (group, parse_requirement(req))
        for group, req in declared_requirements(data)
        if normalize(parse_requirement(req)[0]) == key
    ]
    if not declared:
        raise UvError(f"{name} is not declared in pyproject.toml")
    locked = lock_versions(wt).get(key)
    if locked is None:
        raise UvError(f"{name} has no entry in uv.lock; run `uv lock` first")
    for group, (_dname, _extras, specifier) in declared:
        if specifier and not satisfies(locked, specifier):
            raise UvError(
                f"uv.lock version {locked} does not satisfy declared specifier "
                f"{specifier!r} for {name} ({group})"
            )
    installed = installed_version(wt, name)
    if installed is None:
        raise UvError(
            f"{name} is not installed in {wt / '.venv'}; run sync(worktree) first"
        )
    if installed != locked:
        raise UvError(
            f"installed {name} {installed} does not match uv.lock version {locked}"
        )
    return locked


def list_dependencies(
    worktree: str | Path, targets: dict[str, str] | None = None
) -> list[Dependency]:
    """All declared deps (runtime, every group, every extra) with lock versions."""
    wt = as_worktree_path(worktree)
    _path, _text, data = read_pyproject(wt)
    locked = lock_versions(wt)
    wanted = {normalize(k): v for k, v in (targets or {}).items()}
    deps: list[Dependency] = []
    for group, requirement in declared_requirements(data):
        name, extras, specifier = parse_requirement(requirement)
        key = normalize(name)
        version = locked.get(key, "")
        deps.append(
            Dependency(
                name=name,
                version=version,
                specifier=specifier,
                group=group,
                extras=extras,
                already_at_target=key in wanted and wanted[key] == version,
            )
        )
    return sorted(deps, key=lambda d: (d.name, d.group))


class _SimpleLinks(HTMLParser):
    """Collect non-yanked versions from a PEP 503 simple-index page."""

    def __init__(self) -> None:
        super().__init__()
        self.versions: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attributes = dict(attrs)
        if "yanked" in attributes or attributes.get("data-yanked") is not None:
            return
        href = attributes.get("href") or ""
        filename = urllib.parse.unquote(
            urllib.parse.urlparse(href).path.rsplit("/", 1)[-1]
        )
        version = _version_from_filename(filename)
        if version:
            self.versions.append(version)


def _version_from_filename(filename: str) -> str:
    for extension in (".tar.gz", ".tar.bz2", ".whl", ".zip", ".tar"):
        if filename.endswith(extension):
            filename = filename[: -len(extension)]
            break
    for part in filename.split("-")[1:]:
        if part and (part[0].isdigit() or part[0] == "v"):
            return part
    return ""


def _cached_versions(dep: str) -> list[str]:
    """Read cached wheel/sdist filenames from uv's cache (offline fallback)."""
    root = Path(os.environ.get("UV_CACHE_DIR") or Path.home() / ".cache" / "uv")
    key = normalize(dep)
    out: set[str] = set()
    for pattern in (f"wheels-v*/**/{key}", f"sdists-v*/**/{key}"):
        for folder in root.glob(pattern):
            if not folder.is_dir():
                continue
            for artifact in folder.iterdir():
                version = artifact.name.split("-", 1)[0]
                if version and (version[0].isdigit() or version[0] == "v"):
                    out.add(version)
    return sorted(out, key=_vkey, reverse=True)


def list_available_versions(
    dep: str,
    index: str | None = None,
    worktree: str | Path | None = None,
) -> AvailableVersions:
    """Versions from the configured index for the target dropdown.

    Network failures never raise: cached versions are returned with ``cached=True``
    and the reason in ``error`` so the UI can flag them.
    """
    name = require_name(dep)
    base = configured_index(worktree, index)
    normalized_index = base.rstrip("/") or base
    is_pypi = normalized_index == "https://pypi.org/simple"
    url = (
        f"https://pypi.org/pypi/{normalize(name)}/json"
        if is_pypi
        else f"{normalized_index}/{normalize(name)}/"
    )
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            body = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        cached = _cached_versions(name)
        return AvailableVersions(
            cached, cached=True, index=normalized_index, error=str(exc)
        )
    if is_pypi:
        releases = json.loads(body).get("releases", {}) or {}
        versions = [
            version
            for version, files in releases.items()
            if not any(isinstance(f, dict) and f.get("yanked") for f in (files or []))
        ]
    else:
        parser = _SimpleLinks()
        parser.feed(body)
        versions = parser.versions
    return AvailableVersions(
        sorted(set(versions), key=lambda v: (_vkey(v), v), reverse=True),
        cached=False,
        index=normalized_index,
    )
