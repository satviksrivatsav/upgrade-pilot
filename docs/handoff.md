# Handoff — UpgradePilot

**Repo:** `/home/satvik/Code/upgrade-pilot`
**Branch:** `dev`
**Code HEAD:** `8d73aa3` (this session made uncommitted docs-only changes; no commit created)
**Status:** planning-only; spec §1–13 unchanged + added §14; plan cleared + fresh observability plan; handoff cleared; no code; no commits; no remote.

## What changed this session

- `docs/spec.md`: appended **§14 Observability (Logfire)** to the locked spec. Sections 1–13 are unchanged.
- `docs/plan.md`: cleared and replaced with a fresh, observability-only plan (Tasks 1–11; checkboxes `- [ ]`; TDD; per-task `Ruling`/`Files`/`Interfaces`; baseline = Tasks 1–24 already implemented).
- `docs/handoff.md`: cleared and rewritten as this short handoff.

## Next task

- **Task 1** — `logfire` dependency + `app.observability` skeleton (see `docs/plan.md`).

## Guardrails

- Do not modify locked spec §1–§13; do not change API contracts, pipeline order, statuses/gates, or `app.llm` outputs.
- Observability is additive/optional: no-op when disabled or tokenless; instrumentation failure is logged, never breaks a request/run.
- No secrets in logs/spans/metrics/artifacts/errors; `send_to_logfire=False` in tests via `logfire.testing.capfire`.
- Local commits only; no push/merge/PR. Keep `docs/` to `{AGENTS,spec,plan,handoff}.md`; no `.superpowers`/junk.

## Notes

- `.env.example` is created in Task 11 (root; allowed by `.gitignore`). `.gitignore` gains `.logfire/`.
- Verify exact `logfire` instrumentation/metric/`ScrubbingOptions` names against the pinned version at implementation time.
