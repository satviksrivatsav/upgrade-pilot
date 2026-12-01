"""Model registry — cached external catalog + offline fallback.

Not hardcoded dropdowns. Model metadata loaded from a cached external catalog
(OpenRouter `/api/v1/models` or Models.dev); cached on disk + in memory;
offline fallback; **arbitrary custom model id strings allowed**. No secrets in
the cache.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

DEFAULT_CATALOG_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_MODELSDEV_URL = "https://models.dev/api.json"
CACHE_TTL_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)


@dataclass
class ModelInfo:
    """Model metadata. ``custom`` = arbitrary id not in the catalog."""

    id: str
    name: str = ""
    provider: str = ""
    context_length: int | None = None
    max_completion_tokens: int | None = None
    pricing_prompt: str | None = None
    pricing_completion: str | None = None
    custom: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_catalog_entry(cls, entry: dict[str, Any]) -> ModelInfo:
        pricing = entry.get("pricing") or {}
        return cls(
            id=str(entry.get("id") or entry.get("name") or ""),
            name=str(entry.get("name") or entry.get("id") or ""),
            provider=str(
                entry.get("provider")
                or (
                    str(entry.get("id", "")).split("/", 1)[0]
                    if "/" in str(entry.get("id", ""))
                    else ""
                )
            ),
            context_length=_as_int(
                entry.get("context_length") or entry.get("context_window")
            ),
            max_completion_tokens=_as_int(
                entry.get("max_completion_tokens") or entry.get("max_tokens")
            ),
            pricing_prompt=_as_str(pricing.get("prompt")),
            pricing_completion=_as_str(pricing.get("completion")),
            custom=False,
            raw=entry,
        )


def _as_int(v: Any) -> int | None:
    try:
        return int(v) if v is not None else None
    except TypeError, ValueError:
        return None


def _as_str(v: Any) -> str | None:
    return None if v is None else str(v)


def _parse_catalog(payload: Any) -> list[ModelInfo]:
    """Parse OpenRouter `/api/v1/models` or Models.dev shapes."""
    items: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            items = [d for d in data if isinstance(d, dict)]
        elif isinstance(payload.get("models"), list):
            items = [d for d in payload["models"] if isinstance(d, dict)]
        else:
            # Models.dev: {provider: {models: {id: {...}}}}
            for provider, pblock in payload.items():
                if not isinstance(pblock, dict):
                    continue
                models = pblock.get("models")
                if isinstance(models, dict):
                    for mid, m in models.items():
                        if isinstance(m, dict):
                            items.append({"id": mid, "provider": provider, **m})
                elif isinstance(models, list):
                    items.extend(m for m in models if isinstance(m, dict))
    elif isinstance(payload, list):
        items = [d for d in payload if isinstance(d, dict)]
    return [
        ModelInfo.from_catalog_entry(e) for e in items if (e.get("id") or e.get("name"))
    ]


class ModelRegistry:
    """Cached + offline-tolerant model catalog."""

    def __init__(
        self,
        *,
        catalog_url: str = DEFAULT_CATALOG_URL,
        cache_path: str | Path | None = None,
        client: httpx.AsyncClient | None = None,
        ttl_seconds: int = CACHE_TTL_SECONDS,
    ) -> None:
        self.catalog_url = catalog_url
        self.cache_path = Path(cache_path) if cache_path else None
        self.client = client
        self.ttl_seconds = ttl_seconds
        self._memory: list[ModelInfo] = []
        self._loaded_at: float = 0.0

    # -- cache ------------------------------------------------------------
    def _read_cache(self) -> list[ModelInfo]:
        if not self.cache_path or not self.cache_path.exists():
            return []
        try:
            raw = json.loads(self.cache_path.read_text())
        except (OSError, ValueError) as exc:
            logger.warning("model registry cache read failed: %s", exc)
            return []
        data = raw.get("models", raw) if isinstance(raw, dict) else raw
        try:
            return _parse_catalog({"data": data} if isinstance(data, list) else data)
        except Exception as exc:  # noqa: BLE001 - corrupt cache is non-fatal
            logger.warning("model registry cache parse failed: %s", exc)
            return []

    def _write_cache(self, models: list[ModelInfo]) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            # no secrets in cache
            self.cache_path.write_text(
                json.dumps(
                    {
                        "fetched_at": time.time(),
                        "source": self.catalog_url,
                        "models": [_public_model(m) for m in models],
                    },
                    indent=2,
                )
            )
        except OSError as exc:
            logger.warning(
                "model registry cache write failed: %s", exc
            )  # best-effort, offline-safe

    # -- fetch ------------------------------------------------------------
    async def refresh(self, *, offline: bool = False) -> list[ModelInfo]:
        """Load catalog; on any failure fall back to cache; never raises."""
        if not offline:
            try:
                client = self.client or httpx.AsyncClient(timeout=10.0)
                owns = self.client is None
                try:
                    resp = await client.get(self.catalog_url)
                    resp.raise_for_status()
                    models = _parse_catalog(resp.json())
                    if models:
                        self._memory = models
                        self._loaded_at = time.time()
                        self._write_cache(models)
                        return models
                finally:
                    if owns:
                        await client.aclose()
            except Exception as exc:  # noqa: BLE001 - offline tolerance
                logger.warning(
                    "model catalog fetch failed; using cached/empty fallback: %s", exc
                )
        # offline / failure -> cached
        if not self._memory:
            cached = self._read_cache()
            if cached:
                self._memory = cached
                self._loaded_at = time.time()
        return self._memory

    async def ensure_loaded(self, *, offline: bool = False) -> None:
        if not self._memory:
            await self.refresh(offline=offline)

    # -- query ------------------------------------------------------------
    def list_models(self) -> list[ModelInfo]:
        return list(self._memory)

    def get(self, model_id: str) -> ModelInfo:
        """Known model, or a ``custom`` `ModelInfo` for any arbitrary id."""
        for m in self._memory:
            if m.id == model_id:
                return m
        # arbitrary custom model id allowed
        return ModelInfo(id=model_id, name=model_id, custom=True)


async def load_catalog(
    *,
    catalog_url: str = DEFAULT_CATALOG_URL,
    cache_path: str | Path | None = None,
    client: httpx.AsyncClient | None = None,
    offline: bool = False,
    ttl_seconds: int = CACHE_TTL_SECONDS,
) -> list[ModelInfo]:
    """One-shot cached + offline-safe catalog load."""
    reg = ModelRegistry(
        catalog_url=catalog_url,
        cache_path=cache_path,
        client=client,
        ttl_seconds=ttl_seconds,
    )
    if offline and reg.cache_path:
        cached = reg._read_cache()
        if cached:
            reg._memory = cached
            return cached
    await reg.refresh(offline=offline)
    return reg.list_models()


def _public_model(m: ModelInfo) -> dict[str, Any]:
    return {
        "id": m.id,
        "name": m.name,
        "provider": m.provider,
        "context_length": m.context_length,
        "max_completion_tokens": m.max_completion_tokens,
        "pricing_prompt": m.pricing_prompt,
        "pricing_completion": m.pricing_completion,
    }
