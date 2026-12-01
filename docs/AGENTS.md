# Agent instructions — UpgradePilot

**`docs/` is the central board** for all meta-prompting, planning, context passing between agents, and progress tracking. Keep it simple. No extra meta folders.

## Layout (only these three tracked files)

- **`docs/spec.md`** — the **locked** specification. Binding authority. Do not change it without explicit user approval. Conflicts inside `plan.md` resolve against `spec.md`.
- **`docs/plan.md`** — the **execution plan**. Task-by-task checkboxes (`- [ ]`/`- [x]`). Record per-task `Ruling: <what> — <why> — <cost if wrong>`. **Update after every major task** (mark steps, add rulings/deferred minors).
- **`docs/handoff.md`** — **current progress + context for the next agent**, kept short. Repo/branch/HEAD, last completed task, exactly what was built, key interfaces, test/lint status, **next task**, deferred/minor items, rulings. **Rewrite/update after every major task/commit.** This is also the progress ledger; there is no separate `progress.md`.

## No junk / no extra folders

- Do **not** create `.superpowers/`, `.worktrees/`, `.ruff_cache`-style scratch in the repo root or anywhere. No per-task brief/report files, no review-package `.diff` dumps, no SDD workspaces.
- If a scratch folder is unavoidable, put it **inside `docs/`** (and remove it when done). Transient scratch goes to the OS temp dir, not the repo.
- Keep the repo root clean: only `AGENTS.md`, `LICENSE`, `.gitignore`, `.env`, `backend/`, `frontend/`, `docs/`.
- Context passing between agents goes through `docs/handoff.md` (+ `docs/plan.md` rulings), not ad-hoc files.

## Working method

- `docs/spec.md` + `docs/plan.md` are the requirements. Use `subagent-driven-development` / `executing-plans` for multi-step work **but** use `docs/handoff.md` as the ledger; do not create a `.superpowers` workspace.
- **TDD**; frequent local commits; **no silent anything**; verify before claiming done (`uv run pytest -q`, `uv run ruff check .`, `ruff format`, frontend build); report failures honestly.
- Run backend from `backend/`, frontend from `frontend/`. No remote ops, no push/merge/PR, no history rewrite. Local repo only.
- Append completion `Task <N>: complete (commits <base7>..<head7>, review clean)` in `docs/handoff.md`.
