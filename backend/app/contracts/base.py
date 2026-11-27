"""Strict base model shared by all contract schemas."""

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    """Base for every contract: unknown fields are rejected, never ignored."""

    model_config = ConfigDict(extra="forbid")
