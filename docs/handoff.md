# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD:** `8853c6e`
**Verify:** `cd backend && uv sync --extra native && uv run pytest -q` → 485 passed; `uv run ruff check .` clean; `ruff format`. No remote ops.

## Immediate past — Task 1: `logfire` dependency + `app.observability` skeleton

- **Built:** `backend/app/observability/__init__.py` — package with `__all__`, PEP 562 lazy `__getattr__` re-exports, **no import-time side effects** (no `logfire.configure`, no network); `logfire` itself imported lazily on first attribute access.
- **Dependency:** `backend/pyproject.toml` + `backend/uv.lock` — `logfire[fastapi,httpx,sqlalchemy]>=6.1.0`, **pinned-resolved `logfire==6.1.0`** on Python 3.15. Verified pinned names: `configure`, `ScrubbingOptions(callback, extra_patterns, transform_string)`, `LogfireLoggingHandler`, `MetricsOptions`, `metric_counter/metric_histogram/metric_gauge`, `instrument_fastapi/httpx/sqlalchemy`, `force_flush(timeout_millis)`, `shutdown(timeout_millis, flush)`, `span`, `info`, `exception`, `logfire.testing.capfire`. `uv sync` alone removes `native`; use `uv sync --extra native`.
- **Test:** `backend/tests/observability/test_skeleton.py` (3 tests): `test_import_observability_package`, `test_import_logfire`, `test_disabled_is_noop` (blocks `socket.socket.connect`/`connect_ex` + `logfire.configure`, reloads package, asserts nothing called). RED→GREEN observed.
- **Full suite:** 485 passed (482 baseline + 3 new; baseline needs `uv sync --extra native`, else 2 `tests/llm` ImportErrors unrelated to this task).
- **Commit:** `8853c6e` (feat: add logfire dependency and observability package skeleton).
- **Ruling (Task 1):** `logfire[fastapi,httpx,sqlalchemy]>=6.1.0` — extras match Tasks 3/10 instrumentors; no invented cap; skeleton `__init__.py` defines only `__all__`+lazy accessors, no configure at import — cost if wrong is resolver/import failure, caught by `uv lock` + import test.
- **Ruling (process):** repo bans `.superpowers`/junk (`docs/AGENTS.md`); executing-plans' `.superpowers/sdd` workspace is **not** created — **`docs/handoff.md` + `docs/plan.md` are the ledger**; completion lines `Task N: complete (commits <base7>..<head7>, review clean)` appended here. User instruction overrides skill.
- **Pre-flight:** Task 1 produces `app.observability` + pinned `logfire`; Task 2 consumes `app.config.Settings` + env and builds `ObservabilitySettings`/`configure_observability`; Tasks 3–10 consume those (out of scope this task). No shared-interface conflicts.

**Task 1: complete (commits c15589c..8853c6e, review clean)**

## Immediate next — Task 2: Configure-once, scrubbing, logging handler, offline no-op

Per `docs/plan.md` Task 2 (TDD; `test_setup.py` + `test_scrub.py` first, watch RED→GREEN; commit `feat: configure-once observability...`; update `docs/plan.md` + `docs/handoff.md`; append `Task 2: complete (commits <base7>..<head7>, review clean)`):

- **Create:** `backend/app/observability/settings.py` (`ObservabilitySettings`, frozen, `from_settings(settings)`; `enabled` from `LOGFIRE_ENABLED`/`UPGRADE_PILOT_OBSERVABILITY_ENABLED`; `send_to_logfire` `"if-token-present"` default, `False` when `LOGFIRE_SEND_TO_LOGFIRE` false; `environment` `LOGFIRE_ENVIRONMENT`; `service_name` `LOGFIRE_SERVICE_NAME` or `upgrade-pilot`; `service_version` `LOGFIRE_SERVICE_VERSION`; `console` `LOGFIRE_CONSOLE`; `capture_payloads` `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS` default false; `data_dir`).
- **Create:** `backend/app/observability/setup.py` (`configure_observability(settings)`, `force_flush()`, `shutdown()`, guarded `_safe`); **Create:** `backend/app/observability/scrub.py` (`scrubbing_options()`, `scrub_attributes`, secret-shape patterns: `*_KEY`, `*_TOKEN`, `*_SECRET`, `authorization`, `x-api-key`, `x-llm-api-key`, `api_key`, `password`, `.env`, connection strings).
- **Modify:** `backend/app/config.py` additive fields (`logfire_enabled`, `logfire_environment`, `logfire_service_name`, `logfire_service_version`, `logfire_send_to_logfire`, `logfire_console`, `llm_capture_payloads`) — **never `LOGFIRE_TOKEN`**; **Modify:** `backend/app/main.py` call `configure_observability(settings)` at top of `create_app`.
- `configure_observability`: read `token = os.environ.get("LOGFIRE_TOKEN") or None` inside function; `logfire.configure(send_to_logfire=…, token=…, service_name=…, service_version=…, environment=…, console=…, scrubbing=logfire.ScrubbingOptions(extra_patterns=[…]), data_dir=…, metrics=…)`; add `logging.getLogger().addHandler(logfire.LogfireLoggingHandler())`; idempotent; `try/except Exception` → scrubbed standard-logging error, **never raise**; disabled/tokenless no-op; no token in `Settings`/`app.state`.
- **Tests:** `test_disabled_observability_is_noop`, `test_send_to_logfire_false` (+`capfire`), `test_no_token_is_offline_noop`, `test_configure_observability_idempotent`, `test_token_not_stored_in_settings_or_app_state`, `test_scrubbing_options_redact_secret_shapes`.
