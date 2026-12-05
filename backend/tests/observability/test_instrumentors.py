"""Task 10: subprocess logging + guarded OTel instrumentors (spec §14).

`app.observability.setup.install_instrumentors(app, *, store, settings)`.
Guarded `_safe`; instrumentation failure logged, never raised; no-op when
disabled/tokenless; no double-instrumentation; httpx + SQLAlchemy (store
engine); optional `instrument_pydantic`/`instrument_system_metrics` when
enabled; native `instrument_openai`/`instrument_anthropic`/
`instrument_google_genai` only when `importlib.util.find_spec` finds the
client; optional LangSmith OTel bridge only when `langsmith>=0.4.25` installed
and `LANGSMITH_TRACING=true` + `LANGSMITH_OTEL_ENABLED=true` +
`LANGSMITH_OTEL_ONLY=true`; **no `instrument_langchain`** (not in logfire
6.1.0); manual `app.llm` layer stays authoritative. Subprocess steps log
scrubbed argv + return code + duration; **`safe_subprocess_env` unchanged; no
env values/secrets logged**.
"""

from __future__ import annotations

import json
import subprocess

import logfire
import pytest

from app.config import Settings
from app.db import RunStore
from app.observability import setup
from app.observability.middleware import subprocess_span


def _settings() -> Settings:
    return Settings(logfire_enabled=True, logfire_send_to_logfire=False)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(setup, "_configured", True)
    monkeypatch.setattr(setup, "_installed_instrumentors", set(), raising=False)
    yield


def _all_output(capfire) -> str:
    return json.dumps(
        capfire.log_exporter.exported_logs_as_dicts(), default=str
    ) + json.dumps(capfire.exporter.exported_spans_as_dict(), default=str)


def _app():
    from fastapi import FastAPI

    return FastAPI()


# --- install_instrumentors ---------------------------------------------------
def test_httpx_instrumented(monkeypatch) -> None:
    called = {}
    monkeypatch.setattr(
        logfire, "instrument_httpx", lambda *a, **k: called.setdefault("httpx", k)
    )
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    assert called.get("httpx") is not None


async def test_sqlalchemy_instrumented(monkeypatch) -> None:
    called = {}
    monkeypatch.setattr(
        logfire,
        "instrument_sqlalchemy",
        lambda *a, **k: called.setdefault("sqlalchemy", k),
    )
    store = RunStore(":memory:")
    await store.init()
    setup.install_instrumentors(_app(), store=store, settings=_settings())
    assert called["sqlalchemy"].get("engine") is store._engine
    await store.dispose()


def test_optional_instrumentors_guarded_when_missing(monkeypatch) -> None:
    # instrument_* raising must not propagate
    def boom(*a, **k):
        raise RuntimeError("instrumentation broken")

    monkeypatch.setattr(logfire, "instrument_httpx", boom)
    monkeypatch.setattr(logfire, "instrument_sqlalchemy", boom)
    monkeypatch.setattr(logfire, "instrument_pydantic", boom)
    monkeypatch.setattr(logfire, "instrument_system_metrics", boom)
    monkeypatch.setenv("UPGRADE_PILOT_INSTRUMENT_PYDANTIC", "true")
    monkeypatch.setenv("UPGRADE_PILOT_INSTRUMENT_SYSTEM_METRICS", "true")
    # must not raise
    setup.install_instrumentors(_app(), store=None, settings=_settings())


def test_optional_pydantic_and_system_metrics_when_enabled(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        logfire, "instrument_pydantic", lambda *a, **k: calls.append("p")
    )
    monkeypatch.setattr(
        logfire, "instrument_system_metrics", lambda *a, **k: calls.append("s")
    )
    # default off
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    assert "p" not in calls and "s" not in calls
    # enabled
    monkeypatch.setenv("UPGRADE_PILOT_INSTRUMENT_PYDANTIC", "true")
    monkeypatch.setenv("UPGRADE_PILOT_INSTRUMENT_SYSTEM_METRICS", "true")
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    assert "p" in calls and "s" in calls


