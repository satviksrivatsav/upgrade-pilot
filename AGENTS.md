# Agent instructions

**`docs/` is the central board** for meta-prompting, planning, context passing, and progress. Keep it simple.

Canonical instructions: **`docs/AGENTS.md`**. Read `docs/spec.md` (locked), `docs/plan.md`, `docs/handoff.md`.

Core rules:
- **`docs/spec.md`** locked spec; **`docs/plan.md`** execution plan; **`docs/handoff.md`** current progress + next-task context (kept short).
- **Update `docs/plan.md` and `docs/handoff.md` after every major task/commit.**
- **No unnecessary folders.** No `.superpowers`, no `.worktrees`, no scratch in root. Any scratch folder must live inside `docs/`; transient scratch goes to OS temp. Clear junk in root.
- TDD; frequent local commits; no silent anything; verify; honest reporting. No remote ops/push/merge/PR.
