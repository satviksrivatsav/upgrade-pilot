"""Request/response schemas (Pydantic; extra=forbid)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.contracts import CheckToggles, Direction


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RepoInspectRequest(_Base):
    path: str
    mono_repo: bool = False


class RepoInfoResponse(_Base):
    id: str
    path: str
    main_branch: str = ""  # compat: default base branch
    head: str = ""
    current_branch: str = ""
    branches: list[str] = Field(default_factory=list)
    libraries: list[str] = Field(default_factory=list)
    mono_repo: bool = False
    sub_repo_path: str = ""


class LibrariesResponse(_Base):
    repo_id: str
    libraries: list[str]


class VersionsResponse(_Base):
    dep: str
    versions: list[str]
    cached: bool = False
    index: str = ""


class CurrentVersionResponse(_Base):
    dep: str
    repo_id: str
    current: str


class SelectionConfirmation(_Base):
    """Confirmation modal payload (upgrade vs downgrade)."""

    dep: str
    from_version: str
    to_version: str
    direction: Direction


class RunCreateRequest(_Base):
    """POST /runs. Requires `confirm_direction`."""

    repo_id: str | None = None
    repo_path: str | None = None
    dep: str
    to_version: str
    from_version: str | None = None
    direction: Direction | None = None
    confirm_direction: bool = False
    toggles: CheckToggles | None = None
    add_tests: bool | None = None
    c_strict: bool | None = None
    retry_budget: int | None = None
    evidence_loop_budget: int | None = None
    confirmation: SelectionConfirmation | None = None
    base_branch: str | None = None


class ApprovalRequest(_Base):
    gate: str
    decision: str
    user: str = "local"
    notes: str = ""


class PreExistingRequest(_Base):
    decision: str = "abort"  # abort->cancelled / proceed->continue
    user: str = "local"
    notes: str = ""
    attest: bool = False


class CancelRequest(_Base):
    reason: str = ""


class RetryRequest(_Base):
    extra_budget: int = 0
    user: str = "local"
    notes: str = ""


__all__ = [
    "ApprovalRequest",
    "CancelRequest",
    "CurrentVersionResponse",
    "LibrariesResponse",
    "PreExistingRequest",
    "RepoInfoResponse",
    "RepoInspectRequest",
    "RetryRequest",
    "RunCreateRequest",
    "SelectionConfirmation",
    "VersionsResponse",
]
