"""`app.graph` — LangGraph layer (Task 17).

Vendor-agnostic: **never imports a vendor package**. The compiled `StateGraph`
is built once at startup with no hardcoded LLM; the per-request model is
injected via `RunnableConfig` at `config["configurable"]["llm"]`
(`app.llm.injection`), never in `State`, never persisted to a checkpointer.
Only `app.llm.factory` instantiates providers.

(Task 17 builds the graph; this package is intentionally vendor-free.)
"""

from __future__ import annotations

LLM_CONFIG_KEY = "llm"

__all__ = ["LLM_CONFIG_KEY"]
