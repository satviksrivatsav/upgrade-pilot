# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot`  
**Branch:** `dev`  
**HEAD:** Task 22 `ffd2642` plus this docs update  
**Status:** Tasks 1–22 complete; Task 23–24 not started. No contracts/spec changes; local commits only; no remote ops.

## Task 22 — Secrets scrubbing + safe env

- `backend/app/secrets/`: `scrub(text)`, `safe_subprocess_env(extra=None)`, known-env-secret handling, provider tokens, `.env`, `*_KEY`/`*_TOKEN`/`*_SECRET`, passwords, connection strings; JSON-aware scrubbing preserves valid JSON.
- Scrubbing applied to LLM prompts, `app.artifacts.Artifacts`, `app.artifacts_out`, logs/redaction, run events, and subprocess/artifact errors. `app.artifacts_out` preserves `.patch` integrity.
- `Artifacts.write_json` now scrubs rendered JSON before writing and reparses structurally through `app.secrets.scrub`; secret-named fields/nested values are redacted without invalidating JSON. Regression test proves the prior leak is blocked.
- Every subprocess site uses `safe_subprocess_env`: `app.gitwork`, `app.uv`, checks, verification, and evidence. Secret-named keys are removed; connection-string-valued env entries are removed; `extra` is re-sanitized and cannot re-add secrets. LLM middleware is wired; no secrets in artifacts.
- Existing Task 16 LLM scrubbing is reused, not forked. **Cost if wrong:** regex/known-name scrubbing cannot identify arbitrary unlabelled secrets; patch content is intentionally not rewritten.

## Verification

- Backend `uv run pytest -q`: **476 passed**, 59 pre-existing deprecation warnings.
- Backend `uv run ruff check .`: clean.
- Backend `uv run ruff format --check .`: **125 files already formatted**.
- Frontend `npm test`: **35 passed**; `npm run build` (`tsc -b`, ESLint, Vite): clean. Frontend itself unchanged.
- Baseline `.venv` warning about missing `backend/src` is environmental and tests pass.
- Scoped JSON-artifact review: **PASS/PASS**. Broader fresh-context review found no critical secret-leak in a required path; its range-scoped F1 finding is addressed by `ffd2642`.
- `docs/spec.md` untouched. No extra scratch folders; no remote operations.

## Deferred / minor items

- Task 19 retry re-drive uses in-memory checkpointing; durable cross-process resume remains outside Task 22.
- Existing 17 LangSmith deprecations + FastAPI `on_event` deprecation warnings remain; no filtering added.
- No silent truncation/failure policy changes; all existing documented deferred minors remain in `docs/plan.md`.
- Review minors deferred, not hidden: append-event currently uses `app.llm.scrub` rather than standalone JSON-structural scrub; `app.db` scrubs only `append_event`, not checkpoints/status/other records; `.patch` is not rewritten to preserve patch integrity; bare provider-specific token shapes outside listed key names (e.g. `ghp_`) are not all recognized; `safe_subprocess_env(extra=...)` filters secret names/connection strings but not token-shaped values under innocuous names; `*KEY` without a separator differs from `*_KEY`; known-secret pre-replacement can invalidate pathological JSON; scrubbing cannot guarantee arbitrary unlabelled secrets; username-only connection strings are not redacted. No Critical/Important finding remains; range-scoped F1 was fixed.

## Next task

**Task 23 — End-to-end on fixture uv repos**, then **Task 24 — Docs**. Follow locked `docs/spec.md`, TDD, verify full backend/frontend, update this ledger + `docs/plan.md`, and commit locally.

`Task 22: complete (commits 49bb2b8..ffd2642, review clean; broader-review minors parked above)`

`Task 22: fix round 1/5 (1 addressed, 0 open — unscrubbed `Artifacts.write_json`; commits 289ca93..ffd2642)`

`Task 22: minor (deferred): broader-review F2-F10 recorded above; no Critical/Important findings; no silent discards.`
