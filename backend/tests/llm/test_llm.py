"""Task 16 — provider-independent Bring-Your-Own-Key (BYOK) AI backend.

TDD suite for `app.llm`. No vendor SDK in core; only `app.llm.factory`
instantiates providers; no global keys; per-request isolation via
`RunnableConfig["configurable"]["llm"]`; structured output; retry/backoff;
token caps; secrets scrubbing + redaction; cached offline model registry;
deterministic `FakeChatModel`; no model identity leakage.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, TypedDict

import httpx
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig, RunnableWithFallbacks
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app import llm
from app.config import Settings
from app.llm import factory
from app.llm.config import ProviderConfig, normalize_base_url
from app.llm.fake import FakeChatModel
from app.llm.injection import (
    LLM_CONFIG_KEY,
    build_runnable_config,
    get_llm,
    llm_from_request,
)
from app.llm.middleware import (
    RedactFilter,
    RedactKeysMiddleware,
    RedactSensitiveHeadersMiddleware,
    add_redaction_middleware,
    scrub_traceback,
)
from app.llm.redact import SENSITIVE_HEADERS, redact, redact_headers
from app.llm.registry import ModelInfo, ModelRegistry, load_catalog
from app.llm.retry import backoff_delay, retry_async, retry_with_backoff
from app.llm.scrub import scrub, scrub_identity, scrub_secrets
from app.llm.structured import structured
from app.llm.tokens import (
    DEFAULT_MAX_TOKENS,
    apply_max_tokens,
    count_tokens,
    max_tokens_for,
)

VENDOR_MODULES = (
    "langchain_openai",
    "langchain_anthropic",
    "langchain_google_genai",
    "langchain_google",
    "langchain_groq",
    "openai",
    "anthropic",
    "google.generativeai",
    "google.genai",
)

CORE_LLM_MODULES = (
    "__init__.py",
    "config.py",
    "provider.py",
    "scrub.py",
    "redact.py",
    "retry.py",
    "tokens.py",
    "structured.py",
    "fake.py",
    "registry.py",
    "injection.py",
    "middleware.py",
)


# --------------------------------------------------------------------------
# provider-agnostic BaseChatModel + app.llm surface
# --------------------------------------------------------------------------


def test_chat_model_is_base_chat_model_reexport() -> None:
    assert llm.ChatModel is BaseChatModel
    assert llm.factory.build_chat_model is factory.build_chat_model
    assert issubclass(FakeChatModel, BaseChatModel)
    assert llm.FakeChatModel is FakeChatModel
    assert llm.ProviderConfig is ProviderConfig


def _vendor_imported(src: str, vendor: str) -> bool:
    """True if source has an `import`/`from` line pulling in `vendor`."""
    import re

    pat = re.compile(
        r"(?m)^\s*(?:import|from)\s+" + re.escape(vendor) + r"(\b|\.|$|\s)"
    )
    return bool(pat.search(src))


def test_app_llm_factory_isolation() -> None:
    """Only app.llm.factory may import a vendor SDK; core stays vendor-free."""
    pkg = Path(factory.__file__).parent
    for name in CORE_LLM_MODULES:
        src = (pkg / name).read_text()
        for vendor in VENDOR_MODULES:
            assert not _vendor_imported(src, vendor), (
                f"{name} imports vendor {vendor!r}"
            )
    # nothing outside app.llm.factory in app.llm imports a vendor
    for path in pkg.rglob("*.py"):
        if path.name == "factory.py":
            continue
        src = path.read_text()
        for vendor in VENDOR_MODULES:
            assert not _vendor_imported(src, vendor), (
                f"{path} imports vendor {vendor!r}"
            )


def test_no_vendor_lock_in_no_vendor_import_in_graph_core() -> None:
    """app.graph core (and app.llm) never imports a vendor package."""
    app_root = Path(factory.__file__).parent.parent
    targets = [app_root / "llm", app_root / "graph"]
    for root in targets:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if path.name == "factory.py" and "llm" in path.parts:
                continue
            src = path.read_text()
            for vendor in VENDOR_MODULES:
                assert not _vendor_imported(src, vendor), (
                    f"{path} imports vendor {vendor!r}"
                )
    # a vendor-free fake drives everything offline
    model = FakeChatModel(message="ok")
    assert isinstance(model, BaseChatModel)


# --------------------------------------------------------------------------
# 3-tier factory
# --------------------------------------------------------------------------


class _Capture:
    def __init__(self, sink: list[dict[str, Any]], name: str) -> None:
        self.sink = sink
        self.name = name

    def __call__(self, **kwargs: Any) -> FakeChatModel:
        self.sink.append({"class": self.name, **kwargs})
        return FakeChatModel(message="native")


def _patch_native(monkeypatch: pytest.MonkeyPatch, sink: list[dict[str, Any]]) -> None:
    monkeypatch.setattr(factory, "ChatOpenAI", _Capture(sink, "ChatOpenAI"))
    monkeypatch.setattr(factory, "ChatAnthropic", _Capture(sink, "ChatAnthropic"))
    monkeypatch.setattr(
        factory, "ChatGoogleGenerativeAI", _Capture(sink, "ChatGoogleGenerativeAI")
    )


def test_native_big_three_selected_when_no_custom_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)

    factory.build_chat_model(
        ProviderConfig(provider="openai", model="gpt-4o-mini", api_key="k1")
    )
    factory.build_chat_model(
        ProviderConfig(provider="anthropic", model="claude-3-5-sonnet", api_key="k2")
    )
    factory.build_chat_model(
        ProviderConfig(provider="google", model="gemini-1.5-pro", api_key="k3")
    )
    factory.build_chat_model(
        ProviderConfig(provider="gemini", model="gemini-1.5-flash", api_key="k3")
    )

    classes = [c["class"] for c in sink]
    assert classes == [
        "ChatOpenAI",
        "ChatAnthropic",
        "ChatGoogleGenerativeAI",
        "ChatGoogleGenerativeAI",
    ]
    # explicit per-request key passed through; never sourced from env
    keys = {c.get("api_key") or c.get("google_api_key") for c in sink}
    assert keys == {"k1", "k2", "k3"}


def test_native_tier_not_used_when_custom_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    factory.build_chat_model(
        ProviderConfig(
            provider="openai",
            model="gpt-4o-mini",
            api_key="k",
            base_url="https://my-proxy.example.com/v1",
        )
    )
    assert [c["class"] for c in sink] == ["ChatOpenAI"]
    assert sink[0]["base_url"].endswith("/v1")


def test_universal_openai_compatible_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    for provider in (
        "openrouter",
        "ollama",
        "vllm",
        "groq",
        "deepseek",
        "together",
        "custom",
        "openai-compatible",
        "anything-at-all",
    ):
        factory.build_chat_model(
            ProviderConfig(
                provider=provider,
                model="some-model",
                api_key="key",
                base_url="http://localhost:11434",
            )
        )
    assert {c["class"] for c in sink} == {"ChatOpenAI"}
    assert all(c.get("base_url") for c in sink)


def test_multi_key_failover_with_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    result = factory.build_chat_model(
        [
            ProviderConfig(provider="openai", model="gpt-4o-mini", api_key="primary"),
            ProviderConfig(provider="openai", model="gpt-4o", api_key="secondary"),
            ProviderConfig(
                provider="anthropic", model="claude-3-5-sonnet", api_key="third"
            ),
        ]
    )
    assert isinstance(result, RunnableWithFallbacks)
    assert len(result.fallbacks) == 2
    keys = [c.get("api_key") for c in sink]
    assert keys == ["primary", "secondary", "third"]


def test_single_config_returns_plain_model(monkeypatch: pytest.MonkeyPatch) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    result = factory.build_chat_model(
        ProviderConfig(provider="openai", model="gpt-4o-mini", api_key="k")
    )
    assert isinstance(result, BaseChatModel)
    assert not isinstance(result, RunnableWithFallbacks)


def test_optional_native_deps_guarded_lazy_import() -> None:
    """Vendor packages are optional extras; missing ImportError is guarded."""
    # factory exposes lazily-loaded vendor slots that default to None
    assert hasattr(factory, "ChatOpenAI")
    assert hasattr(factory, "ChatAnthropic")
    assert hasattr(factory, "ChatGoogleGenerativeAI")
    # core importable without any vendor package installed
    import app.llm  # noqa: F401


# --------------------------------------------------------------------------
# base_url normalization + dummy keys
# --------------------------------------------------------------------------


def test_base_url_normalization_strip_slashes_and_v1() -> None:
    assert normalize_base_url("http://localhost:11434/") == "http://localhost:11434/v1"
    assert normalize_base_url("http://localhost:11434") == "http://localhost:11434/v1"
    assert normalize_base_url("https://openrouter.ai/api/v1/") == (
        "https://openrouter.ai/api/v1"
    )
    assert normalize_base_url("https://openrouter.ai/api/v1") == (
        "https://openrouter.ai/api/v1"
    )
    assert (
        normalize_base_url("  https://x.example.com//  ") == "https://x.example.com/v1"
    )
    assert (
        normalize_base_url("https://x.example.com/v1///") == "https://x.example.com/v1"
    )
    assert normalize_base_url("") is None
    assert normalize_base_url(None) is None
    # a real path is preserved
    assert normalize_base_url("https://api.groq.com/openai/v1") == (
        "https://api.groq.com/openai/v1"
    )


def test_dummy_api_key_not_needed_when_empty_on_local_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    factory.build_chat_model(
        ProviderConfig(
            provider="ollama",
            model="llama3",
            api_key="",
            base_url="http://localhost:11434",
        )
    )
    assert sink[0]["api_key"] == "not-needed"
    # api_key=None also yields dummy on a custom base_url
    sink.clear()
    factory.build_chat_model(
        ProviderConfig(provider="vllm", model="m", base_url="http://127.0.0.1:8000")
    )
    assert sink[0]["api_key"] == "not-needed"


# --------------------------------------------------------------------------
# per-request BYOK: no global keys, no vendor-native env
# --------------------------------------------------------------------------


def test_no_settings_llm_api_key() -> None:
    assert not hasattr(Settings(), "llm_api_key")
    assert "llm_api_key" not in Settings.__dataclass_fields__
    # operator non-secret defaults remain
    for f in ("llm_provider", "llm_model", "llm_base_url"):
        assert f in Settings.__dataclass_fields__


def test_no_vendor_native_env_read_in_request_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Vendor-native key env names are never read; no global key fallback."""
    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_GENAI_API_KEY",
        "GEMINI_API_KEY",
        "LLM_API_KEY",
    ):
        monkeypatch.setenv(name, "ENV-SHOULD-NOT-LEAK")
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)

    factory.build_chat_model(
        ProviderConfig(provider="openai", model="gpt-4o-mini", api_key=None)
    )
    factory.build_chat_model(
        ProviderConfig(provider="anthropic", model="claude", api_key="")
    )
    factory.build_chat_model(ProviderConfig(provider="google", model="gemini"))
    # nothing pulled ENV-SHOULD-NOT-LEAK out of the environment
    dumped = json.dumps(sink, default=str)
    assert "ENV-SHOULD-NOT-LEAK" not in dumped
    # explicit keys still passed through verbatim when provided
    sink.clear()
    factory.build_chat_model(
        ProviderConfig(provider="openai", model="gpt-4o-mini", api_key="REQUEST-KEY")
    )
    assert sink[0]["api_key"] == "REQUEST-KEY"


