"""CORS middleware: permissive cross-origin access (approach A).

Any origin may call the API; all methods + headers allowed; no credentials.
"""

from __future__ import annotations

import httpx


async def test_simple_cross_origin_request_allows_any_origin(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/health", headers={"Origin": "http://example.com"})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.json() == {"status": "healthy"}


async def test_preflight_options_allows_any_origin_method_and_header(
    client: httpx.AsyncClient,
) -> None:
    response = await client.options(
        "/health",
        headers={
            "Origin": "http://example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type, authorization",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "POST" in response.headers["access-control-allow-methods"]
    allow_headers = response.headers.get("access-control-allow-headers", "").lower()
    assert "content-type" in allow_headers
    assert "authorization" in allow_headers


async def test_request_without_origin_is_unaffected(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}
