"""Read (and minimally rewrite) ``pyproject.toml`` without changing pin style."""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

from app.uv.command import as_worktree_path
from app.uv.errors import UvError
from app.uv.models import PinPolicy, PythonState
from app.uv.names import normalize

_REQ = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*"
    r"(?P<extras>\[[^\]]*\])?\s*(?P<spec>[^;\s]*)"
)
_PIN = re.compile(
    r"(?P<q>[\"'])(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)"
    r"(?P<extras>\[[^\]]*\])?\s*==\s*(?P<version>[^\"']+)(?P=q)"
)
_DEFAULT_INDEX = "https://pypi.org/simple"


def read_pyproject(worktree: str | Path) -> tuple[Path, str, dict]:
    """Return ``(path, raw text, parsed TOML)`` with clear errors."""
    path = as_worktree_path(worktree) / "pyproject.toml"
    if not path.is_file():
        raise UvError(f"no pyproject.toml in worktree: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise UvError(f"invalid pyproject.toml at {path}: {exc}") from exc
    return path, text, data


def parse_requirement(requirement: str) -> tuple[str, tuple[str, ...], str]:
    """Split a PEP 508 string into ``(name, extras, version specifier)``."""
    if not isinstance(requirement, str):
        raise UvError(f"dependency entry must be a string, got {requirement!r}")
    match = _REQ.match(requirement)
    if not match:
        raise UvError(f"unparseable dependency requirement: {requirement!r}")
    raw_extras = match.group("extras") or ""
    extras = tuple(
        part.strip() for part in raw_extras.strip("[]").split(",") if part.strip()
    )
    return match.group("name"), extras, match.group("spec")


def declared_requirements(data: dict) -> list[tuple[str, str]]:
    """All declarations: runtime, every optional extra, every dependency group."""
    out: list[tuple[str, str]] = []
    project = data.get("project", {}) or {}
    out.extend(("runtime", req) for req in project.get("dependencies", []) or [])
    for group, reqs in (project.get("optional-dependencies") or {}).items():
        out.extend((f"extra:{group}", req) for req in reqs or [])
    for group, reqs in (data.get("dependency-groups") or {}).items():
        out.extend((str(group), req) for req in reqs or [])
    return out


def declared_specifier(data: dict, dep: str) -> str | None:
    """Return the first declared specifier for ``dep`` (or None)."""
    key = normalize(dep)
    for _group, requirement in declared_requirements(data):
        name, _extras, spec = parse_requirement(requirement)
        if normalize(name) == key:
            return spec
    return None


def pin_policy(worktree: str | Path, dep: str, *, text: str | None = None) -> PinPolicy:
    """Classify how ``dep`` is pinned in the manifest."""
    if text is None:
        data = tomllib.loads(read_pyproject(worktree)[1])
    else:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise UvError(f"invalid pyproject text: {exc}") from exc
    key = normalize(dep)
    for group, requirement in declared_requirements(data):
        name, extras, spec = parse_requirement(requirement)
        if normalize(name) != key:
            continue
        if spec.startswith("==") and "*" not in spec:
            style = "pinned"
        elif spec.startswith((">=", ">")):
            style = "floor"
        else:
            style = "other"
        return PinPolicy(style=style, specifier=spec, extras=extras, group=group)
    raise UvError(f"{dep} is not declared in pyproject.toml")


def replace_pin(text: str, dep: str, target: str) -> str:
    """Rewrite only exact ``dep==old`` pins to ``dep==target``; keep extras/quotes."""
    key = normalize(dep)
    count = 0

    def _sub(match: re.Match[str]) -> str:
        nonlocal count
        if normalize(match.group("name")) != key:
            return match.group(0)
        count += 1
        extras = match.group("extras") or ""
        quote = match.group("q")
        return f"{quote}{match.group('name')}{extras}=={target}{quote}"

    updated = _PIN.sub(_sub, text)
    if count == 0:
        raise UvError(
            f"no exact pin for {dep} in pyproject.toml; refusing to change pin policy"
        )
    return updated


def python_state(worktree: str | Path) -> PythonState:
    """Snapshot ``requires-python`` and ``.python-version`` verbatim."""
    path, _text, data = read_pyproject(worktree)
    value = (data.get("project", {}) or {}).get("requires-python")
    if not isinstance(value, str) or not value:
        raise UvError(f"project.requires-python is missing in {path}")
    pin = path.parent / ".python-version"
    return PythonState(
        requires_python=value,
        python_version_file=pin.read_text(encoding="utf-8") if pin.is_file() else "",
    )


def configured_index(
    worktree: str | Path | None = None, index: str | None = None
) -> str:
    """Resolve the project's index: explicit > uv env > pyproject > PyPI default."""
    if index:
        return index
    env = os.environ.get("UV_DEFAULT_INDEX") or os.environ.get("UV_INDEX_URL")
    if env:
        return env
    if worktree is not None:
        _path, _text, data = read_pyproject(worktree)
        config = (data.get("tool", {}) or {}).get("uv", {}) or {}
        legacy = config.get("index-url")
        if legacy:
            return str(legacy)
        indexes = config.get("index") or []
        entries = [e for e in indexes if isinstance(e, dict) and e.get("url")]
        for entry in entries:
            if entry.get("default"):
                return str(entry["url"])
        if entries:
            return str(entries[0]["url"])
    return _DEFAULT_INDEX
