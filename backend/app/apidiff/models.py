"""Typed results for the mechanical API diff (Task 9)."""

from __future__ import annotations

from pydantic import Field

from app.contracts.base import StrictModel


class APISnapshot(StrictModel):
    """A mechanically extracted public API surface for one package version.

    All fields are derived from static AST inspection plus a text sweep;
    nothing is imported or executed.
    """

    dep: str
    version: str
    modules: list[str] = Field(default_factory=list)
    exports: dict[str, list[str]] = Field(default_factory=dict)
    signatures: dict[str, str] = Field(default_factory=dict)
    defaults: dict[str, list[object]] = Field(default_factory=dict)
    classes: dict[str, list[str]] = Field(default_factory=dict)
    methods: dict[str, list[str]] = Field(default_factory=dict)
    deprecations: dict[str, str] = Field(default_factory=dict)
    source: str = "mechanical"
    offline: bool = False


class APIDiff(StrictModel):
    """Difference between two :class:`APISnapshot`s (current vs target)."""

    dep: str
    from_version: str
    to_version: str
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    changed: dict[str, tuple[str, str]] = Field(default_factory=dict)
    changed_defaults: dict[str, tuple[list[object], list[object]]] = Field(
        default_factory=dict
    )
    deprecated: dict[str, str] = Field(default_factory=dict)
    source: str = "mechanical"
