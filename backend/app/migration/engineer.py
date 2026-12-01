"""Mechanical migration application with per-attempt commits (Task 12).

Responsibilities, per the locked spec:

- apply each planned exact-substring ``before`` -> ``after`` edit once;
- protect original tests: snapshot bytes+hash, never target them, verify they
  are byte-identical and still present after the attempt;
- add only brand-new test files, only when add-tests is on, always flagged;
- snapshot the worktree before the attempt and roll back on *any* failure;
- commit every attempt locally (never push) and report the commit sha;
- keep the original repository checkout untouched.

No LLM is involved in this slice; ``retry_feedback`` is recorded, not acted on.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from app.contracts import AppliedChange, MigrationEngineerOutput, WarningLabel
from app.gitwork import (
    RestoreResult,
    Worktree,
    commit_attempt,
    gitcmd,
    original_tree_untouched,
    restore,
    snapshot,
)
from app.migration.errors import PlanError
from app.migration.models import MigrationPlan, NewTestFile, PlannedChange

COMMIT_PREFIX = "migration attempt"

_TEST_PATTERNS = ("test_*.py", "*_test.py")


@dataclass(frozen=True)
class _OriginalTest:
    """Base-commit blob sha plus the attempt-start bytes and digest of a test."""

    data: bytes
    sha256: str
    blob_sha: str


@dataclass(frozen=True)
class _ValidatedChange:
    """A planned change whose path and edit payload are legal."""

    change: PlannedChange
    target: Path
    rel: str


@dataclass(frozen=True)
class _ValidatedNewTest:
    """A planned new test file whose path is legal."""

    new_test: NewTestFile
    target: Path
    rel: str


def _is_test_name(name: str) -> bool:
    return any(fnmatch(name, pattern) for pattern in _TEST_PATTERNS)


def _inside_worktree(root: Path, raw: str, *, kind: str) -> tuple[Path, str]:
    """Resolve ``raw`` under ``root``, refusing escapes, ``.git`` and NUL bytes."""
    if not isinstance(raw, str) or not raw.strip():
        raise PlanError(f"{kind} path is empty")
    if "\0" in raw:
        raise PlanError(f"{kind} path contains a NUL byte: {raw!r}")
    candidate = Path(raw)
    if candidate.is_absolute():
        raise PlanError(f"{kind} path is outside the worktree: {raw}")
    target = (root / candidate).resolve()
    if target == root or not target.is_relative_to(root):
        raise PlanError(f"{kind} path escapes the worktree root: {raw}")
    rel = target.relative_to(root)
    if ".git" in rel.parts:
        raise PlanError(f"{kind} path targets .git, not the worktree: {raw}")
    return target, rel.as_posix()


def _blob_sha(root: Path, rel: str) -> str:
    """Git blob sha of a working-tree file's raw bytes (no filters)."""
    return gitcmd.git_output(root, "hash-object", "--no-filters", "--", rel)


def _original_tests(worktree: Worktree, root: Path) -> dict[str, _OriginalTest]:
    """Test files present in the base commit, referenced by blob sha.

    The reference is the base-commit blob, never HEAD and never the mutable
    working tree: a test file changed between attempts is detected instead of
    being adopted as the new baseline. Using the base tree also keeps the
    definition stable across retries (tests added by an earlier attempt are not
    original repository tests).
    """
    commit = worktree.commit or "HEAD"
    raw = gitcmd.git_output(worktree.path, "ls-tree", "-r", "-z", "--full-tree", commit)
    originals: dict[str, _OriginalTest] = {}
    for entry in raw.split("\0"):
        if not entry:
            continue
        meta, _, rel = entry.partition("\t")
        if not rel:
            continue
        fields = meta.split()
        if len(fields) < 3 or fields[1] != "blob":
            continue
        if not _is_test_name(Path(rel).name):
            continue
        blob_sha = fields[2]
        path = root / rel
        if not path.is_file():
            raise PlanError(f"original test is missing before the attempt: {rel}")
        data = path.read_bytes()
        current_blob = _blob_sha(worktree.path, rel)
        if current_blob != blob_sha:
            raise PlanError(
                "original test differs from the base commit before the attempt: "
                f"{rel} (base {blob_sha}, working tree {current_blob})"
            )
        originals[rel] = _OriginalTest(
            data=data,
            sha256=hashlib.sha256(data).hexdigest(),
            blob_sha=blob_sha,
        )
    return originals


