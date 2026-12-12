# UpgradePilot — Backend

FastAPI + LangGraph backend, package **`backend.app`**, **Python 3.15**, **`uv`**-managed. Pydantic v2; SQLAlchemy 2 (async) + aiosqlite; `langchain-core` only (vendor SDKs optional `native` extra); httpx; uvicorn; pytest + pytest-asyncio; ruff. **No remote ops. Local repo only. No silent anything.**

Root project README: [`../README.md`](../README.md). Locked spec: [`../docs/spec.md`](../docs/spec.md).

---

## Run

```bash
cd backend
uv sync                                                  # Python 3.15 venv
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
# app = app.main.create_app(); create_app(settings: Settings|None)
# GET /health -> {"status":"healthy"}; OpenAPI /docs
```

`app.main.create_app` builds `app.api.create_api_app(settings=...)`, adds `/health`, `app.title="Upgrade Pilot v1.0.0"`, `app.state.settings`. Run from `backend/`. **CORS middleware** added (`fastapi.middleware.cors.CORSMiddleware`, permissive: `allow_origins=["*"]`, `allow_methods=["*"]`, `allow_headers=["*"]`, no credentials; added last = outermost app-added (OTel/logfire wraps outside when enabled); short-circuits preflight `OPTIONS`; SSE-safe; doesn't reorder redaction/observability middleware; same-origin / proxy still works; frontend `VITE_API_BASE`).

### Optional native LLM providers

```bash
uv sync --extra native   # langchain-openai + langchain-anthropic + langchain-google-genai
```

Core + `FakeChatModel` work **offline** without vendor packages; vendor classes lazily imported, `ImportError` guarded.

---

## Configuration (`app.config.Settings`, env-loaded)

Frozen dataclass; **explicit args win over env; defaults local-friendly; nothing secret stored**; `Settings.from_env()`. `bool`: `1/0,true/false,yes/no,on/off` (invalid→`ValueError`); `int` parse. **Nothing auto-loads `.env`** (set env in the process; no `python-dotenv` auto-loading; `.env` not committed; no secrets). **No `Settings.llm_api_key`. No vendor-native env keys read.**

| Env | Default |
|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./upgrade-pilot.db` (relative to `backend/` cwd) |
| `ARTIFACTS_ROOT` | `.upgrade-pilot/artifacts` |
| `TMP_ROOT` | `<system tmp>/upgrade-pilot-tmp` |
| `RETRY_BUDGET` | `2` |
| `EVIDENCE_LOOP_BUDGET` | `2` |
| `C_STRICT` | `false` |
| `ADD_TESTS` | `false` |
| `LLM_PROVIDER` | `""` |
| `LLM_MODEL` | `""` |
| `LLM_BASE_URL` | `""` |
| `LLM_MODEL_<AGENT>` | unset (per-agent model override; read from env directly) |
| `LOGFIRE_*` / `UPGRADE_PILOT_*` (observability) | see **Observability** below + `.env.example`; `LOGFIRE_TOKEN` env-only, never in `Settings`; additive, offline no-op when disabled/tokenless |

SQLite run store + disk artifacts + checkpoints + resume; **one active run per repo**; **no auth v1**; **single-user local**. `pytest` `asyncio_mode=auto`, `asyncio_default_fixture_loop_scope=function`, `pythonpath=["."]`, marker `network`.

---

## HTTP API

`app.api.create_api_app(store=...,settings=...,artifacts_root=...,graph_factory=...,checkpointer=...)`. JSON; `extra=forbid`; no auth v1. **Terminal**: `success`,`success-with-warnings`,`needs-manual-review`,`cancelled`,`error`. **Needs-manual-review never success.** Full table in [`../README.md`](../README.md#http-api-fastapi--sse-extraforbid-no-auth-v1). Summary:

- `GET /health`
- `POST /repos/inspect` `{path}` (+ optional `mono_repo: true`) → `RepoInfoResponse`; for `mono_repo=true` discovers a uv-managed sub-repo under the git root (spec §15); `GET /repos/{id}/checks`; `GET /repos/{id}/libraries`
- `GET /libraries/{dep}/versions`; `GET /libraries/{dep}/current`
- `POST /runs` `RunCreateRequest` (`confirm_direction` required; confirmation match; 422/409); background; **one active run per repo**
- `GET /runs`; `GET /runs/{id}`; `GET /runs/{id}/events` SSE (`since`,`follow`); `GET /runs/{id}/artifacts`; `GET /runs/{id}/evidence`; `GET /runs/{id}/patch`
- `POST /runs/{id}/approvals`; `POST /runs/{id}/pre-existing`; `POST /runs/{id}/cancel`; `POST /runs/{id}/retry`

**Schemas** (`app.api.schemas`): `RepoInspectRequest`,`RepoInfoResponse`,`LibrariesResponse`,`VersionsResponse`,`CurrentVersionResponse`,`SelectionConfirmation`,`RunCreateRequest`,`ApprovalRequest`,`PreExistingRequest`,`CancelRequest`,`RetryRequest`. **Events**: `run.created`,`gate.requested`,`gate.resumed`,`run.completed`,`run.cancelled`,`run.error`,`retry.retrigger`,+node events. **Secrets scrubbed**; `run.error` scrubbed; `app.llm.middleware.RedactKeysMiddleware` added; key headers redacted.

---

## Gates (`app.gates`)

**Two gates only** `gate1` (pre-migration report) / `gate2` (post-patch); **separate `pre_existing` modal** (`GATES={gate1,gate2}`, `PRE_EXISTING`, `ALL_REQUESTABLE`). `Approval{gate,decision,user,timestamp,notes}`; `request_gate`; `approve`/`reject` (async; persist via `RunStore.record_approval`; no timeout); `gate_outcome`; `normalize_decision`/`normalize_pre_existing` (**safe-default reject/abort**; `approve:false`→reject; explicit `proceed` required; unknown→reject/abort); **reject→cancelled**; pre-existing abort→cancelled/proceed→continue; **no per-retry gate**; `Command(resume=...)`; checkpoint resume; persisted approvals no timeout.

---

## Pipeline (`app.graph`, spec §3)

`build_graph(...)->CompiledGraph`; `GraphState(RunState)`; checkpointed; parallel Release Researcher ∥ Repository Analyst; `Sufficient Evidence?` N=2 (`evidence_loop_budget`); `Request More Evidence`→Supervisor; honest mechanical `app.graph.planning.generate_migration_plan`; retry loop N=2 (`retry_budget`, `app.retry`); `app.artifacts_out.emit_artifacts` report; `app.evidence.determine_status`; `app.retry` `extend_budget`/`retrigger`; **vendor-free**; per-request LLM `config["configurable"]["llm"]`; never persisted; no key. **No durable cross-process checkpointer in v1** (in-memory `MemorySaver`, injectable + `RunStore` per-node checkpoints).

**Verification (`app.verification.verify`, `app.checks`, `app.migration`, `app.retry`):** baseline on clean `main`; `app.checks.discover_checks`; run-if-present/skipped-if-absent pytest+mypy/pyright+ruff+lint/format; `CheckToggles`; clean `uv sync`; `app.migration.apply` + commit-per-attempt; originals byte-identical; no regressions vs baseline; `migration_caused|pre_existing|flaky|unrelated`; only migration-caused consumes budget; flaky re-run once; keep best-verified `score`; `c_strict`; `add_tests` new-only; pre-existing not blocking/not regression/never hidden + persistent warning; exhausted→`needs-manual-review` + best + full report + attempts + recommended manual fixes.

**uv (`app.uv`, spec §10):** `app.uv.sync`; `app.uv.upgrade_package(worktree,dep,target)` `uv lock --upgrade-package X==target`; no unrelated re-resolution; preserve `requires-python`/`.python-version` + pin policy; commit `uv.lock`; verify installed; project index; root member + chosen group; unrelated lock changes/removals rejected; target-owned transitive add/drop allowed; `read_current_version`,`list_dependencies`,`list_available_versions`,`preserve_pin_policy`,`preserve_python`,`app.uv.run`. Worktree accepted.

**Git (`app.gitwork`, spec §9):** `validate_repo`; `create_worktree(repo,run_id,dep,from,to,base="main")`; branch `upgrade-pilot/<dep>-<from>-to-<to>-<runid>`; clean `main`; no push/merge/history-rewrite/fetch; original tree untouched; `original_tree_untouched`; `snapshot`/`restore`; `commit_attempt`; `repo_lock` per-repo; `cleanup(run_id)`; keep for review; `app.gitwork.run_git` via `app.secrets.safe_subprocess_env`. `app.artifacts.Artifacts` `write_json/write_text/path_for` `<artifacts_root>/<run_id>/`.

---

## Artifacts (`app.artifacts_out`, `app.evidence`, spec §8/§5)

`app.artifacts_out.emit_artifacts` → **`evidence.json` + `migration-report.md` committed** + **sidecar** `<artifacts_root>/<run_id>/`; **`git format-patch <base>..HEAD -o format-patch/` + plain `migration.patch`** (`PATCH_NAME="migration.patch"`,`FORMAT_PATCH_DIR="format-patch"`,`EVIDENCE_JSON`,`REPORT_MD`,`OUTPUT_LAYOUT`,`EmitResult`); per-attempt commits retained; persistent `WarningLabel` always; originals byte-identical proven (`app.evidence.originals_proof`); patch applies to base; `git am`/`git apply`. **Per-change `Evidence`**: `{breaking_change,citation,usage(file:line,symbol,unresolved),confidence,before_after,why_safe,tests_added,verification_result}`; `app.evidence.build_evidence`; produced on `needs-manual-review`. Citations `{url_or_path,kind,version,snippet,accessed_at}`. `app.evidence.determine_status`. `migration-report.md` sections; warning label. Sidecar path-escape safe; `GET /runs/{id}/evidence`,`/artifacts`,`/patch`.

**Knowledge (`app.research`,`app.apidiff`,`app.impact`,`app.analysis`, spec §5/§6):** official migration guide + changelog + release notes (+PyPI/project repo); cache; offline flagged; no-official-guide fallback; **mechanical API diff `app.apidiff.diff_api`** (`added/removed/changed/deprecated`; `public_api`; `download_version`; `source="mechanical"`; no import of target; both directions); mechanical+verification outrank prose; conflicts surfaced; **no LLM-memory-as-evidence**; hypotheses verified; `app.analysis.analyze_repo` AST + symbol resolution + sweep + unresolved + reexports + dynamic; `app.impact.analyze_impact` sufficiency + gaps; unresolved→gap; user can attest; never silently `sufficient`. Sufficiency separate from verification. `app.retry` `recommended_manual_fixes`. `app.evidence` originals proof + `determine_status`. Q11 pre-existing modal + persistent warning + abort/proceed; proceed→`success-with-warnings`. `app.gates`. **No silent anything.**

---

## LLM (`app.llm`, spec §11; provider-agnostic BYOK)

See root README "LLM". `app.llm`: `ChatModel=BaseChatModel`; `ProviderConfig`; `build_chat_model` (3-tier; native-three / universal OpenAI-compatible / `.with_fallbacks`; per-agent; `native` extra; no env keys; explicit key; `not-needed`; base-url normalize); `build_chat_model_for_agent`; `structured`; `complete`; `retry_with_backoff`/`retry_async`; `apply_max_tokens`/`count_tokens`; `scrub`/`scrub_secrets`/`scrub_identity`; `redact`/`redact_headers`; `RedactKeysMiddleware`/`add_redaction_middleware`; `ModelRegistry`/`load_catalog`; `FakeChatModel`; `get_llm`/`build_runnable_config`/`inject_llm`/`llm_from_request`; `LLM_CONFIG_KEY="llm"`; `config["configurable"]["llm"]`; never in `State`/checkpoint; no key persisted; `app.llm.factory` sole provider instantiation; vendor-free core; **no model identity leakage**. Non-secret env `LLM_PROVIDER`/`LLM_MODEL`/`LLM_BASE_URL`+`LLM_MODEL_<AGENT>`. **No global keys; no vendor-native env.** `app.api` runs do **not** require an LLM key; pipeline v1 mechanical; honest. `app.secrets.scrub` + `safe_subprocess_env`. `app.llm.middleware` ASGI scrub.

---

## Observability (`app.observability`, Pydantic Logfire; spec §14; additive, offline-safe)

Optional **backend** observability; **no locked-contract / API / `app.llm`-output change**; frontend non-goal. **Three pillars:** structured **logs**, **traces/spans**, **metrics** (OpenTelemetry-backed **Pydantic Logfire**). **Configured once** at process startup (`app.main.create_app` / `app.api.create_api_app` → `configure_observability`, before any `instrument_*`); importing `app.observability` has **no side effects / no network**. **Optional + offline no-op when disabled or tokenless; instrumentation failure is logged, never raised** (guarded `_safe`); **no new required network**. Pinned `logfire[fastapi,httpx,sqlalchemy]`; resolved **`logfire==6.1.0`** by `uv.lock`; every `configure`/`ScrubbingOptions`/`LogfireLoggingHandler`/`instrument_*`/`metric_*`/`span`/`force_flush`/`shutdown`/`testing.capfire` name verified against pinned 6.1.0; **no `instrument_langchain`**.

**Package `app.observability`:** `ObservabilitySettings`/`configure_observability`/`force_flush`/`shutdown`/`scrubbing_options`/`scrub_attributes`/`install_fastapi_instrumentation`/`install_instrumentors`; `app.observability.api` `log_event`/`api_span`/`observe_endpoint` + `drive_log`/`harvest_log`/`build_log`; `app.observability.tracing` `span`/`traced`/`graph_node_span`/`traced_node`/`run_span` (`traced` logs + re-raises `Exception`, logs cancellation + re-raises `asyncio.CancelledError`, never swallows; scrubbed); `app.observability.metrics` recorders; `app.observability.llm` `trace_llm_call`/`trace_llm_call_sync`/`LLMSpan`/`trace_retry_attempt`/`LangChainLogfireCallbackHandler`/`extract_token_usage`; `app.observability.middleware` `RequestLogMiddleware`/`HttpMetricsMiddleware`/`subprocess_span` (pure ASGI, SSE-safe); `app.observability.scrub` `scrub_text`/`scrub_attributes`/`scrubbing_options`/`REDACTED`/`SECRET_PATTERNS`.

**Structured logs:** every `app.api` endpoint logs start + outcome + failure (incl `/health`, validation, lock acquire/reject, `run.created`, `_drive` start/end, `_harvest`, `_build`, `__interrupt__`→`gate.requested`, `gate.resumed`, approvals persisted, pre-existing abort→cancelled/proceed→continue, cancel, retry retrigger, artifacts served, SSE open/replay/live/close, `run.completed`/`run.cancelled`/`run.error`); pipeline + retry + gates + **uv/git/check subprocess** steps logged; structured attributes (`run_id`, `repo_path`, `dep`, `from_version`, `to_version`, `direction`, `gate`, `decision`, `status`, `kind`, …); **no f-strings**; `logfire.exception` + re-raise; `asyncio.CancelledError` not swallowed.

**Tracing:** nested spans `api → _drive (run_span) → graph node (traced_node) → llm → provider`; **run-id correlation**; trace-context propagation; `harvest`/`build`/`subprocess` spans; `build_graph` wraps each node once `traced_node(name, _timed_node(...))` (no routing change); `GraphInterrupt` not special-cased; SSE + `app.db.append_event` unchanged; cancellation/error paths close spans + emit scrubbed `span.error`/`span.cancelled`. `logfire.instrument_fastapi` (`capture_headers=False`, `excluded_urls=openapi.json,docs,redoc`, `/health` not excluded); `instrument_httpx`; `instrument_sqlalchemy(engine=<store engine>)`; optional guarded `instrument_pydantic`/`instrument_system_metrics` (`UPGRADE_PILOT_INSTRUMENT_PYDANTIC`/`..._SYSTEM_METRICS`); optional native `instrument_openai`/`instrument_anthropic`/`instrument_google_genai` only when the client is importable + guarded; optional **LangSmith→OTel bridge** only when `langsmith>=0.4.25` + `LANGSMITH_TRACING=true`+`LANGSMITH_OTEL_ENABLED=true`+`LANGSMITH_OTEL_ONLY=true`; **no double-instrumentation**; **manual `app.llm` layer authoritative**. Existing `app.llm.middleware.RedactSensitiveHeadersMiddleware`/`RedactFilter` ordering preserved.

**Metrics** (`logfire.metric_counter`/`metric_histogram`/`metric_gauge`; **`upgrade_pilot.*` + `gen_ai.*`; low-cardinality only; no `run_id`/raw text; bounded; `_safe`; `_drop`**): HTTP `upgrade_pilot.http.server.requests/.duration/.errors/.in_flight`; run `upgrade_pilot.runs.started/.completed/.failed/.cancelled/.active`; `upgrade_pilot.gate.requested/.resumed`; `upgrade_pilot.pre_existing.abort/.proceed`; `upgrade_pilot.retry.attempt`; `upgrade_pilot.verification.result`; `upgrade_pilot.graph.node.duration`; LLM `upgrade_pilot.llm.calls/.errors/.retries/.fallbacks/.structured/.duration/.tokens.input/.tokens.output/.tokens.total` + OTel `gen_ai.client.token.usage` + `gen_ai.client.operation.duration`. HTTP attrs `http.request.method`,`http.route` (template, fallback `unmatched`, not raw path),`http.response.status_code`,`error.type`. `.active` OTel gauge absolute `set`; in-process `set[run_id]` only for bookkeeping; active returns to zero. LLM metric attrs `gen_ai.system`,`gen_ai.request.model`,`llm.agent`,`llm.operation`,`llm.structured`,`error.type`,`gen_ai.token.type`; **unknown tokens NOT counted**; `Counter.add`/`Histogram.record`/`Gauge.set`. Optional system metrics.

**LLM observability (`app.llm` unchanged; `app.llm.factory` sole instantiator; no vendor import here):** one span per call + per retry attempt + per `structured` + per retry/fallback; `gen_ai.*` + `llm.*` (`gen_ai.system`,`gen_ai.request.model`,`gen_ai.operation.name`,`llm.operation`,`llm.agent`,`llm.structured`,`llm.structured_method`,`llm.schema`,`gen_ai.request.max_tokens`,`gen_ai.request.temperature`,`llm.message_count`,`llm.fallback`,`llm.retries`,`run_id`,`gen_ai.usage.{input,output,total}_tokens`,`llm.status`,`error.type`,`llm.duration_ms`); **token usage `unknown` when omitted, never fabricated**; guarded lazy hooks + optional `callbacks`/`observer=None`; `retry_async` optional `observer`; **no outputs change**. **Prompt/completion capture OPT-IN + scrubbed, DEFAULT off** (`UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS`; `gen_ai.prompt`/`gen_ai.completion`; `scrub`/`scrub_messages`/`scrub_secrets`).

**Secrets (hard; locked §11 + §14):** never log/telemeter secrets; reuse `app.llm.scrub.scrub`/`scrub_secrets`/`scrub_identity`/`scrub_messages`, `app.secrets.scrub`, `app.secrets.safe_subprocess_env`; redacted headers (`authorization`,`x-api-key`,`x-llm-api-key`,…); Logfire `ScrubbingOptions` extra patterns (`*_KEY`,`*_TOKEN`,`*_SECRET`,`authorization`,`x-api-key`,`x-llm-api-key`,`api_key`,`password`,`.env`,connection strings); `.env` not committed; `.logfire/` not committed; **BYOK key never logged; `LOGFIRE_TOKEN` never logged**. `logfire.configure(scrubbing=..., send_to_logfire=..., token=...)`; `token` read from `LOGFIRE_TOKEN` env **inside observability only**, **not** stored on `Settings`/`app.state`, **not** an LLM key.

**Env** (additive `app.config.Settings` + `LOGFIRE_*`; `send_to_logfire=False` in tests; `logfire.testing.capfire`; `send_to_logfire` default `if-token-present`, `false`→local; OTLP passthrough; `.env.example` placeholders; no token in `Settings`):

| Env | Default |
|---|---|
| `LOGFIRE_TOKEN` | unset (env only; never committed/logged; not an LLM key; not in `Settings`) |
| `LOGFIRE_ENABLED` / `UPGRADE_PILOT_OBSERVABILITY_ENABLED` | `true` (`false`→no-op) |
| `LOGFIRE_ENVIRONMENT` | unset |
| `LOGFIRE_SERVICE_NAME` | `upgrade-pilot` |
| `LOGFIRE_SERVICE_VERSION` | unset |
| `LOGFIRE_SEND_TO_LOGFIRE` | `if-token-present` (`true`/`false`/`if-token-present`) |
| `LOGFIRE_CONSOLE` | `false` |
| `LOGFIRE_DATA_DIR` | `.logfire` (git-ignored) |
| `UPGRADE_PILOT_LLM_CAPTURE_PAYLOADS` | `false` |
| `UPGRADE_PILOT_INSTRUMENT_PYDANTIC` / `UPGRADE_PILOT_INSTRUMENT_SYSTEM_METRICS` | `false` |
| `LANGSMITH_TRACING` / `LANGSMITH_OTEL_ENABLED` / `LANGSMITH_OTEL_ONLY` / `LANGSMITH_API_KEY` | unset (optional bridge; `langsmith>=0.4.25`; else no-op; `LANGSMITH_API_KEY` never logged) |
| OTLP passthrough | `OTEL_EXPORTER_OTLP_*` / `OTEL_SERVICE_NAME` (no new required network) |

**Testing:** `send_to_logfire=False`; `logfire.testing.capfire`; `logfire.force_flush()`; metric dicts under `data.data_points`; filter `upgrade_pilot.*`; `InMemoryMetricReader`. TDD; observability tests in `backend/tests/observability/`.

---

## Persistence (`app.db`)

`app.db.RunStore` async; SQLite (`DATABASE_URL`); `init`/`dispose`; `create_run`,`get`,`update_status`,`append_event`,`list_events`,`save_checkpoint`,`load_checkpoint`,`list_checkpoints`,`record_approval`,`list_approvals`,`list_runs`,`set_active_repo`,`try_acquire_repo_lock`,`release_repo_lock`,`get_active_run`. Append-only `RunEvent`; `_op_lock` serializes ops on shared in-memory SQLite; no UNIQUE race; `scrub`. `app.db.records` `RunRecord`,`Approval`,`RunEvent`. Disk artifacts + checkpoints + resume. `app.artifacts.Artifacts`.

---

## Verify (TDD; verify before claiming done)

```bash
cd backend
uv sync --extra native                 # full suite; `uv sync` core-only (2 LLM tests need `native`)
uv run pytest -q -m 'not network'      # offline full suite
uv run pytest -q                       # + network marker (configured package index)
uv run ruff check .
uv run ruff format --check .
uv run pytest -q tests/e2e             # real local git + uv e2e
```

Ruff config stock; `network` marker = "requires access to the configured package index". E2E uses generated local wheels + wheelhouse offline + network-tagged real Pydantic. **No silent failure; honest reporting.** Current counts in `../docs/handoff.md`.

---

## Package map (`backend.app`)

`api`, `graph`, `contracts`, `gates`, `retry`, `migration`, `verification`, `checks`, `analysis`, `research`, `apidiff`, `impact`, `uv`, `gitwork`, `evidence`, `artifacts_out`, `artifacts`, `db`, `llm`, `secrets`, `versions`, `config`, `main`, `routes`, `uv`… Locked contracts in `app.contracts` (not modified by later tasks). Small focused files. No `app.graphs`. `app.routes` legacy scaffold.

---

## Safety & secrets

**Worktree safety** (spec §9) + **no silent anything** + **originals byte-identical** + **no remote ops** + **no clone URLs** + **no auth v1** + **trust model** (checks execute repo + dependency code in worktree; no sandbox v1; no network restriction beyond package install; secrets scrubbed). `app.secrets.scrub` + `safe_subprocess_env`; LLM `scrub`/`scrub_identity`; header redaction; `RedactKeysMiddleware`; `run.error` scrubbed; **nothing secret written to disk artifacts; patch integrity preserved**; `*_KEY`/`*_TOKEN`/`*_SECRET`, `.env`, connection strings, provider tokens, JSON-aware fields scrubbed; pattern-based scrubbing can't guarantee removal of arbitrary unlabelled secrets. `app.llm` no global keys; `app.config` no secrets.
