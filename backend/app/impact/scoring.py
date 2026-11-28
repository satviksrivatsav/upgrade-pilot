"""Severity + confidence scoring for the Impact Analyst (Task 11).

Severity: no-usage breaking changes lower severity (they are not applied);
unresolved usages raise severity. Confidence: unresolved/unverified lowers
confidence; no LLM-memory-as-evidence; citation presence matters.
Mechanical + verification outrank prose.
"""

from __future__ import annotations

from app.contracts import BreakingChange, Confidence, Severity

_SEVERITY_ORDER: tuple[Severity, ...] = (
    Severity.LOW,
    Severity.MEDIUM,
    Severity.HIGH,
    Severity.CRITICAL,
)

_CONF_ORDER: tuple[Confidence, ...] = (
    Confidence.UNVERIFIED,
    Confidence.LOW,
    Confidence.MEDIUM,
    Confidence.HIGH,
)

_KIND_SEVERITY: dict[str, Severity] = {
    "removed": Severity.HIGH,
    "renamed": Severity.HIGH,
    "changed-signature": Severity.MEDIUM,
    "changed": Severity.MEDIUM,
    "changed-default": Severity.MEDIUM,
    "deprecated": Severity.LOW,
    "other": Severity.MEDIUM,
}


def _bump_severity(s: Severity) -> Severity:
    idx = _SEVERITY_ORDER.index(s)
    return _SEVERITY_ORDER[min(idx + 1, len(_SEVERITY_ORDER) - 1)]


def _kind_severity(kind: str) -> Severity:
    return _KIND_SEVERITY.get(kind.strip().lower(), Severity.MEDIUM)


def severity(
    applied: list[BreakingChange],
    *,
    has_unresolved: bool,
) -> Severity:
    """Overall severity. Applied changes drive it; unresolved raises; no-usage lowers."""
    base = Severity.LOW
    for bc in applied:
        candidate = _kind_severity(bc.kind)
        if _SEVERITY_ORDER.index(candidate) > _SEVERITY_ORDER.index(base):
            base = candidate
    if has_unresolved:
        base = _bump_severity(base)
    return base


def _min_conf(current: Confidence, cap: Confidence) -> Confidence:
    return current if _CONF_ORDER.index(current) <= _CONF_ORDER.index(cap) else cap


def confidence(
    *,
    breaking_changes: int,
    any_cited: bool,
    any_uncited: bool,
    mechanical_present: bool,
    has_unresolved: bool,
    has_gaps: bool,
    has_conflicts: bool,
    weak_usage_confidence: bool,
    verification_available: bool,
) -> Confidence:
    """Overall confidence; unresolved/unverified lowers; citation presence matters."""
    if breaking_changes == 0 or not any_cited:
        return Confidence.UNVERIFIED
    conf = Confidence.HIGH
    if any_uncited:
        conf = _min_conf(conf, Confidence.LOW)
    if not mechanical_present:
        conf = _min_conf(conf, Confidence.MEDIUM)
    if not verification_available:
        conf = _min_conf(conf, Confidence.MEDIUM)
    if has_conflicts:
        conf = _min_conf(conf, Confidence.MEDIUM)
    if has_gaps:
        conf = _min_conf(conf, Confidence.MEDIUM)
    if has_unresolved:
        conf = _min_conf(conf, Confidence.LOW)
    if weak_usage_confidence:
        conf = _min_conf(conf, Confidence.LOW)
    return conf