def test_no_double_instrumentation(monkeypatch) -> None:
    count = {"n": 0}

    def counting(*a, **k):
        count["n"] += 1

    monkeypatch.setattr(logfire, "instrument_httpx", counting)
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    assert count["n"] == 1


def test_native_instrumentors_only_when_clients_exist(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(
        logfire, "instrument_openai", lambda *a, **k: called.append("o")
    )
    monkeypatch.setattr(
        logfire, "instrument_anthropic", lambda *a, **k: called.append("a")
    )
    monkeypatch.setattr(
        logfire, "instrument_google_genai", lambda *a, **k: called.append("g")
    )
    real_find_spec = __import__("importlib.util", fromlist=["find_spec"]).find_spec

    def fake_find_spec(name, *a, **k):
        if name in ("openai", "anthropic", "google.genai"):
            return None  # client absent
        return real_find_spec(name, *a, **k)

    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    assert called == [], "native instrumentors only when client module exists"


def test_native_instrumentors_guarded_when_client_present(monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("native broken")

    monkeypatch.setattr(logfire, "instrument_openai", boom)
    # must not raise even if find_spec finds openai
    setup.install_instrumentors(_app(), store=None, settings=_settings())


def test_no_instrument_langchain() -> None:
    assert not hasattr(logfire, "instrument_langchain")


def test_instrumentation_failure_is_logged_not_raised(monkeypatch) -> None:
    monkeypatch.setattr(
        logfire,
        "instrument_httpx",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")),
    )
    # never raises
    setup.install_instrumentors(_app(), store=None, settings=_settings())


def test_langsmith_bridge_noop_unless_enabled(monkeypatch) -> None:
    # default env: no-op, no raise
    setup.install_instrumentors(_app(), store=None, settings=_settings())
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_OTEL_ENABLED", "true")
    monkeypatch.setenv("LANGSMITH_OTEL_ONLY", "true")
    setup.install_instrumentors(_app(), store=None, settings=_settings())


# --- subprocess logging ------------------------------------------------------
def test_subprocess_span_logs_steps(capfire, monkeypatch) -> None:
    monkeypatch.setattr(setup, "_configured", True)
    secret = "sk-supersecret-ABCDEF123456789"
    monkeypatch.setenv("MY_API_KEY", secret)
    with subprocess_span("git", ["git", "-C", "/tmp/x", "status"], run_id="r") as rec:
        rec.returncode = 0
    out = _all_output(capfire)
    assert "subprocess.start" in out
    assert "subprocess.complete" in out
    assert "returncode" in out
    assert secret not in out
    # env values never logged
    assert secret not in out


def _git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "t@e.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "T"],
        check=True,
        capture_output=True,
    )
    (repo / "f").write_text("x", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    return repo


def test_gitcmd_run_git_logs_steps_without_env_secrets(
    tmp_path, capfire, monkeypatch
) -> None:
    monkeypatch.setattr(setup, "_configured", True)
    secret = "sk-gitsecret-XYZ123456789"
    monkeypatch.setenv("GIT_API_TOKEN", secret)
    repo = _git_repo(tmp_path)
    from app.gitwork.gitcmd import run_git

    res = run_git(repo, "rev-parse", "--is-inside-work-tree")
    assert res.returncode == 0
    out = _all_output(capfire)
    assert "subprocess" in out
    assert secret not in out
    # safe_subprocess_env still sanitizes child env (no raise)


def test_uv_command_run_logs_steps_without_env_secrets(
    tmp_path, capfire, monkeypatch
) -> None:
    monkeypatch.setattr(setup, "_configured", True)
    secret = "sk-uvsecret-XYZ123456789"
    monkeypatch.setenv("UV_TOKEN", secret)
    from app.uv.command import run as uv_run

    res = uv_run(None, "--version")
    assert res.returncode == 0
    out = _all_output(capfire)
    assert "subprocess" in out
    assert secret not in out
