# UpgradePilot — Frontend

React 19 + TypeScript + Vite (stock scaffold, React Compiler off). Vitest + Testing Library (jsdom). Calls the UpgradePilot FastAPI backend (Task 19 API). **No remote ops. Local only.**

Root project README: [`../README.md`](../README.md). Backend: [`../backend/README.md`](../backend/README.md).

---

## Run

```bash
cd frontend
npm install
VITE_API_BASE=http://127.0.0.1:8000 npm run dev   # http://localhost:5173
npm run build                                     # tsc -b && npm run lint && vite build
npm run preview
```

Backend: `cd ../backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000`.

### API base

`VITE_API_BASE` — backend origin; trailing `/` trimmed; **default `''` = same origin**. Backend has permissive CORS middleware (any origin, no credentials), so cross-origin `VITE_API_BASE` works; same-origin / reverse proxy also still works. `src/lib/api.ts` `API_BASE`.

---

## Commands

| Command | Description |
|---|---|
| `npm run dev` | Vite dev server |
| `npm run build` | `tsc -b && npm run lint && vite build` |
| `npm run lint` | ESLint |
| `npm test` | `vitest run` |
| `npm run test:watch` | `vitest` |
| `npm run preview` | preview production build |

Config `vite.config.ts`, `vitest.config.ts` (jsdom), `tsconfig*.json`, `eslint.config.js`. `src/main.tsx` → `App`. `App.css`,`index.css`.

Source layout: `src/components/` (feature views), `src/modals/` (dialogs), `src/lib/` (API client + pure helpers), `src/tests/` (all `*.test.*`).

---

## Features (Tasks 20/21)

- **Repo picker**: repo path input → `POST /repos/inspect`; clear errors. **Mono repo toggle** (off by default): when enabled, sends `{path, mono_repo: true}` and the backend discovers/validates a uv-managed sub-repo under the git root (spec §15); discovered `sub_repo_path` shown; `repo_id` binds the run to the sub-repo.
- **Library dropdown** `GET /repos/{id}/libraries` (fallback inspect list; non-silent); **current auto-shown** `GET /libraries/{dep}/current?repo_id=`; **no manual current input**.
- **Target**: `GET /libraries/{dep}/versions` **+ manual option**; manual validated locally (non-empty, no whitespace, ≠current) **and** backend re-validates at `POST /runs`; local version mirror of backend `app.uv.versions._compare`; already-at-target marked; **no clone URLs**.
- **Confirmation modal labels upgrade vs downgrade** (`Confirm upgrade`/`Confirm downgrade`, dep + from→to; `direction=same` blocked); confirm → `POST /runs` `{confirm_direction:true,direction,from_version,to_version,confirmation{dep,from_version,to_version,direction},toggles,add_tests}` matching `app.api.schemas.RunCreateRequest` (extra=forbid).
- **Toggles**: `add_tests` + **conditional check toggles shown only for detected tools** (`GET /repos/{id}/checks`; `conditionalChecks(null/[])→[]`; pytest/typecheck/static/lint/format; no silent `null→ALL`; `c_strict`; `retry_budget`/`evidence_loop_budget` at API level).
- **Run view**: live progress **SSE** `GET /runs/{id}/events?follow=true` (`EventSource`); status; **warning label always**; per-change **evidence** (`GET /runs/{id}/evidence`); **patch download** `GET /runs/{id}/patch` (`migration.patch`); `needs-manual-review` surfaced; cancel `POST /runs/{id}/cancel`; retry `POST /runs/{id}/retry`.
- **Gate modals**: pre-migration (Gate 1) + post-patch (Gate 2); approve/reject → `POST /runs/{id}/approvals`; reject→`cancelled`; **no per-retry gate**.
- **Pre-existing-failures modal**: warn list; **abort→cancelled** / **proceed→continue** → `POST /runs/{id}/pre-existing`; `success-with-warnings` on proceed; persistent warning; pre-existing not counted as regression.
- **Statuses**: `success`,`success-with-warnings`,`needs-manual-review`,`cancelled`,`error`.
- **No silent anything**: discovery/listing failures surfaced; unresolved/dynamic + gaps + conflicts + pre-existing shown.

### Source layout (`frontend/src`)

- `App.tsx`,`App.css`,`index.css`,`main.tsx`
- `ConfirmationModal.tsx` — upgrade/downgrade confirmation
- `RunView.tsx` — run + SSE + gates + pre-existing + warning + evidence + patch
- `api.ts` — Task 19 client (`API_BASE` `VITE_API_BASE`; `EventSource` SSE; patch fetch)
- `checks.ts` — `conditionalChecks`; `version.ts` — local `_compare` mirror; `direction`
- tests `*.test.tsx` / `*.test.ts` (Vitest + Testing Library)

---

## Verify (TDD; verify before claiming done)

```bash
npm test          # vitest run
npm run build     # tsc -b && eslint && vite build
npm run lint
```

**No silent anything; honest reporting; no remote ops.** `dist/`,`node_modules/` not committed. Lint stock; see `eslint.config.js`. (React Compiler / type-aware lint not enabled; see prior template notes in git history.)
