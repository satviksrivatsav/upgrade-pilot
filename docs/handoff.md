# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot` **Branch:** `dev` **HEAD:** `3db5ee3`
**Verify:** `cd backend && uv sync --extra native && uv run pytest -q` → **501 passed**; `uv run ruff check .` + `ruff format --check .` clean. No remote ops; no `.superpowers`; docs only `docs/{AGENTS,spec,plan,handoff}.md`.

## Immediate past — Task 2: Configure-once, scrubbing, logging handler, offline no-op

**Built (new `backend/app/observability/`):**
- `settings.py` — `ObservabilitySettings` (frozen; `from_settings(settings)`; `enabled` `LOGFIRE_ENABLED`/`UPGRADE_PILOT_OBSERVABILITY_ENABLED` default true; `send_to_logfire` `"if-token-present"` default, `False` when `LOGFIRE_SEND_TO_LOGFIRE` false; `environment` `LOGFIRE_ENVIRONMENT`; `service_name` `LOGFIRE_SERVICE_NAME` or `upgrade-pilot`; `service_version` `LOGFIRE_SERVICE_VERSION`; `console` `LOGFIRE_CONSOLE` default false; `capture_payloads` `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS` default false; `data_dir` `.logfire`; `SendToLogfire` type).
- `setup.py` — `configure_observability(settings, *, force=False)` (configure-once `_configured`, idempotent; `token=os.environ.get("LOGFIRE_TOKEN") or None` read **inside** fn; `logfire.configure(send_to_logfire, token, service_name, service_version, environment, console, scrubbing=scrubbing_options(), data_dir, metrics=logfire.MetricsOptions(), inspect_arguments=False)`; adds `logfire.LogfireLoggingHandler` to root once; **guarded `_safe`, never raises**, scrubbed error via `app.llm.scrub`+`app.secrets.scrub`; disabled/tokenless no-op); `force_flush(timeout_millis)`, `shutdown(timeout_millis)` guarded.
- `scrub.py` — `scrubbing_options()`→`logfire.ScrubbingOptions(extra_patterns=...)`; `SECRET_PATTERNS` (no inline `(?i)`, match-time `re.IGNORECASE`; `*_KEY`/`*_TOKEN`/`*_SECRET`, `authorization`, `x-api-key`, `x-llm-api-key`, `api_key`, `password`, `.env`, connection strings `scheme://user:pass@…`, `LOGFIRE_TOKEN`, `bearer…`, `passwd`, `passphrase`, `secret_key`, `apikey`, scheme list); `scrub_text`, `scrub_attributes` (recursive; sensitive keys→`***REDACTED***`; input unmutated; reuse `app.llm.scrub.scrub`+`app.secrets.scrub.scrub`; `REDACTED`).
- `__init__.py` — `__all__` trimmed to existing surface (removed `log_event`/`span`/`traced` placeholders added in Task 1; those land in Tasks 4/9).
**Modified:** `app/config.py` additive `logfire_enabled`, `logfire_environment`, `logfire_service_name`, `logfire_service_version`, `logfire_send_to_logfire` (`bool|Literal['if-token-present']`, env `LOGFIRE_SEND_TO_LOGFIRE`, default `if-token-present`; **no `LOGFIRE_TOKEN` field**), `logfire_console`, `llm_capture_payloads`; `app/main.py` `configure_observability(settings)` at top of `create_app`; `.gitignore` `.logfire/`.
**Tests:** `backend/tests/observability/test_setup.py` (+`tests/observability/__init__.py` to avoid `test_scrub` module-name collision with `tests/secrets`) `test_disabled_observability_is_noop`, `test_send_to_logfire_false` (capfire), `test_no_token_is_offline_noop`, `test_configure_observability_idempotent`, `test_token_not_stored_in_settings_or_app_state`, `test_instrumentation_failure_is_logged_not_raised`, `test_logfire_logging_handler_installed`, `test_force_flush_and_shutdown_guarded`, `test_no_logfire_token_in_settings`, `test_observability_settings_from_settings_defaults`, `test_additive_settings_fields_exist`, `test_scrub_helpers_reexported`; `test_scrub.py` `test_scrubbing_options_redact_secret_shapes`, `test_scrubbing_options_returns_logfire_type`, `test_scrub_text_removes_secret_shapes`, `test_scrub_attributes_redacts_sensitive_keys_and_values`. RED→GREEN observed. **501 passed.**
**Pinned API verified on `logfire==6.1.0`.** `docs/plan.md` Task 2 → `[x]`.
**Commits:** `54d23d7..3db5ee3`; `Task 2: complete (commits 54d23d7..3db5ee3, review clean)`.

## Rulings made

- **Process:** `.superpowers/sdd` workspace NOT created (repo bans `.superpowers`/junk); `docs/handoff.md`+`docs/plan.md` are the ledger. (Task 1)
- **Default `logfire_enabled=True`** but effective no-op when disabled/tokenless + `console=False` + no exporter; additive; `send_to_logfire="if-token-present"`. Cost if wrong: a noisy extra logging handler on existing suite — checked 501 green.
- **`logfire_send_to_logfire` type `bool | Literal['if-token-present']`**; env parse `if-token-present`/bool. (spec §14)
- **`_safe_log` renders scrubbed traceback, does NOT pass raw `exc_info`**; no silent swallowing; outer last-resort `return`. (no-silent-anything + secrets)
- **`configure_observability(..., force=...)`** added; capfire resets `_configured`. Default call sites pass nothing.
- **No `app.observability` `log_event`/`span`/`traced` re-exports yet** (Tasks 4/9). 
- **`metrics=logfire.MetricsOptions()`, `inspect_arguments=False`, `console=False`, `data_dir=".logfire"`** verified pinned names; `.logfire/` gitignored.
- **`tests/observability/__init__.py`** added; no spec/locked-contract change.

## Immediate next — Task 3: FastAPI instrumentation + request logging + metrics hook

Per `docs/plan.md` Task 3 (TDD `test_fastapi_instrumentation.py` first; RED→GREEN; commit; update `docs/plan.md`+`docs/handoff.md`; append `Task 3: complete (commits <base7>..<head7>, review clean)`). BASE = `3db5ee3`.

- **Create:** `backend/app/observability/middleware.py` — `RequestLogMiddleware`, `HttpMetricsMiddleware` (pure ASGI; SSE-safe; skip WebSocket).
- **Modify:** `backend/app/api/app.py`, `backend/app/main.py`.
- **Produces:** `install_fastapi_instrumentation(app, settings)`; first `configure_observability(settings)` (idempotent), then `logfire.instrument_fastapi(app, capture_headers=False, excluded_urls="openapi.json,docs,redoc")`; **do NOT exclude `/health`**.
- **Keep `add_redaction_middleware(app)` where it is; do NOT reorder**; `capture_headers=False`; root `RedactFilter` still scrubs.
- `RequestLogMiddleware`: `http.request.start`/`http.request.complete` (method/route/status); on exception `logfire.exception` + re-raise; skip `scope["type"] != "http"`.
- Call after app built before `return app` in `create_api_app`, guarded `_safe`.
- **Tests:** `test_health_request_emits_span_and_log`, `test_request_logs_have_no_secret_header`, `test_redaction_filter_installed`, `test_health_not_excluded`, `test_sse_stream_not_buffered`.
- Full gate: `uv run pytest -q` (501+), `uv run ruff check .`, `ruff format`. No locked-contract change.