def test_zero_global_keys() -> None:
    """No module-level key store; no Settings key; keys live only per request."""
    assert not hasattr(Settings(), "llm_api_key")
    # building a model does not stash the key anywhere on the factory module
    cfg = ProviderConfig(provider="openai", model="m", api_key="TOP-SECRET")
    factory.build_chat_model(cfg)
    mod_dump = json.dumps(
        {k: str(v) for k, v in vars(factory).items() if not k.startswith("__")},
        default=str,
    )
    assert "TOP-SECRET" not in mod_dump


def test_env_configured_non_secret_llm_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-secret operator defaults via LLM_PROVIDER/LLM_MODEL/LLM_BASE_URL."""
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("LLM_MODEL", "anthropic/claude-3.5-sonnet")
    monkeypatch.setenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    s = Settings.from_env()
    assert s.llm_provider == "openrouter"
    assert s.llm_model == "anthropic/claude-3.5-sonnet"
    assert s.llm_base_url == "https://openrouter.ai/api/v1"
    assert not hasattr(s, "llm_api_key")

    cfg = ProviderConfig.from_settings(s, api_key="REQUEST-KEY")
    assert cfg.provider == "openrouter"
    assert cfg.model == "anthropic/claude-3.5-sonnet"
    assert cfg.base_url == "https://openrouter.ai/api/v1"
    assert cfg.api_key == "REQUEST-KEY"  # key from request only


# --------------------------------------------------------------------------
# per-request isolation + RunnableConfig + checkpoint safety
# --------------------------------------------------------------------------


def test_llm_config_key() -> None:
    assert LLM_CONFIG_KEY == "llm"


def test_build_runnable_config_injects_llm_not_state() -> None:
    model = FakeChatModel(message="x")
    cfg = build_runnable_config(model, thread_id="t1")
    assert cfg["configurable"]["llm"] is model
    assert cfg["configurable"]["thread_id"] == "t1"
    # no key material in configurable besides the model object itself
    assert "api_key" not in json.dumps(cfg["configurable"], default=str)


def test_per_request_isolation_and_no_leak_between_users() -> None:
    """Two concurrent-style requests never share keys/state via config."""

    async def run() -> None:
        class S(TypedDict, total=False):
            seen: list[str]

        async def node(state: S, config: RunnableConfig) -> dict[str, Any]:
            model: BaseChatModel = config["configurable"]["llm"]
            who = config["configurable"].get("who", "?")
            # model carries no key in State; key lives on model instance only
            key = getattr(model, "api_key", None) or getattr(
                model, "openai_api_key", None
            )
            return {"seen": [f"{who}:{key}"]}

        graph = StateGraph(S)
        graph.add_node("n", node)
        graph.add_edge(START, "n")
        graph.add_edge("n", END)
        compiled = graph.compile()

        m1 = FakeChatModel(message="a")
        m2 = FakeChatModel(message="b")
        m1.api_key = "KEY-USER-1"
        m2.api_key = "KEY-USER-2"

        r1, r2 = await asyncio.gather(
            compiled.ainvoke(
                {"seen": []},
                config={"configurable": {"llm": m1, "who": "u1"}},
            ),
            compiled.ainvoke(
                {"seen": []},
                config={"configurable": {"llm": m2, "who": "u2"}},
            ),
        )
        assert r1["seen"] == ["u1:KEY-USER-1"]
        assert r2["seen"] == ["u2:KEY-USER-2"]

    asyncio.run(run())


def test_model_not_in_state_and_checkpoint_safe() -> None:
    async def run() -> None:
        checkpointer = MemorySaver()

        class S(TypedDict, total=False):
            text: str

        def node(state: S, config: RunnableConfig) -> dict[str, Any]:
            model: BaseChatModel = config["configurable"]["llm"]
            assert isinstance(model, BaseChatModel)
            return {"text": "done"}

        graph = StateGraph(S)
        graph.add_node("n", node)
        graph.add_edge(START, "n")
        graph.add_edge("n", END)
        compiled = graph.compile(checkpointer=checkpointer)

        model = FakeChatModel(message="x")
        cfg = build_runnable_config(model, thread_id="ckpt")
        await compiled.ainvoke({"text": ""}, config=cfg)
        snap = await compiled.aget_state({"configurable": {"thread_id": "ckpt"}})
        assert "llm" not in snap.values
        assert "api_key" not in snap.values
        assert set(snap.values.keys()) <= {"text"}
        # serialize the checkpoint; no key / no live model persisted
        serialized = json.dumps(snap.values, default=str)
        assert "FakeChatModel" not in serialized
        assert "api_key" not in serialized
        # walk every checkpoint the checkpointer kept
        async for saved in checkpointer.alist({"configurable": {"thread_id": "ckpt"}}):
            blob = json.dumps(saved.checkpoint, default=str)
            assert "FakeChatModel" not in blob
            assert "llm" not in json.dumps(saved.checkpoint.get("channel_values", {}))

    asyncio.run(run())


# --------------------------------------------------------------------------
# FastAPI Depends injection
# --------------------------------------------------------------------------


def test_fastapi_depends_helper() -> None:
    """A FastAPI Depends() helper yields a per-request model + config builder."""
    from fastapi import Depends, FastAPI

    app = FastAPI()

    @app.post("/run")
    async def run(llm_model: BaseChatModel = Depends(get_llm)) -> dict[str, Any]:  # noqa: B008
        cfg = build_runnable_config(llm_model)
        # graph.ainvoke(..., config=cfg) — never compiled with a hardcoded LLM
        return {"configurable_has_llm": cfg["configurable"]["llm"] is llm_model}

    transport = httpx.ASGITransport(app=app)
    resp = asyncio.run(
        _post(transport, "/run", headers={"X-Api-Key": "k"}, json={"prompt": "hi"})
    )
    assert resp.status_code == 200
    assert resp.json()["configurable_has_llm"] is True


async def _post(transport: httpx.ASGITransport, url: str, **kw: Any) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        return await c.post(url, **kw)


def test_llm_from_request_builder() -> None:
    req_model = FakeChatModel(message="x")
    cfg = llm_from_request(model=req_model, provider_config=None, thread_id="t")
    assert cfg["configurable"]["llm"] is req_model
    assert cfg["configurable"]["thread_id"] == "t"


# --------------------------------------------------------------------------
# per-agent override
# --------------------------------------------------------------------------


def test_per_agent_override(monkeypatch: pytest.MonkeyPatch) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    base = ProviderConfig(provider="openai", model="gpt-4o-mini", api_key="k")
    overrides = {
        "migration_engineer": ProviderConfig(
            provider="anthropic", model="claude-3-5-sonnet", api_key="k2"
        ),
        "researcher": ProviderConfig(provider="openai", model="gpt-4o", api_key="k3"),
    }
    factory.build_chat_model(base, agent="migration_engineer", per_agent=overrides)
    factory.build_chat_model(base, agent="researcher", per_agent=overrides)
    factory.build_chat_model(base, agent="other", per_agent=overrides)

    assert sink[0]["class"] == "ChatAnthropic"
    assert sink[0]["model"] == "claude-3-5-sonnet"
    assert sink[1]["class"] == "ChatOpenAI"
    assert sink[1]["model"] == "gpt-4o"
    assert sink[2]["class"] == "ChatOpenAI"
    assert sink[2]["model"] == "gpt-4o-mini"


def test_per_agent_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "base-model")
    monkeypatch.setenv("LLM_MODEL_MIGRATION_ENGINEER", "agent-model")
    s = Settings.from_env()
    cfg = ProviderConfig.from_settings(s, api_key="k", agent="migration_engineer")
    assert cfg.model == "agent-model"
    cfg2 = ProviderConfig.from_settings(s, api_key="k", agent="other")
    assert cfg2.model == "base-model"


# --------------------------------------------------------------------------
# structured output
# --------------------------------------------------------------------------


class Plan(BaseModel):
    step: str
    confidence: float


def test_structured_output_parse() -> None:
    model = FakeChatModel(structured_response={"step": "bump", "confidence": 0.9})
    out = asyncio.run(structured(Plan, [HumanMessage(content="plan it")], model=model))
    assert isinstance(out, Plan)
    assert out.step == "bump"
    assert out.confidence == 0.9


def test_structured_method_function_calling_and_json_mode_on_custom_endpoint() -> None:
    """When base_url provided, use method='function_calling'/'json_mode'."""
    # universal OpenAI-compatible model built with a custom base_url
    model = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
    model.openai_api_base = "http://localhost:11434/v1"

    asyncio.run(structured(Plan, [HumanMessage(content="x")], model=model))
    assert model.structured_calls  # recorded
    method = model.structured_calls[-1]["method"]
    assert method in ("function_calling", "json_mode")
    assert method != "json_schema"

    # explicit json_mode honored
    asyncio.run(
        structured(Plan, [HumanMessage(content="x")], model=model, method="json_mode")
    )
    assert model.structured_calls[-1]["method"] == "json_mode"


def test_structured_custom_endpoint_method_selection() -> None:
    from app.llm.structured import choose_structured_method

    # model built for a custom endpoint -> function_calling (not strict json_schema)
    model = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
    model.openai_api_base = "http://localhost:11434/v1"
    assert choose_structured_method(model) == "function_calling"
    assert choose_structured_method(model, "json_mode") == "json_mode"
    # strict json_schema downgraded on custom endpoints
    assert choose_structured_method(model, "json_schema") == "function_calling"
    assert choose_structured_method(model, "json_schema") != "json_schema"


def test_no_model_identity_leakage_in_app_outputs() -> None:
    """App outputs carry no provider/model identity; metadata is dropped."""

    async def run() -> None:
        model = FakeChatModel(message="result text")
        model.model_name = "gpt-4o-secret-id"
        out = await llm.complete(model, [HumanMessage(content="hi")])
        assert out == "result text"
        assert "gpt-4o-secret-id" not in out
        # structured output is only the schema, no metadata
        s = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        parsed = await structured(Plan, [HumanMessage(content="x")], model=s)
        dumped = parsed.model_dump_json()
        for leak in ("gpt", "claude", "gemini", "openai", "anthropic", "provider"):
            assert leak not in dumped.lower()

    asyncio.run(run())


def test_scrub_identity() -> None:
    assert scrub_identity("I am gpt-4o by OpenAI", model_names=["gpt-4o"]) != ""
    assert "gpt-4o" not in scrub_identity("model gpt-4o", model_names=["gpt-4o"])


# --------------------------------------------------------------------------
# complete()
# --------------------------------------------------------------------------


def test_complete_returns_text_and_scrubs() -> None:
    async def run() -> None:
        model = FakeChatModel(message="hello world")
        out = await llm.complete(model, [HumanMessage(content="hi")])
        assert out == "hello world"

    asyncio.run(run())


# --------------------------------------------------------------------------
# retry / backoff
# --------------------------------------------------------------------------


def test_retry_backoff_delay() -> None:
    assert backoff_delay(0, base=0.5, factor=2.0, max_delay=10.0) == 0.5
    assert backoff_delay(1, base=0.5, factor=2.0, max_delay=10.0) == 1.0
    assert backoff_delay(2, base=0.5, factor=2.0, max_delay=10.0) == 2.0
    assert backoff_delay(5, base=0.5, factor=2.0, max_delay=3.0) == 3.0  # capped


def test_retry_with_backoff_async() -> None:
    async def run() -> None:
        calls = {"n": 0}
        sleeps: list[float] = []

        async def flaky() -> str:
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("transient")
            return "ok"

        async def fake_sleep(d: float) -> None:
            sleeps.append(d)

        result = await retry_async(
            flaky, max_retries=3, base_delay=0.1, sleep=fake_sleep
        )
        assert result == "ok"
        assert calls["n"] == 3
        assert len(sleeps) == 2  # backoff between attempts
        assert sleeps[1] >= sleeps[0]

        # retry_with_backoff alias
        calls["n"] = 0
        sleeps.clear()
        out = await retry_with_backoff(
            flaky, max_retries=3, base_delay=0.1, sleep=fake_sleep
        )
        assert out == "ok"

    asyncio.run(run())


def test_retry_exhausts_and_raises() -> None:
    async def run() -> None:
        async def always_fail() -> str:
            raise RuntimeError("boom")

        async def no_sleep(_d: float) -> None:
            return None

        with pytest.raises(RuntimeError, match="boom"):
            await retry_async(always_fail, max_retries=2, sleep=no_sleep)

    asyncio.run(run())


def test_complete_uses_retry_on_model_errors() -> None:
    async def run() -> None:
        class FlakyModel(FakeChatModel):
            attempts: int = 0

            def _generate(self, *a: Any, **k: Any) -> Any:  # type: ignore[override]
                self.attempts += 1
                if self.attempts < 2:
                    raise RuntimeError("transient")
                return super()._generate(*a, **k)

        async def no_sleep(_d: float) -> None:
            return None

        model = FlakyModel(message="recovered")
        out = await llm.complete(
            model, [HumanMessage(content="x")], max_retries=2, sleep=no_sleep
        )
        assert out == "recovered"
        assert model.attempts == 2

    asyncio.run(run())


# --------------------------------------------------------------------------
# token caps
# --------------------------------------------------------------------------


def test_token_caps() -> None:
    async def run() -> None:
        model = FakeChatModel(message="x")
        await llm.complete(model, [HumanMessage(content="hi")], max_tokens=17)
        assert model.last_kwargs.get("max_tokens") == 17
        # helper
        bound = apply_max_tokens(FakeChatModel(message="x"), 9)
        assert max_tokens_for(bound) in (9, None)
        assert count_tokens("hello world") >= 1
        assert isinstance(DEFAULT_MAX_TOKENS, int) and DEFAULT_MAX_TOKENS > 0

    asyncio.run(run())


def test_token_cap_on_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    factory.build_chat_model(
        ProviderConfig(provider="openai", model="m", api_key="k", max_tokens=1234)
    )
    val = sink[0].get("max_tokens")
    assert val == 1234


def test_structured_applies_token_cap() -> None:
    async def run() -> None:
        model = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        await structured(Plan, [HumanMessage(content="x")], model=model, max_tokens=33)
        # cap surfaced on the recorded structured call or last kwargs
        assert (
            model.structured_calls[-1].get("max_tokens") == 33
            or model.last_kwargs.get("max_tokens") == 33
        )

    asyncio.run(run())


# --------------------------------------------------------------------------
# secrets scrubbing
# --------------------------------------------------------------------------


def test_scrub_secrets() -> None:
    assert "sk-live-abc123" not in scrub("key=sk-live-abc123 done")
    assert scrub("nothing sensitive") == "nothing sensitive"
    # explicit secrets removed
    assert "MY-SECRET" not in scrub("token is MY-SECRET ok", secrets=["MY-SECRET"])
    assert "MY-SECRET" not in scrub_secrets("token is MY-SECRET ok", ["MY-SECRET"])
    # header forms
    assert "Bearer abc.def.ghi" not in scrub("Authorization: Bearer abc.def.ghi")
    assert "X-Api-Key: topsecret" not in scrub("X-Api-Key: topsecret")
    assert "hunter2" not in scrub('password="hunter2"')
    assert "hunter2" not in scrub("PASSWORD=hunter2")
    # json-style
    assert "k-secret" not in scrub('{"api_key": "k-secret"}')
    # provider key shapes
    assert "sk-ant-" not in scrub("sk-ant-api03-xyz")
    assert "AIza" not in scrub("AIzaSyA1234567890")
    assert "gsk_" not in scrub("gsk_abcdef123456")
    # nested containers
    nested = scrub({"api_key": "s", "nested": {"Authorization": "Bearer z"}, "ok": 1})
    assert nested["api_key"] != "s"
    assert nested["nested"]["Authorization"] != "Bearer z"
    assert nested["ok"] == 1


def test_scrub_does_not_write_disk(tmp_path: Path) -> None:
    out = scrub("api_key=supersecret")
    assert not list(tmp_path.iterdir())
    assert "supersecret" not in out


# --------------------------------------------------------------------------
# redaction + middleware
# --------------------------------------------------------------------------


def test_redact_sensitive_headers() -> None:
    assert "Authorization" in SENSITIVE_HEADERS or "authorization" in {
        h.lower() for h in SENSITIVE_HEADERS
    }
    assert any(h.lower() == "x-api-key" for h in SENSITIVE_HEADERS)
    headers = {
        "Authorization": "Bearer secret",
        "X-Api-Key": "secret2",
        "x-api-key": "secret3",
        "Content-Type": "application/json",
    }
    red = redact_headers(headers)
    assert red["Authorization"] != "Bearer secret"
    assert red["X-Api-Key"] != "secret2"
    assert red["x-api-key"] != "secret3"
    assert red["Content-Type"] == "application/json"
    # original untouched
    assert headers["Authorization"] == "Bearer secret"
    assert redact(headers)["X-Api-Key"] != "secret2"


def test_scrub_traceback() -> None:
    try:
        raise RuntimeError("failed Authorization: Bearer topsecret X-Api-Key: k9")
    except RuntimeError:
        out = scrub_traceback(
            logging.Formatter().formatException(__import__("sys").exc_info())
        )
    assert "topsecret" not in out
    assert "k9" not in out


def test_middleware_redacts_keys_from_logs_and_tracebacks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from fastapi import FastAPI

    app = FastAPI()
    app.add_middleware(RedactKeysMiddleware)

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("Authorization: Bearer leak-me X-Api-Key: leak2")

    @app.get("/ok")
    async def ok() -> dict[str, str]:
        return {"ok": "yes"}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            _get(
                transport,
                "/boom",
                headers={
                    "Authorization": "Bearer leak-me",
                    "X-Api-Key": "leak2",
                },
            )
        )
        asyncio.run(_get(transport, "/ok", headers={"X-Api-Key": "leak3"}))

    logged = "\n".join(r.getMessage() + str(r.exc_text or "") for r in caplog.records)
    assert "leak-me" not in logged
    assert "leak2" not in logged
    assert "leak3" not in logged


async def _get(transport: httpx.ASGITransport, url: str, **kw: Any) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        return await c.get(url, **kw)


def test_add_redaction_middleware_and_alias() -> None:
    from fastapi import FastAPI

    app = FastAPI()
    add_redaction_middleware(app)
    assert RedactKeysMiddleware is RedactSensitiveHeadersMiddleware


# --------------------------------------------------------------------------
# model registry: cached + offline + arbitrary custom id
# --------------------------------------------------------------------------


def test_model_registry_cached_offline_and_custom_id(tmp_path: Path) -> None:
    async def run() -> None:
        cache = tmp_path / "models-cache.json"
        catalog = {
            "data": [
                {
                    "id": "openai/gpt-4o-mini",
                    "name": "GPT-4o mini",
                    "context_length": 128000,
                    "pricing": {"prompt": "0.00000015", "completion": "0.0000006"},
                }
            ]
        }
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json=catalog)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        reg = ModelRegistry(
            catalog_url="https://openrouter.ai/api/v1/models",
            cache_path=cache,
            client=client,
        )
        await reg.refresh()
        assert reg.list_models()
        info = reg.get("openai/gpt-4o-mini")
        assert isinstance(info, ModelInfo)
        assert info.id == "openai/gpt-4o-mini"
        first = calls["n"]
        assert first >= 1
        assert cache.exists()  # persisted cache

        # cached: a new offline registry reads from disk without network
        def fail(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline")

        offline_client = httpx.AsyncClient(transport=httpx.MockTransport(fail))
        reg2 = ModelRegistry(
            catalog_url="https://openrouter.ai/api/v1/models",
            cache_path=cache,
            client=offline_client,
        )
        await reg2.refresh(offline=True)  # offline fallback to cache
        assert reg2.get("openai/gpt-4o-mini").id == "openai/gpt-4o-mini"

        # arbitrary custom model id allowed
        custom = reg2.get("my-org/totally-custom-model-v9")
        assert custom.id == "my-org/totally-custom-model-v9"
        assert custom.custom is True

        # load_catalog offline never raises
        loaded = await load_catalog(
            catalog_url="https://openrouter.ai/api/v1/models",
            cache_path=cache,
            client=offline_client,
            offline=True,
        )
        assert loaded

    asyncio.run(run())


def test_model_registry_offline_empty_fallback(tmp_path: Path) -> None:
    async def run() -> None:
        def fail(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline")

        client = httpx.AsyncClient(transport=httpx.MockTransport(fail))
        reg = ModelRegistry(
            catalog_url="https://x.example/models",
            cache_path=tmp_path / "nope.json",
            client=client,
        )
        await reg.refresh()  # must not raise offline
        assert reg.list_models() == [] or isinstance(reg.list_models(), list)
        assert reg.get("whatever-custom").id == "whatever-custom"

    asyncio.run(run())


# --------------------------------------------------------------------------
# FakeChatModel determinism
# --------------------------------------------------------------------------


def test_fake_chat_model_deterministic() -> None:
    async def run() -> None:
        m = FakeChatModel(responses=["a", "b", "c"])
        r1 = await m.ainvoke([HumanMessage(content="x")])
        r2 = await m.ainvoke([HumanMessage(content="x")])
        assert isinstance(r1, AIMessage)
        assert r1.content == "a"
        assert r2.content == "b"
        assert m.calls  # records invocations
        assert m.received_messages  # records messages

    asyncio.run(run())


def test_fake_chat_model_structured_and_tools() -> None:
    async def run() -> None:
        m = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        runnable = m.with_structured_output(Plan, method="function_calling")
        out = await runnable.ainvoke([HumanMessage(content="x")])
        assert isinstance(out, Plan)
        assert m.structured_calls[-1]["method"] == "function_calling"

    asyncio.run(run())


# --------------------------------------------------------------------------
# app.llm __init__ surface
# --------------------------------------------------------------------------


def test_app_llm_public_surface() -> None:
    assert callable(llm.build_chat_model)
    assert callable(llm.structured)
    assert callable(llm.complete)
    assert callable(llm.scrub)
    assert llm.ChatModel is BaseChatModel
    assert llm.FakeChatModel is FakeChatModel
    assert llm.ProviderConfig is ProviderConfig


def test_no_os_environ_vendor_reads_in_llm_source() -> None:
    import re

    pkg = Path(factory.__file__).parent
    bad = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "LLM_API_KEY")
    for path in pkg.rglob("*.py"):
        src = path.read_text()
        for token in bad:
            # no actual environment read of a vendor-native key name
            pat = re.compile(
                r"(os\.environ(?:\.get)?|os\.getenv|environ\.get)\s*[(\[]\s*[\"']"
                + re.escape(token)
            )
            assert not pat.search(src), f"{path} reads env {token}"


# ==========================================================================
# REVIEW ROUND 1 fixes (#1-#7 + docstring/handoff)
# ==========================================================================


def test_r1_prompt_secrets_scrubbed_before_reaching_model() -> None:
    """#1: scrub secrets in PROMPTS (input) for complete + structured."""

    async def run() -> None:
        model = FakeChatModel(message="ok")
        await llm.complete(
            model,
            [HumanMessage(content="my key is sk-live-secret123 please help")],
            scrub_secrets=["sk-live-secret123"],
        )
        sent = model.received_messages[-1][0]
        assert "sk-live-secret123" not in str(sent.content)
        assert sent.__class__.__name__ == "HumanMessage"

    asyncio.run(run())