def _validate_change(
    root: Path, change: PlannedChange, originals: dict[str, _OriginalTest]
) -> _ValidatedChange:
    if not change.before:
        raise PlanError(f"change for {change.file!r} has an empty `before`")
    if not change.after:
        raise PlanError(f"change for {change.file!r} has an empty `after`")
    if change.before == change.after:
        raise PlanError(
            f"change for {change.file!r} must differ: `before` and `after` are equal"
        )

    target, rel = _inside_worktree(root, change.file, kind="change")
    # No test file is ever an edit target: originals are protected by ruling,
    # and tests added by an earlier attempt stay untouched as well.
    if rel in originals:
        raise PlanError(f"refusing to edit an original test: {rel}")
    if _is_test_name(target.name):
        raise PlanError(
            f"refusing to edit a test file: {rel}; add a new test file instead"
        )
    if not target.is_file():
        raise PlanError(f"change target does not exist or is not a file: {rel}")
    return _ValidatedChange(change=change, target=target, rel=rel)


def _validate_new_test(
    root: Path,
    new_test: NewTestFile,
    originals: dict[str, _OriginalTest],
) -> _ValidatedNewTest:
    """Validate a test file that will actually be added (add-tests is on)."""
    target, rel = _inside_worktree(root, new_test.path, kind="test")
    if not _is_test_name(target.name):
        raise PlanError(
            f"new test path is not a test file (test_*.py or *_test.py): {rel}"
        )
    if rel in originals:
        raise PlanError(f"refusing to overwrite an original test: {rel}")
    if target.exists() or target.is_symlink():
        raise PlanError(f"new test path already exists; refusing to overwrite: {rel}")
    return _ValidatedNewTest(new_test=new_test, target=target, rel=rel)


def _apply_changes(
    validated: list[_ValidatedChange], warnings: list[WarningLabel]
) -> list[AppliedChange]:
    applied: list[AppliedChange] = []
    for item in validated:
        change = item.change
        try:
            content = item.target.read_text(encoding="utf-8", newline="")
        except UnicodeDecodeError as exc:
            raise PlanError(f"change target is not UTF-8 text: {item.rel}") from exc
        occurrences = content.count(change.before)
        if occurrences == 0:
            raise PlanError(f"`before` not found in {item.rel}: {change.before!r}")
        if occurrences > 1:
            warnings.append(
                WarningLabel(
                    kind="multiple-matches",
                    message=(
                        f"`before` occurs {occurrences} times in {item.rel}; "
                        "applied the first occurrence only"
                    ),
                    details={"file": item.rel, "occurrences": occurrences},
                )
            )
        item.target.write_text(
            content.replace(change.before, change.after, 1),
            encoding="utf-8",
            newline="",
        )
        applied.append(
            AppliedChange(
                file=item.rel,
                before=change.before,
                after=change.after,
                why=change.why,
                breaking_change_id=change.breaking_change_id,
                citation=change.citation,
            )
        )
    return applied


def _add_tests(validated: list[_ValidatedNewTest]) -> list[str]:
    added: list[str] = []
    for item in validated:
        item.target.parent.mkdir(parents=True, exist_ok=True)
        item.target.write_text(item.new_test.content, encoding="utf-8", newline="")
        added.append(item.rel)
    return added


def _verify_original_tests(
    worktree: Worktree, root: Path, originals: dict[str, _OriginalTest]
) -> None:
    """Fail if an original test vanished or stopped matching its base blob."""
    for rel, original in originals.items():
        path = root / rel
        if not path.is_file():
            raise PlanError(f"original test was deleted during the attempt: {rel}")
        actual = path.read_bytes()
        digest = hashlib.sha256(actual).hexdigest()
        current_blob = _blob_sha(worktree.path, rel)
        if (
            current_blob != original.blob_sha
            or actual != original.data
            or digest != original.sha256
        ):
            raise PlanError(
                "original test was modified during the attempt: "
                f"{rel} (base {original.blob_sha} -> working tree {current_blob})"
            )


def _rollback_summary(result: RestoreResult) -> str:
    parts = [
        f"changed={result.changed}",
        f"HEAD {result.before} -> {result.after}",
    ]
    if result.discarded_commits:
        parts.append(f"discarded commits: {', '.join(result.discarded_commits)}")
    if result.dirty_paths:
        parts.append(f"discarded paths: {', '.join(result.dirty_paths)}")
    return "; ".join(parts)


def _attach_rollback(exc: BaseException, result: RestoreResult) -> None:
    """Attach the explicit rollback report to the failure that caused it."""
    try:
        exc.restore = result
    except AttributeError, TypeError:
        pass
    try:
        exc.add_note(f"rollback: {_rollback_summary(result)}")
    except AttributeError, TypeError:
        pass


def _commit_message(
    applied: list[AppliedChange],
    added: list[str],
    retry_feedback: str | None,
) -> str:
    message = (
        f"{COMMIT_PREFIX}: apply {len(applied)} change(s), "
        f"add {len(added)} test file(s)"
    )
    feedback = retry_feedback.strip() if retry_feedback else ""
    if feedback:
        message = f"{message}\n\nretry-feedback: {feedback}"
    return message


