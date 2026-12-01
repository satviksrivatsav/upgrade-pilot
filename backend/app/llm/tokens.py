"""Token caps.

A conservative token estimate (no hard tokenizer dependency in core) plus
``max_tokens`` output caps. ``apply_max_tokens`` binds the cap onto a runnable;
``complete`` / ``structured`` also forward ``max_tokens`` at call time.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

DEFAULT_MAX_TOKENS = 4096
# rough heuristic: ~4 chars per token for English; we round up
_CHARS_PER_TOKEN = 4


def count_tokens(text: str) -> int:
    """Conservative token estimate (no model-specific tokenizer needed)."""
    if not text:
        return 0
    return max(1, (len(text) + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN)


def count_message_tokens(messages: Sequence[Any]) -> int:
    total = 0
    for m in messages:
        content = getattr(m, "content", m)
        if isinstance(content, str):
            total += count_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total += count_tokens(part["text"])
                elif isinstance(part, str):
                    total += count_tokens(part)
        total += 4  # per-message overhead
    return total


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Truncate text to at most ~``max_tokens`` tokens (char budget)."""
    if max_tokens <= 0:
        return ""
    budget = max_tokens * _CHARS_PER_TOKEN
    if len(text) <= budget:
        return text
    return text[:budget]


def max_tokens_for(model: Any) -> int | None:
    """Best-effort read of an output token cap already set on a model."""
    for attr in ("max_tokens", "max_output_tokens", "max_completion_tokens"):
        v = getattr(model, attr, None)
        if isinstance(v, int):
            return v
        # bound runnables stash kwargs
        bound = getattr(model, "kwargs", None)
        if isinstance(bound, dict) and isinstance(bound.get(attr), int):
            return bound[attr]
    kwargs = getattr(model, "_bound_kwargs", None) or getattr(model, "bound", None)
    if isinstance(kwargs, dict):
        for attr in ("max_tokens", "max_output_tokens"):
            if isinstance(kwargs.get(attr), int):
                return kwargs[attr]
    return None


def apply_max_tokens(model: Any, max_tokens: int) -> Any:
    """Bind ``max_tokens`` onto a runnable/model (returns a bound runnable)."""
    binder = getattr(model, "bind", None)
    if callable(binder):
        return binder(max_tokens=max_tokens)
    return model