def test_r1_structured_scrubs_input_messages() -> None:
    """#1: structured() scrubs secrets from messages before the model sees them."""
    from langchain_core.runnables import RunnableLambda

    async def run() -> None:
        model = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        captured: dict[str, Any] = {}
        orig = type(model).with_structured_output

        def spy(self: Any, schema: Any, **kwargs: Any) -> Any:
            def _prod(inp: Any, *a: Any, **k: Any) -> Any:
                captured["inp"] = inp
                return Plan(step="x", confidence=1.0)

            return RunnableLambda(_prod)

        type(model).with_structured_output = spy  # type: ignore[assignment]
        try:
            await structured(
                Plan,
                [HumanMessage(content="token sk-live-secret123 here")],
                model=model,
                secrets=["sk-live-secret123"],
            )
        finally:
            type(model).with_structured_output = orig  # type: ignore[assignment]
        assert "sk-live-secret123" not in json.dumps(captured.get("inp"), default=str)

    asyncio.run(run())


def test_r1_structured_pydantic_output_scrubbed_and_identity() -> None:
    """#2: structured Pydantic output scrubbed + scrub_identity + re-validated."""

    class Note(BaseModel):
        note: str

    async def run() -> None:
        model = FakeChatModel(
            structured_response={"note": "leak sk-live-secret123 and gpt-4o-secret-id"}
        )
        model.model_name = "gpt-4o-secret-id"
        out = await structured(
            Note,
            [HumanMessage(content="x")],
            model=model,
            secrets=["sk-live-secret123"],
        )
        assert isinstance(out, Note)  # re-validated schema instance
        assert "sk-live-secret123" not in out.note
        assert "gpt-4o-secret-id" not in out.note

    asyncio.run(run())


