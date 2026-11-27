"""Explicit failures from the uv layer (never silent)."""


class UvError(RuntimeError):
    """A uv invocation, manifest check, or upgrade safety guard failed."""
