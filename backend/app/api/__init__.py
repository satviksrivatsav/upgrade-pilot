"""app.api — Task 19: HTTP API + SSE + artifacts + cancel + retry controls.

FastAPI. Runs `app.graph.build_graph` as a background asyncio job; one active
run per repo (`app.db.RunStore` lock); persisted events + approvals; SSE
(`GET /runs/{id}/events`, `text/event-stream`, `since` cursor, `follow`);
gate approvals + pre-existing modal + cancel + retry controls; artifacts +
reviewable patch. Vendor-free. No remote ops. No secrets in events/state.
"""

from __future__ import annotations

from app.api.app import create_api_app

__all__ = ["create_api_app"]
