"""Enumerations shared by every Upgrade Pilot contract."""

from enum import Enum


class Confidence(str, Enum):
    """Confidence label for research findings, usages and evidence."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNVERIFIED = "unverified"


class UsageKind(str, Enum):
    """How a dependency symbol is used in the repository."""

    IMPORT = "import"
    CALL = "call"
    SUBCLASS = "subclass"
    REEXPORT = "reexport"
    ATTRIBUTE = "attribute"
    CONFIG = "config"
    STRING = "string"
    DYNAMIC = "dynamic"
    OTHER = "other"


class Direction(str, Enum):
    """Version comparison; mirrors the value returned by Task 6's direction()."""

    UPGRADE = "upgrade"
    DOWNGRADE = "downgrade"
    SAME = "same"


class Severity(str, Enum):
    """Impact severity assigned by the Impact Analyst."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class CheckKind(str, Enum):
    """Kinds of verification check run against a worktree."""

    PYTEST = "pytest"
    TYPECHECK = "typecheck"
    STATIC = "static"
    LINT = "lint"
    FORMAT = "format"


class FailureClass(str, Enum):
    """Classification of a failing check (only migration_caused blocks)."""

    MIGRATION_CAUSED = "migration_caused"
    PRE_EXISTING = "pre_existing"
    FLAKY = "flaky"
    UNRELATED = "unrelated"


class RunStatus(str, Enum):
    """Terminal run statuses plus the in-flight states used by the graph."""

    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCESS = "success"
    SUCCESS_WITH_WARNINGS = "success-with-warnings"
    NEEDS_MANUAL_REVIEW = "needs-manual-review"
    CANCELLED = "cancelled"
    ERROR = "error"


AVAILABLE_CHECKS: tuple[CheckKind, ...] = tuple(CheckKind)