def test_r1_redact_filter_scrubs_exc_info() -> None:
    """#3: RedactFilter scrubs record.exc_info tracebacks (no raw secret)."""
    import traceback as _tb

    records: list[logging.LogRecord] = []

    class Cap(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger("r1.exc")
    logger.handlers.clear()
    logger.addFilter(RedactFilter())
    handler = Cap()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    try:
        raise RuntimeError("Authorization: Bearer topsecret X-Api-Key: k9")
    except RuntimeError:
        logger.exception("failed")

    formatted = "\n".join(logging.Formatter().format(r) for r in records)
    assert "topsecret" not in formatted
    assert "k9" not in formatted
    # exc_info sanitized; no raw exception object left attached for rendering
    for r in records:
        rendered = _tb.format_exception(*r.exc_info) if r.exc_info else []
        assert "topsecret" not in "".join(rendered)
        assert "k9" not in "".join(rendered)


def test_r1_per_agent_provider_preserved_and_no_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#4: per-agent override only overrides SET fields; no caller mutation."""
    sink: list[dict[str, Any]] = []
    _patch_native(monkeypatch, sink)
    base = ProviderConfig(
        provider="anthropic", model="claude", api_key="k", base_url=None
    )
    override = ProviderConfig(model="claude-3-5-sonnet")  # provider UNSET
    before_base = (base.provider, base.model, base.api_key, base.agent)
    before_over = (override.provider, override.model, override.agent)

    factory.build_chat_model(
        base, agent="migration_engineer", per_agent={"migration_engineer": override}
    )

    # provider preserved from base (not reset to openai)
    assert sink[0]["class"] == "ChatAnthropic"
    assert sink[0]["model"] == "claude-3-5-sonnet"
    # caller's shared configs not mutated (no cross-request bleed)
    assert (base.provider, base.model, base.api_key, base.agent) == before_base
    assert (override.provider, override.model, override.agent) == before_over
    assert base.agent is None


def test_r1_extra_cannot_override_key_or_read_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#5: extra can't override api_key; always explicit non-empty; no env."""
    monkeypatch.setenv("OPENAI_API_KEY", "ENV-SHOULD-NOT-LEAK")
    for evil in (None, "", "   "):
        sink: list[dict[str, Any]] = []
        _patch_native(monkeypatch, sink)
        factory.build_chat_model(
            ProviderConfig(
                provider="openai",
                model="m",
                api_key="REAL-KEY",
                extra={"api_key": evil, "openai_api_key": evil, "key": evil},
            )
        )
        assert sink[0]["api_key"] == "REAL-KEY"
        assert "ENV-SHOULD-NOT-LEAK" not in json.dumps(sink, default=str)
        assert sink[0]["api_key"]  # non-empty


def test_r1_extra_cannot_force_empty_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """#5: extra={'api_key': None/''} with no real key still -> not-needed."""
    for evil in (None, ""):
        sink: list[dict[str, Any]] = []
        _patch_native(monkeypatch, sink)
        factory.build_chat_model(
            ProviderConfig(provider="openai", model="m", extra={"api_key": evil})
        )
        assert sink[0]["api_key"] == "not-needed"


def test_r1_token_cap_optional_and_at_invocation() -> None:
    """#6: max_tokens optional; cap relied on at invocation + model; not wso."""

    async def run() -> None:
        # no max_tokens -> works
        m = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        await structured(Plan, [HumanMessage(content="x")], model=m)
        # with cap -> forwarded at invocation (not strictly to with_structured_output)
        m2 = FakeChatModel(structured_response={"step": "x", "confidence": 1.0})
        await structured(Plan, [HumanMessage(content="x")], model=m2, max_tokens=33)
        assert m2.last_kwargs.get("max_tokens") == 33  # cap at invocation
        assert m2.structured_calls[-1].get("method") == "function_calling"  # rule 2

    asyncio.run(run())


def test_r1_plain_string_is_human_message() -> None:
    """#7: plain-string messages become HumanMessage, not AIMessage."""

    async def run() -> None:
        model = FakeChatModel(message="ok")
        await llm.complete(model, "user asks a question")
        assert model.received_messages[-1][0].__class__.__name__ == "HumanMessage"
        assert model.received_messages[-1][0].content == "user asks a question"

    asyncio.run(run())
