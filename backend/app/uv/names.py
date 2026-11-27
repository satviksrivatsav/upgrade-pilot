"""PEP 503 name normalisation and strict, injection-safe input validation."""

from __future__ import annotations

import re

from app.uv.errors import UvError

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.!+_-]*$")


def normalize(name: str) -> str:
    """Canonical comparison key: lower-case with runs of ``-_.`` collapsed."""
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def require_name(name: str) -> str:
    """Accept only a plain distribution name (no flags, quotes, or shell text)."""
    if not isinstance(name, str) or not _NAME.fullmatch(name.strip()):
        raise UvError(f"invalid dependency name: {name!r}")
    return name.strip()


def require_version(target: str) -> str:
    """Accept only a plain version (epoch/local allowed; no leading ``-`` or ``=``)."""
    if not isinstance(target, str) or not _VERSION.fullmatch(target.strip()):
        raise UvError(f"invalid target version: {target!r}")
    return target.strip()
