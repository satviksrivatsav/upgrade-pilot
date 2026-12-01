"""TDD tests for Task 12: Migration Engineer (apply + commits + add-tests)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.contracts import AppliedChange, Citation
from app.gitwork import (
    commit_attempt,
    create_worktree,
    original_tree_untouched,
    validate_repo,
)
from app.migration import (
    MigrationPlan,
    NewTestFile,
    PlanError,
    PlannedChange,
    apply,
)

SOURCE = """\
from pkg import old_name


def call():
    return old_name()
"""

ORIGINAL_TEST = """\
from app.demo import call


def test_call():
    return_value = call()
    assert return_value is not None
"""

NEW_TEST = """\
def test_migration_added():
    assert True
"""

ACCESSED_AT = "2026-12-01T00:00:00Z"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main", str(repo)], check=True, capture_output=True
    )
    _git(repo, "config", "user.name", "UpgradePilot Tests")
    _git(repo, "config", "user.email", "tests@example.invalid")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\n'
        'requires-python = ">=3.11"\ndependencies = ["pkg>=1.0"]\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("# demo lock\n", encoding="utf-8")
    (repo / "app").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "app" / "demo.py").write_text(SOURCE, encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_demo.py").write_text(ORIGINAL_TEST, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(tmp_root=tmp_path / "tmp")


@pytest.fixture
def worktree(repo: Path, settings: Settings):
    info = validate_repo(repo)
    return create_worktree(info, "run-12", "pkg", "1.0.0", "2.0.0", settings=settings)


def _citation() -> Citation:
    return Citation(
        url_or_path="https://example.org/pkg/migration",
        kind="migration-guide",
        version="2.0.0",
        snippet="`old_name` was renamed to `new_name`",
        accessed_at=ACCESSED_AT,
    )


def _change(
    *,
    file: str = "app/demo.py",
    before: str = "return old_name()",
    after: str = "return new_name()",
    why: str = "`old_name` was renamed to `new_name`",
    breaking_change_id: str = "pkg-renamed-old_name",
) -> PlannedChange:
    return PlannedChange(
        file=file,
        before=before,
        after=after,
        why=why,
        breaking_change_id=breaking_change_id,
        citation=_citation(),
    )


def _plan(
    *,
    changes: list[PlannedChange] | None = None,
    tests_to_add: list[NewTestFile] | None = None,
    add_tests: bool = False,
) -> MigrationPlan:
    return MigrationPlan(
        changes=[] if changes is None else changes,
        tests_to_add=[] if tests_to_add is None else tests_to_add,
        add_tests=add_tests,
    )


def _new_test(path: str = "tests/test_migration_added.py") -> NewTestFile:
    return NewTestFile(path=path, content=NEW_TEST)


def _test_files(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for pattern in ("test_*.py", "*_test.py")
        for path in root.rglob(pattern)
    )


# --- apply a mechanical change --------------------------------------------------------


def test_apply_applies_mechanical_change_and_reports_it(repo: Path, worktree) -> None:
    out = apply(_plan(changes=[_change(file="./app/demo.py")]), worktree)

    edited = worktree.path / "app" / "demo.py"
    assert edited.read_text(encoding="utf-8") == SOURCE.replace(
        "return old_name()", "return new_name()"
    )
    assert out.applied_changes == [
        AppliedChange(
            file="app/demo.py",
            before="return old_name()",
            after="return new_name()",
            why="`old_name` was renamed to `new_name`",
            breaking_change_id="pkg-renamed-old_name",
            citation=_citation(),
        )
    ]
    assert out.tests_added == []
    assert out.warnings == []
    assert "Applied 1 change(s)" in out.notes
    assert original_tree_untouched(repo) is True


def test_apply_rejects_missing_before_without_changing_anything(
    worktree,
) -> None:
    with pytest.raises(PlanError, match="not found"):
        apply(_plan(changes=[_change(before="does_not_exist()")]), worktree)

    assert (worktree.path / "app" / "demo.py").read_text(encoding="utf-8") == SOURCE
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit


@pytest.mark.parametrize(
    ("before", "after"),
    [("", "new"), ("old", ""), ("same", "same")],
)
def test_apply_rejects_empty_or_noop_edits(worktree, before: str, after: str) -> None:
    with pytest.raises(PlanError, match="empty|differ"):
        apply(_plan(changes=[_change(before=before, after=after)]), worktree)

    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit


def test_apply_rejects_change_to_missing_file(worktree) -> None:
    with pytest.raises(PlanError, match="does not exist"):
        apply(_plan(changes=[_change(file="app/missing.py")]), worktree)


def test_apply_applies_before_at_one_occurrence_and_flags_the_rest(
    worktree,
) -> None:
    # "old_name" occurs twice in SOURCE (import + call); one replacement only.
    out = apply(_plan(changes=[_change(before="old_name", after="new_name")]), worktree)

    content = (worktree.path / "app" / "demo.py").read_text(encoding="utf-8")
    assert content.count("new_name") == 1
    assert content.count("old_name") == 1
    assert any(w.kind == "multiple-matches" for w in out.warnings)


# --- per-attempt commits --------------------------------------------------------------


def test_apply_commits_each_attempt_and_returns_its_sha(worktree) -> None:
    first = apply(_plan(changes=[_change()]), worktree)
    first_head = _git(worktree.path, "rev-parse", "HEAD")
    assert first.commits == [first_head]
    assert first_head != worktree.commit
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert _git(worktree.path, "log", "-1", "--format=%s").startswith(
        "migration attempt:"
    )

    second = apply(
        _plan(
            changes=[
                _change(
                    before="return new_name()",
                    after="return newer_name()",
                )
            ]
        ),
        worktree,
        retry_feedback="verification failed: test_call",
    )
    second_head = _git(worktree.path, "rev-parse", "HEAD")

    assert second_head != first_head
    assert second.commits == [second_head]
    assert _git(worktree.path, "rev-parse", "HEAD~1") == first_head
    assert "verification failed: test_call" in second.notes
    assert "retry-feedback: verification failed: test_call" in _git(
        worktree.path, "log", "-1", "--format=%B"
    )


# --- snapshot + rollback --------------------------------------------------------------


def test_failed_attempt_rolls_back_worktree_and_keeps_originals_intact(
    repo: Path, worktree
) -> None:
    original_test_bytes = (worktree.path / "tests" / "test_demo.py").read_bytes()
    with pytest.raises(PlanError, match="not found"):
        apply(
            _plan(
                changes=[
                    _change(),
                    _change(before="absent_symbol", after="replacement"),
                ]
            ),
            worktree,
        )

    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert (worktree.path / "app" / "demo.py").read_text(encoding="utf-8") == SOURCE
    assert (worktree.path / "tests" / "test_demo.py").read_bytes() == (
        original_test_bytes
    )
    assert original_tree_untouched(repo) is True


def test_failed_attempt_reports_its_rollback(worktree) -> None:
    with pytest.raises(PlanError, match="not found") as caught:
        apply(
            _plan(
                changes=[
                    _change(),
                    _change(before="absent_symbol", after="replacement"),
                ]
            ),
            worktree,
        )

    report = caught.value.restore
    assert report.after == worktree.commit
    assert report.changed is True
    assert report.discarded_commits == ()
    assert report.dirty_paths
    assert any("rollback" in note for note in caught.value.__notes__)


# --- add-tests ------------------------------------------------------------------------


def test_add_tests_adds_only_new_test_file_and_flags_it(worktree) -> None:
    before = _test_files(worktree.path)
    out = apply(
        _plan(
            changes=[_change()],
            tests_to_add=[_new_test()],
            add_tests=True,
        ),
        worktree,
    )

    added = worktree.path / "tests" / "test_migration_added.py"
    assert added.read_text(encoding="utf-8") == NEW_TEST
    assert out.tests_added == ["tests/test_migration_added.py"]
    assert "tests/test_migration_added.py" in out.notes
    flagged = [w for w in out.warnings if w.kind == "tests-added"]
    assert len(flagged) == 1
    assert flagged[0].details["tests_added"] == ["tests/test_migration_added.py"]

    after = _test_files(worktree.path)
    assert set(after) - set(before) == {"tests/test_migration_added.py"}
    assert (worktree.path / "tests" / "test_demo.py").read_text(
        encoding="utf-8"
    ) == ORIGINAL_TEST
    assert (
        "tests/test_migration_added.py" in _git(worktree.path, "ls-files").splitlines()
    )


def test_add_tests_never_overwrites_an_existing_test(worktree) -> None:
    original_bytes = (worktree.path / "tests" / "test_demo.py").read_bytes()
    with pytest.raises(PlanError, match="already exists|overwrite"):
        apply(
            _plan(
                changes=[_change()],
                tests_to_add=[
                    NewTestFile(path="tests/test_demo.py", content="overwritten\n")
                ],
                add_tests=True,
            ),
            worktree,
        )

    assert (worktree.path / "tests" / "test_demo.py").read_bytes() == original_bytes
    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit


def test_original_test_bytes_are_byte_identical_after_apply(worktree) -> None:
    original_path = worktree.path / "tests" / "test_demo.py"
    before_bytes = original_path.read_bytes()
    before_hash = hashlib.sha256(before_bytes).hexdigest()

    apply(
        _plan(
            changes=[_change()],
            tests_to_add=[_new_test()],
            add_tests=True,
        ),
        worktree,
    )

    assert original_path.is_file()
    assert original_path.read_bytes() == before_bytes
    assert hashlib.sha256(original_path.read_bytes()).hexdigest() == before_hash


def test_add_tests_off_skips_loudly_and_adds_nothing(worktree) -> None:
    out = apply(
        _plan(
            changes=[_change()],
            tests_to_add=[_new_test()],
            add_tests=False,
        ),
        worktree,
    )

    assert not (worktree.path / "tests" / "test_migration_added.py").exists()
    assert out.tests_added == []
    skipped = [w for w in out.warnings if w.kind == "add-tests-skipped"]
    assert len(skipped) == 1
    assert skipped[0].details["skipped"] == ["tests/test_migration_added.py"]
    assert "add_tests is disabled" in out.notes
    assert "tests/test_migration_added.py" in out.notes
    # The attempt is still committed, per-attempt commits are unconditional.
    assert len(out.commits) == 1


def test_add_tests_off_skips_invalid_payload_without_aborting(worktree) -> None:
    out = apply(
        _plan(
            changes=[_change()],
            tests_to_add=[
                NewTestFile(path="app/helper.py", content="not a test\n"),
                NewTestFile(path="../escape_test.py", content="x\n"),
            ],
            add_tests=False,
        ),
        worktree,
    )

    assert not (worktree.path / "app" / "helper.py").exists()
    assert out.tests_added == []
    skipped = [w for w in out.warnings if w.kind == "add-tests-skipped"]
    assert len(skipped) == 1
    assert skipped[0].details["skipped"] == ["app/helper.py", "../escape_test.py"]
    assert "app/helper.py" in out.notes
    assert "add_tests is disabled" in out.notes
    assert (
        (worktree.path / "app" / "demo.py")
        .read_text(encoding="utf-8")
        .endswith("return new_name()\n")
    )
    assert len(out.commits) == 1


def test_add_tests_rejects_non_test_path(worktree) -> None:
    with pytest.raises(PlanError, match="test file"):
        apply(
            _plan(
                tests_to_add=[NewTestFile(path="app/helper.py", content="x\n")],
                add_tests=True,
            ),
            worktree,
        )
    assert not (worktree.path / "app" / "helper.py").exists()


# --- original tests are protected -----------------------------------------------------


def test_rejects_editing_an_original_test(worktree) -> None:
    original_path = worktree.path / "tests" / "test_demo.py"
    original_bytes = original_path.read_bytes()
    with pytest.raises(PlanError, match="original test"):
        apply(
            _plan(
                changes=[
                    _change(
                        file="tests/test_demo.py",
                        before="assert return_value is not None",
                        after="assert True",
                    )
                ]
            ),
            worktree,
        )

    assert original_path.read_bytes() == original_bytes
    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit
    assert _git(worktree.path, "status", "--porcelain") == ""


def test_apply_refuses_when_original_test_differs_from_base_commit(worktree) -> None:
    test_path = worktree.path / "tests" / "test_demo.py"
    tampered = ORIGINAL_TEST + "# out-of-band formatter change\n"
    test_path.write_text(tampered, encoding="utf-8")
    tampered_head = commit_attempt(worktree, "out-of-band test change")

    with pytest.raises(PlanError, match="differs from the base commit"):
        apply(_plan(changes=[_change()]), worktree)

    # Refusing leaves the out-of-band state alone: apply never rewrites originals.
    assert _git(worktree.path, "rev-parse", "HEAD") == tampered_head
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert test_path.read_text(encoding="utf-8") == tampered
    assert (worktree.path / "app" / "demo.py").read_text(encoding="utf-8") == SOURCE


def test_refuses_editing_a_test_file_added_after_base(worktree) -> None:
    generated = worktree.path / "tests" / "test_generated.py"
    generated_text = "def test_generated():\n    assert True\n"
    generated.write_text(generated_text, encoding="utf-8")
    generated_head = commit_attempt(worktree, "add generated test")

    with pytest.raises(PlanError, match="refusing to edit a test file"):
        apply(
            _plan(
                changes=[
                    _change(
                        file="tests/test_generated.py",
                        before="assert True",
                        after="assert 1 == 1",
                    )
                ]
            ),
            worktree,
        )

    assert generated.read_text(encoding="utf-8") == generated_text
    assert _git(worktree.path, "rev-parse", "HEAD") == generated_head
    assert _git(worktree.path, "status", "--porcelain") == ""


def test_attempt_that_deletes_an_original_test_is_rejected(
    worktree, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.migration import engineer

    original_path = worktree.path / "tests" / "test_demo.py"
    original_bytes = original_path.read_bytes()
    real_apply_changes = engineer._apply_changes

    def deleting_apply_changes(validated, warnings):
        applied = real_apply_changes(validated, warnings)
        original_path.unlink()
        return applied

    monkeypatch.setattr(engineer, "_apply_changes", deleting_apply_changes)
    with pytest.raises(PlanError, match="deleted during the attempt"):
        apply(_plan(changes=[_change()]), worktree)

    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert original_path.read_bytes() == original_bytes
    assert (worktree.path / "app" / "demo.py").read_text(encoding="utf-8") == SOURCE


def test_reject_attempt_that_modifies_original_test_through_alias(
    worktree,
) -> None:
    # A hardlink bypasses the edit-target name check; the post-write byte check
    # must still catch the original test change and roll the attempt back.
    alias = worktree.path / "alias.py"
    alias.hardlink_to(worktree.path / "tests" / "test_demo.py")
    alias_head = commit_attempt(worktree, "add alias")
    original_bytes = (worktree.path / "tests" / "test_demo.py").read_bytes()

    with pytest.raises(PlanError, match="original test was modified"):
        apply(
            _plan(
                changes=[
                    _change(
                        file="alias.py",
                        before="assert return_value is not None",
                        after="assert True",
                    )
                ]
            ),
            worktree,
        )

    assert _git(worktree.path, "rev-parse", "HEAD") == alias_head
    assert _git(worktree.path, "status", "--porcelain") == ""
    assert (worktree.path / "tests" / "test_demo.py").read_bytes() == original_bytes


# --- path safety ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "../escape.py",
        "app/../../escape.py",
        "/tmp/upgrade-pilot-task12-escape.py",
        ".git/config",
        "vendor/.git/config",
    ],
)
def test_rejects_change_paths_outside_the_worktree(worktree, path: str) -> None:
    with pytest.raises(PlanError, match="worktree|escape|inside"):
        apply(_plan(changes=[_change(file=path)]), worktree)

    assert _git(worktree.path, "rev-parse", "HEAD") == worktree.commit
    assert _git(worktree.path, "status", "--porcelain") == ""


def test_rejects_new_test_path_outside_the_worktree(worktree) -> None:
    with pytest.raises(PlanError, match="worktree|escape|inside"):
        apply(
            _plan(
                tests_to_add=[_new_test("../escape_test.py")],
                add_tests=True,
            ),
            worktree,
        )


# --- the original repository is never touched -----------------------------------------


def test_original_repo_tree_is_untouched(repo: Path, worktree) -> None:
    original_head = _git(repo, "rev-parse", "HEAD")
    original_source = (repo / "app" / "demo.py").read_text(encoding="utf-8")
    original_test = (repo / "tests" / "test_demo.py").read_bytes()

    out = apply(
        _plan(
            changes=[_change()],
            tests_to_add=[_new_test()],
            add_tests=True,
        ),
        worktree,
    )

    assert original_tree_untouched(worktree.repo) is True
    assert _git(repo, "rev-parse", "HEAD") == original_head
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "app" / "demo.py").read_text(encoding="utf-8") == original_source
    assert (repo / "tests" / "test_demo.py").read_bytes() == original_test
    assert _git(worktree.path, "rev-parse", "HEAD") == out.commits[0]


@pytest.mark.parametrize(
    ("untouched_before", "untouched_after", "expect_warning"),
    [(True, False, True), (False, False, True), (False, True, False)],
)
def test_original_tree_warning_reflects_after_state(
    worktree,
    monkeypatch: pytest.MonkeyPatch,
    untouched_before: bool,
    untouched_after: bool,
    expect_warning: bool,
) -> None:
    states = iter([untouched_before, untouched_after])
    monkeypatch.setattr(
        "app.migration.engineer.original_tree_untouched",
        lambda repo: next(states),
    )

    out = apply(_plan(changes=[_change()]), worktree)

    flagged = [w for w in out.warnings if w.kind == "original-tree-modified"]
    assert bool(flagged) is expect_warning
    if flagged:
        assert flagged[0].details["untouched_before"] is untouched_before
        assert flagged[0].details["untouched_after"] is untouched_after


# --- gitwork primitive is a deliberate public export ----------------------------------


def test_gitcmd_is_exported_from_gitwork() -> None:
    from app import gitwork

    assert "gitcmd" in gitwork.__all__
    assert gitwork.gitcmd.git_output is not None
