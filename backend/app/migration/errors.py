"""Explicit refusals from the Migration Engineer."""

from __future__ import annotations


class MigrationError(RuntimeError):
    """Base class for every refusal in this package."""


class PlanError(MigrationError, ValueError):
    """The plan, target path or attempt violates the migration rules."""