def apply(
    plan: MigrationPlan,
    worktree: Worktree,
    retry_feedback: str | None = None,
) -> MigrationEngineerOutput:
    """Apply ``plan`` in ``worktree`` as one committed attempt.

    A snapshot is taken first; on any failure the worktree is restored to it
    and the failure is re-raised. Original tests are never edit targets and are
    verified byte-identical after the attempt. New test files are added only
    when ``plan.add_tests`` is true, and are always flagged.
    """
    if not isinstance(plan, MigrationPlan):
        raise PlanError("plan must be a MigrationPlan")
    if not isinstance(worktree, Worktree):
        raise PlanError("worktree must be an app.gitwork.Worktree")
    if retry_feedback is not None and not isinstance(retry_feedback, str):
        raise PlanError("retry_feedback must be a string or None")

    root = worktree.path.resolve()
    snap = snapshot(worktree)
    if snap.dirty:
        raise PlanError(
            "worktree has uncommitted or untracked changes at attempt start; "
            f"refusing to apply: {snap.dirty[0]}"
        )
    repo_untouched_before = original_tree_untouched(worktree.repo)
    warnings: list[WarningLabel] = []

    try:
        originals = _original_tests(worktree, root)
        changes = [_validate_change(root, change, originals) for change in plan.changes]
        new_tests: list[_ValidatedNewTest] = []
        if plan.add_tests:
            new_tests = [
                _validate_new_test(root, new_test, originals)
                for new_test in plan.tests_to_add
            ]
            rels = [item.rel for item in new_tests]
            if len(rels) != len(set(rels)):
                raise PlanError(f"duplicate new test paths in plan: {sorted(rels)}")

        applied = _apply_changes(changes, warnings)
        added = _add_tests(new_tests) if plan.add_tests else []
        _verify_original_tests(worktree, root, originals)
        commit = commit_attempt(
            worktree, _commit_message(applied, added, retry_feedback)
        )
    except BaseException as exc:
        result = restore(worktree, snap, force=True)
        _attach_rollback(exc, result)
        raise

    repo_untouched_after = original_tree_untouched(worktree.repo)
    if not repo_untouched_after:
        warnings.append(
            WarningLabel(
                kind="original-tree-modified",
                message=(
                    "the original repository checkout is not untouched after the "
                    f"attempt (before={repo_untouched_before}, "
                    f"after={repo_untouched_after})"
                ),
                details={
                    "repo": str(worktree.repo.path),
                    "untouched_before": repo_untouched_before,
                    "untouched_after": repo_untouched_after,
                },
            )
        )

    skipped = (
        []
        if plan.add_tests
        else [Path(new_test.path).as_posix() for new_test in plan.tests_to_add]
    )
    if skipped:
        warnings.append(
            WarningLabel(
                kind="add-tests-skipped",
                message=(
                    "add_tests is disabled; planned test file(s) were not added: "
                    + ", ".join(skipped)
                ),
                details={"skipped": skipped, "add_tests": False},
            )
        )
    if added:
        warnings.append(
            WarningLabel(
                kind="tests-added",
                message=(
                    "added new migration-caused test file(s): " + ", ".join(added)
                ),
                details={"tests_added": list(added)},
            )
        )
    if not applied and not added and not skipped:
        warnings.append(
            WarningLabel(
                kind="empty-plan",
                message="the plan contained no changes and no test files to add",
                details={},
            )
        )

    feedback = retry_feedback.strip() if retry_feedback else ""
    applied_note = (
        f"Applied {len(applied)} change(s) and added {len(added)} test file(s) "
        f"from {len(plan.changes)} planned change(s) and "
        f"{len(plan.tests_to_add)} planned test file(s)."
    )
    verified_note = (
        f"Verified {len(originals)} original test file(s) byte-identical and "
        "still present; original tests are never edit targets."
    )
    snapshot_note = (
        f"Snapshot {snap.commit} taken before the attempt; no rollback was triggered."
    )
    notes = [
        applied_note,
        f"add_tests is {'enabled' if plan.add_tests else 'disabled'}.",
        f"retry_feedback: {feedback or 'none'}.",
        verified_note,
        f"Original repository tree untouched: {repo_untouched_after}.",
        snapshot_note,
        f"Committed attempt {commit}.",
    ]
    if added:
        notes.insert(3, f"Added new test file(s): {', '.join(added)}.")
    if skipped:
        notes.insert(
            3,
            f"Skipped {len(skipped)} planned test file(s) because add_tests is "
            f"disabled; nothing was added: {', '.join(skipped)}.",
        )

    return MigrationEngineerOutput(
        applied_changes=applied,
        commits=[commit],
        tests_added=added,
        notes=" ".join(notes),
        warnings=warnings,
    )
