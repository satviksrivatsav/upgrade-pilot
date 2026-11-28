"""Breaking-change -> usage mapping: symbol extraction + matching (Task 11).

Pure helpers. Nothing is silently skipped: unresolved usages and dynamic
usages are surfaced by the caller; matching here is conservative.
"""

from __future__ import annotations

import re

from app.contracts import (
    BreakingChange,
    DynamicUsage,
    RepoAnalystOutput,
    Usage,
    UsageKind,
)

_BACKTICK = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*)`")
_RENAMED_TO = re.compile(
    r"renam(?:ed|ing)\s+to\s+`([A-Za-z_][A-Za-z0-9_.]*)`", re.IGNORECASE
)

# Usages of these kinds cannot be resolved to a concrete applied change.
# usages of these kinds can never be pinned to a concrete applied change;
# they are surfaced as gaps even when the unresolved flag is false
NON_RESOLVED_KINDS = {UsageKind.STRING, UsageKind.DYNAMIC}


def breaking_symbols(bc: BreakingChange) -> list[str]:
    """Symbols a breaking change targets, extracted from its summary (backticked names)."""
    syms = _BACKTICK.findall(bc.summary)
    # de-dup preserving order
    seen: set[str] = set()
    out: list[str] = []
    for s in syms:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def rename_target(bc: BreakingChange) -> str | None:
    """Concrete rename target when the summary states ``renamed to `X```."""
    m = _RENAMED_TO.search(bc.summary)
    return m.group(1) if m else None


def _tail(symbol: str) -> str:
    return symbol.split(".")[-1]


def symbol_matches(usage_symbol: str, sym: str) -> bool:
    """True if repo usage symbol refers to breaking-change symbol ``sym``."""
    u = usage_symbol.strip()
    s = sym.strip()
    if not u or not s:
        return False
    if u == s:
        return True
    if u.endswith("." + s) or s.endswith("." + u):
        return True
    if _tail(u) == _tail(s):
        return True
    return u.startswith(s + ".") or s.startswith(u + ".")


def _matches(usage_symbol: str, syms: list[str]) -> bool:
    return any(symbol_matches(usage_symbol, s) for s in syms)


def usage_pool(repo: RepoAnalystOutput) -> list[Usage]:
    """All statically located usages incl. re-exports."""
    return list(repo.usages) + list(repo.reexports)


def dynamic_to_usage(d: DynamicUsage) -> Usage:
    """Render a DynamicUsage as an unresolved Usage (nothing is dropped)."""
    return Usage(
        file=d.file,
        line=d.line,
        symbol=d.expression,
        kind=UsageKind.DYNAMIC,
        confidence=d.confidence,
        unresolved=True,
        snippet=d.snippet,
    )


class UsageMapping:
    """Usages in this repo that match one breaking change."""

    __slots__ = ("dynamic", "resolved", "unresolved")

    def __init__(self) -> None:
        self.resolved: list[Usage] = []  # statically pinned usages of the symbol
        self.unresolved: list[Usage] = []  # matching but not statically pinnable
        self.dynamic: list[DynamicUsage] = []  # dynamic usages that may hide a usage

    @property
    def any_usage(self) -> bool:
        return bool(self.resolved or self.unresolved or self.dynamic)

    @property
    def applied(self) -> bool:
        """A breaking change applies here only with a resolved usage."""
        return bool(self.resolved)


def map_usages(bc: BreakingChange, repo: RepoAnalystOutput) -> UsageMapping:
    """Match repo usages to a breaking change's symbols (conservative)."""
    result = UsageMapping()
    syms = breaking_symbols(bc)
    if not syms:
        return result
    for usage in usage_pool(repo):
        if not _matches(usage.symbol, syms):
            continue
        if usage.unresolved or usage.kind in NON_RESOLVED_KINDS:
            result.unresolved.append(usage)
        else:
            result.resolved.append(usage)
    for d in repo.dynamic_usages:
        text = f"{d.expression} {d.snippet}"
        if any(s in text for s in syms):
            result.dynamic.append(d)
    return result


def repo_has_unresolved(repo: RepoAnalystOutput) -> bool:
    """True if any usage is unresolved / string / dynamic / unverified (kind or flag)."""
    if any(u.unresolved or u.kind in NON_RESOLVED_KINDS for u in usage_pool(repo)):
        return True
    return bool(repo.dynamic_usages)
