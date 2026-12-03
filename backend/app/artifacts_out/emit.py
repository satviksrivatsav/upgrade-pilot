"""Final artifacts (Task 15): evidence.json + migration-report.md + patch.

Committed in the worktree root + sidecar copy under
``<artifacts_root>/<run_id>/`` (via :class:`app.artifacts.Artifacts`).
``git format-patch <base>..HEAD`` + plain ``.patch`` are generated AFTER
committing artifacts; base = ``worktree.commit`` or passed ``base``. Patch
outputs are sidecar artifacts, not committed self-referentially. Per-attempt
commits are retained; no push/merge/history rewrite; local only. Consumes
Task 12 ``MigrationEngineerOutput``, Task 13 ``VerificationOutput`` and Task 14
``RetryResult``. Persistent warning label always present; no silent anything.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.artifacts import Artifacts
from app.config import Settings
from app.contracts import (
    AppliedChange,
    BreakingChange,
    CheckKind,
    CheckToggles,
    Confidence,
    Evidence,
    FailureAnalysis,
    FailureClass,
    MigrationEngineerOutput,
    RunStatus,
    Usage,
    VerificationOutput,
    WarningLabel,
)
from app.evidence import (
    build_evidence,
    determine_status,
    originals_proof,
    persistent_warning,
    warning_label,
)
from app.gitwork import Worktree, commit_attempt, gitcmd, original_tree_untouched

EVIDENCE_JSON = "evidence.json"
REPORT_MD = "migration-report.md"
PATCH_NAME = "migration.patch"
FORMAT_PATCH_DIR = "format-patch"
SIDECAR_EVIDENCE = EVIDENCE_JSON
SIDECAR_REPORT = REPORT_MD

# Retry status value for needs-manual-review (Task 14 RunStatus; RetryStatus alias)
_NEEDS_MANUAL_REVIEW = RunStatus.NEEDS_MANUAL_REVIEW.value

OUTPUT_LAYOUT = {
    "committed_in_worktree": {
        "evidence_json": EVIDENCE_JSON,
        "migration_report": REPORT_MD,
    },
    "sidecar": {
        "root": "<artifacts_root>/<run_id>/",
        "evidence_json": SIDECAR_EVIDENCE,
        "migration_report": SIDECAR_REPORT,
        "plain_patch": PATCH_NAME,
        "format_patch_dir": FORMAT_PATCH_DIR,
    },
    "patch_not_committed_self_referentially": True,
    "per_attempt_commits_retained": True,
    "no_push_no_merge_no_history_rewrite": True,
}


@dataclass
class EmitResult:
    """Result of emitting final artifacts (Task 15 output layout)."""

    status: RunStatus
    evidence: list[Evidence]
    evidence_json_path: Path
    report_path: Path
    patch_path: Path
    format_patch_dir: Path
    warnings: list[WarningLabel]
    originals_proof: dict[str, Any]
    commits: list[str]
    sidecar_dir: Path
    output_layout: dict[str, Any] = field(default_factory=lambda: dict(OUTPUT_LAYOUT))


def _norm_status(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, RunStatus):
        return value.value
    val = getattr(value, "value", value)  # enum-like (incl. RetryStatus alias)
    return str(val)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _migration_parts(
    migration: MigrationEngineerOutput | None,
) -> tuple[list[AppliedChange], list[str], list[str], list[WarningLabel], str | None]:
    if migration is None:
        return [], [], [], [], None
    return (
        list(migration.applied_changes),
        list(migration.commits),
        list(migration.tests_added),
        list(migration.warnings or []),
        migration.notes or None,
    )


def _pre_existing_list(
    pre_existing: list[FailureAnalysis] | None, verification: VerificationOutput | None
) -> list[FailureAnalysis]:
    out: list[FailureAnalysis] = list(pre_existing or [])
    if verification is not None:
        out.extend(verification.pre_existing or [])
        for fa in verification.failure_analysis or []:
            if fa.classification == FailureClass.PRE_EXISTING:
                out.append(fa)
    # dedupe
    seen: set[str] = set()
    uniq: list[FailureAnalysis] = []
    for fa in out:
        key = fa.model_dump_json()
        if key not in seen:
            seen.add(key)
            uniq.append(fa)
    return uniq


def _original_suite_green_after(
    verification: VerificationOutput | None, originals_intact: bool
) -> bool:
    if not originals_intact or verification is None or not verification.passed:
        return False
    for fa in list(verification.pre_existing or []) + list(
        verification.failure_analysis or []
    ):
        if fa.check == CheckKind.PYTEST and fa.classification in (
            FailureClass.PRE_EXISTING,
            FailureClass.MIGRATION_CAUSED,
        ):
            return False
    for r in verification.per_check_results or []:
        if r.kind == CheckKind.PYTEST and not r.skipped and not r.passed:
            return False
    return True


def _md(items: list[str]) -> str:
    if not items:
        return "_none_"
    return "\n".join(f"- {x}" for x in items)


def _fa_md(fa: FailureAnalysis) -> str:
    return f"- **{fa.check.value}** [{fa.classification.value}] {fa.root_cause}" + (
        f" — suggested fix: {fa.suggested_fix}" if fa.suggested_fix else ""
    )


def _render_report(
    *,
    title: str,
    status: RunStatus,
    persistent: WarningLabel,
    verification: VerificationOutput | None,
    evidence: list[Evidence],
    proof: dict[str, Any],
    per_attempt_commits: list[str],
    commits: list[str],
    pre_existing: list[FailureAnalysis],
    unresolved: list[str],
    recommended_manual_fixes: list[str],
    needs_manual_review: bool,
    warnings: list[WarningLabel],
    tests_added: list[str],
    patch_path: Path,
    format_patch_dir: Path,
    base: str,
    notes: str | None,
    attempts_log_retained: bool,
    extra: dict[str, Any],
) -> str:
    L: list[str] = []
    L.append(f"# {title}")
    L.append("")
    # ---- status + persistent warning label
    L.append("## Status")
    L.append("")
    L.append(f"**status:** `{status.value}`")
    L.append(f"**needs-manual-review:** {str(needs_manual_review).lower()}")
    L.append("")
    L.append("### Warning label (persistent — always present)")
    L.append("")
    L.append(f"- **kind:** `{persistent.kind}`")
    L.append(f"- **message:** {persistent.message}")
    L.append("- **details:**")
    for k in (
        "status",
        "pre_existing_count",
        "unresolved_count",
        "needs_manual_review",
        "originals_byte_identical",
        "originals_modified",
        "original_tree_untouched",
        "originals_are_byte_identical_proven",
        "no_silent_anything",
    ):
        if k in persistent.details:
            L.append(f"  - `{k}`: {persistent.details[k]}")
    L.append("")
    # ---- summary
    L.append("## Summary")
    L.append("")
    applied_n = len(evidence)
    checks_n = len(verification.per_check_results) if verification else 0
    L.append(f"- per-change evidence records: {applied_n}")
    L.append(
        f"- checks run: {checks_n}; verification passed: "
        f"{verification.passed if verification else 'n/a'}"
    )
    L.append(
        f"- per-attempt commits retained: {len(per_attempt_commits)}; "
        f"total commits on branch (incl. artifacts): {len(commits)}"
    )
    L.append(
        f"- tests added (new files only; originals unchanged): {tests_added or 'none'}"
    )
    L.append(
        f"- pre-existing (baseline) failures: {len(pre_existing)} "
        "(not blocking; not counted as regression; never hidden)"
    )
    L.append(f"- unresolved: {len(unresolved)}")
    L.append(f"- needs-manual-review: {str(needs_manual_review).lower()}")
    if notes:
        L.append(f"- migration notes: {notes}")
    L.append("")
    # ---- originals byte-identical proof
    L.append("## Originals byte-identical proof")
    L.append("")
    L.append(f"- original_tree_untouched: {proof.get('original_tree_untouched')}")
    L.append(f"- originals_byte_identical: {proof.get('originals_byte_identical')}")
    L.append(f"- originals_modified: {proof.get('originals_modified')}")
    L.append(
        f"- original_tests_hash_baseline: `{proof.get('original_tests_hash_baseline')}`"
    )
    L.append(
        f"- original_tests_hash_current: `{proof.get('original_tests_hash_current')}`"
    )
    L.append(
        f"- original test suite byte-identical vs base; added NEW test files allowed; "
        f"originals unchanged: {proof.get('originals_byte_identical')}"
    )
    L.append(f"- tests_added: {proof.get('tests_added') or 'none'}")
    L.append(
        f"- original checkout untouched (`app.gitwork.original_tree_untouched`): "
        f"{proof.get('original_tree_untouched')}"
    )
    L.append(
        "- hashes via `app.checks.original_tests_hash`; byte-identical check vs base "
        "commit via `app.gitwork.gitcmd`; originals at base commit"
    )
    L.append("")
    # ---- per-attempt commits
    L.append("## Per-attempt commits")
    L.append("")
    L.append(
        f"- per-attempt commits retained (not rewritten; local only; no push/merge): "
        f"{len(per_attempt_commits)}"
    )
    L.append(_md(per_attempt_commits))
    L.append("")
    L.append(f"- attempts log retained: {str(attempts_log_retained).lower()}")
    L.append("- all commits on branch (incl. per-attempt + artifacts commits):")
    L.append(_md(commits))
    L.append("")
    # ---- verification per-check + classification
    L.append("## Verification")
    L.append("")
    if verification is None:
        L.append("_no verification result_")
    else:
        L.append(f"- passed: {verification.passed}; attempts: {verification.attempts}")
        L.append(
            f"- regressions_vs_baseline (migration-caused only): "
            f"{verification.regressions_vs_baseline or 'none'}"
        )
        L.append(
            f"- original_tests_hash: `{verification.original_tests_hash or 'n/a'}`"
        )
        L.append("")
        L.append("### Per-check results")
        L.append("")
        for r in verification.per_check_results:
            state = "skipped" if r.skipped else ("passed" if r.passed else "FAILED")
            L.append(f"- **{r.kind.value}** ({r.tool}): {state}")
        L.append("")
        L.append("### Failure analysis (classification)")
        L.append("")
        if verification.failure_analysis:
            L.append("\n".join(_fa_md(fa) for fa in verification.failure_analysis))
        else:
            L.append("_no failures_")
        L.append("")
        L.append("### Warnings from verification")
        L.append("")
        L.append(_md([f"`{w.kind}`: {w.message}" for w in verification.warnings or []]))
    L.append("")
    # ---- pre-existing (Q11)
    L.append("## Pre-existing (baseline) failures")
    L.append("")
    L.append(
        "Pre-existing (baseline) failures are **not blocking**, **not counted as "
        "regression**, **accurate**, **never hidden/disclaimed**; proceeding past "
        "pre-existing yields success-with-warnings (Q11)."
    )
    L.append("")
    if pre_existing:
        L.append("\n".join(_fa_md(fa) for fa in pre_existing))
    else:
        L.append("_none_")
    L.append("")
    # ---- unresolved
    L.append("## Unresolved")
    L.append("")
    L.append("Unresolved usages / items are surfaced, never silently dropped.")
    L.append("")
    L.append(_md(unresolved))
    L.append("")
    # ---- recommended manual fixes
    L.append("## Recommended manual fixes")
    L.append("")
    if needs_manual_review or recommended_manual_fixes:
        L.append(_md(recommended_manual_fixes))
    else:
        L.append("_none_ (not needs-manual-review)")
    L.append("")
    # ---- warnings
    L.append("## Warnings")
    L.append("")
    L.append("No silent anything; every warning surfaced.")
    L.append("")
    if warnings:
        L.append("\n".join(f"- `{w.kind}`: {w.message}" for w in warnings))
    else:
        L.append("_no additional warnings_")
    L.append("")
    # ---- evidence per change
    L.append("## Evidence (per change)")
    L.append("")
    L.append(
        "Per-change `Evidence{breaking_change,citation,usage,confidence,before->after,"
        "why_safe,tests_added,verification_result}`; see `evidence.json`. "
        "Evidence is produced on needs-manual-review too."
    )
    L.append("")
    if not evidence:
        L.append("_no applied changes_")
    for i, e in enumerate(evidence, 1):
        L.append(f"### Change {i}")
        L.append("")
        L.append(f"- breaking_change: {e.breaking_change}")
        c = e.citation
        L.append(
            f"- citation: `{c.kind}` `{c.version}` {c.url_or_path} "
            f"(accessed {c.accessed_at}) snippet: {c.snippet!r}"
        )
        u = e.usage
        L.append(
            f"- usage: file={u.file} line={u.line} symbol={u.symbol} kind={u.kind.value} "
            f"confidence={u.confidence.value} unresolved={u.unresolved}"
        )
        L.append(f"  - snippet: {u.snippet!r}")
        L.append(f"- confidence: {e.confidence.value}")
        L.append(f"- before->after: `{e.before_after}`")
        L.append(f"- why_safe: {e.why_safe}")
        L.append(f"- tests_added: {e.tests_added or 'none'}")
        L.append(f"- verification_result: **{e.verification_result}**")
        L.append("")
    # ---- patch info
    L.append("## Patch")
    L.append("")
    L.append(f"- base: `{base}`")
    L.append(
        "- applies cleanly to base (applies to base commit; per-attempt commits retained)"
    )
    L.append(
        f"- `git format-patch {base}..HEAD -o {format_patch_dir}` output in "
        f"`{format_patch_dir}` (git format-patch; applies with `git am`)"
    )
    L.append(
        f"- plain `.patch` (git diff {base} HEAD; applies with `git apply`): `{patch_path}`"
    )
    L.append("- patch outputs are sidecar artifacts (not committed self-referentially)")
    L.append(
        "- `migration-report.md` + `evidence.json` committed in worktree root + sidecar copy"
    )
    L.append(
        "- per-attempt commits retained; stop at patch; no push/merge/PR/history rewrite; local only"
    )
    L.append("")
    if extra:
        L.append("## Additional detail")
        L.append("")
        for k, v in extra.items():
            L.append(f"- {k}: {v}")
        L.append("")
    return "\n".join(L)


def emit_artifacts(
    worktree: Worktree,
    *,
    evidence: list[Evidence] | None = None,
    applied_changes: list[AppliedChange] | MigrationEngineerOutput | None = None,
    verification: VerificationOutput | None = None,
    retry: object | None = None,
    migration: MigrationEngineerOutput | None = None,
    commits: list[str] | None = None,
    tests_added: list[str] | None = None,
    warnings: list[WarningLabel] | None = None,
    unresolved: list[str] | None = None,
    pre_existing: list[FailureAnalysis] | None = None,
    recommended_manual_fixes: list[str] | None = None,
    needs_manual_review: bool = False,
    retry_status: object = None,
    c_strict: bool = False,
    toggles: CheckToggles | None = None,
    proceed_with_pre_existing: bool = True,
    base: str | None = None,
    run_id: str | None = None,
    artifacts: Artifacts | None = None,
    artifacts_root: str | Path | None = None,
    commit: bool = True,
    breaking_changes: list[BreakingChange] | None = None,
    usages: list[Usage] | None = None,
    confidence: Confidence | str | None = None,
    verification_result: str | list[str] | None = None,
    original_tests_hash_baseline: str | None = None,
    settings: Settings | None = None,
    title: str = "Migration report",
    **_: Any,
) -> EmitResult:
    """Emit evidence.json + migration-report.md (committed + sidecar) + patch.

    Consumes Task 12 ``MigrationEngineerOutput`` (``migration``), Task 13
    ``VerificationOutput`` (``verification``) and Task 14 ``RetryResult``
    (``retry``): retry.best verification/applied_changes/commits, retry.status
    -> needs-manual-review, retry.recommended_manual_fixes, attempts log
    retained. Generate patch AFTER committing artifacts; base =
    ``worktree.commit`` or ``base``; ``git format-patch <base>..HEAD -o <dir>``
    + plain ``.patch`` = ``git diff <base> HEAD``; re-check
    ``original_tree_untouched`` + originals byte-identical for proof.
    """
    if not isinstance(worktree, Worktree):
        raise TypeError("worktree must be an app.gitwork.Worktree")
    # c-strict toggle (CheckToggles.c_strict, default False); explicit arg wins
    if toggles is not None and toggles.c_strict:
        c_strict = True
    root = worktree.path.resolve()
    repo = worktree.repo
    base_ref = base or worktree.commit or _rev_parse(root, "HEAD")
    base_ref = _rev_parse(root, base_ref) if not _is_sha(base_ref) else base_ref
    run = run_id or worktree.run_id or f"run-{uuid.uuid4().hex}"

    # ---------------- artifacts sink (app.artifacts.Artifacts) -------------
    if artifacts is not None:
        art = artifacts
    else:
        cfg = settings or Settings()
        root_dir = artifacts_root if artifacts_root is not None else cfg.artifacts_root
        art = Artifacts(root_dir)
    sidecar_dir = (art.root / run).resolve()
    sidecar_dir.mkdir(parents=True, exist_ok=True)

    # ---------------- Task 12 / Task 14 inputs ----------------------------
    mig_applied, mig_commits, mig_tests, mig_warnings, mig_notes = _migration_parts(
        migration
    )

    retry_verification: VerificationOutput | None = None
    retry_applied: list[AppliedChange] = []
    retry_commits: list[str] = []
    retry_per_attempt: list[str] = []
    retry_fixes: list[str] = []
    attempts_log_retained = False
    if retry is not None:
        retry_status = retry_status or _norm_status(getattr(retry, "status", None))
        best = getattr(retry, "best", None)
        if best is not None:
            retry_verification = getattr(best, "verification", None)
            retry_applied = list(getattr(best, "applied_changes", []) or [])
            retry_commits = list(getattr(best, "commits", []) or [])
        attempts = list(getattr(retry, "attempts_log", []) or [])
        attempts_log_retained = bool(attempts)
        for a in attempts:
            retry_per_attempt.extend(list(getattr(a, "commits", []) or []))
        retry_fixes = list(getattr(retry, "recommended_manual_fixes", []) or [])

    if verification is None:
        verification = retry_verification

    # ---------------- applied changes / tests -----------------------------
    applied_list: list[AppliedChange] = []
    if isinstance(applied_changes, MigrationEngineerOutput):
        applied_list.extend(applied_changes.applied_changes)
        mig_tests = mig_tests + list(applied_changes.tests_added)
        mig_commits = mig_commits + list(applied_changes.commits)
        mig_warnings = mig_warnings + list(applied_changes.warnings or [])
    else:
        applied_list.extend(applied_changes or [])
    applied_list.extend(mig_applied)
    applied_list.extend(retry_applied)

    tests_added_list = _dedupe(list(tests_added or []) + mig_tests)

    per_attempt = _dedupe(
        list(commits or []) + mig_commits + retry_commits + retry_per_attempt
    )

    # ---------------- warnings -------------------------------------------
    extra_warnings: list[WarningLabel] = list(warnings or []) + mig_warnings
    if verification is not None:
        extra_warnings.extend(verification.warnings or [])

    pre_list = _pre_existing_list(pre_existing, verification)

    # ---------------- retry needs-manual-review --------------------------
    nmr = bool(needs_manual_review) or (
        _norm_status(retry_status) == _NEEDS_MANUAL_REVIEW
    )
    nmr_base = bool(needs_manual_review) or (
        _norm_status(retry_status) == _NEEDS_MANUAL_REVIEW
    )
    fixes = _dedupe(list(recommended_manual_fixes or []) + retry_fixes)

    # ---------------- originals check BEFORE artifacts -------------------
    pre_originals = originals_proof(
        worktree,
        base=base_ref,
        original_tests_hash_baseline=original_tests_hash_baseline,
        tests_added=tests_added_list,
        per_attempt_commits=per_attempt,
        verification=verification,
    )
    originals_intact = bool(
        pre_originals["originals_byte_identical"]
        and pre_originals["original_tree_untouched"]
    )
    if not originals_intact:
        nmr = True

    # unresolved: caller + synthesized unresolved usages (never silently dropped)
    unresolved_list = list(unresolved or [])

    # ---------------- evidence ------------------------------------------
    if evidence is not None:
        ev = list(evidence)
    else:
        ev = build_evidence(
            applied_list,
            breaking_changes=breaking_changes,
            usages=usages,
            verification=verification,
            tests_added=tests_added_list,
            confidence=confidence,
            verification_result=verification_result,
            needs_manual_review=nmr,
            retry_status=retry_status,
        )

    for e in ev:
        if e.usage.unresolved and e.usage.symbol not in unresolved_list:
            unresolved_list.append(
                f"unresolved usage: {e.usage.file}:{e.usage.line} symbol={e.usage.symbol}"
            )

    # ---------------- status + persistent warnings + render -----------
    # originals proof used for the preliminary render; re-checked AFTER commit.

    def _status_for(originals_intact: bool) -> RunStatus:
        return determine_status(
            verification,
            retry_status=retry_status,
            extra_warnings=extra_warnings,
            unresolved=unresolved_list,
            c_strict=c_strict,
            originals_intact=originals_intact,
            original_suite_green_after=_original_suite_green_after(
                verification, originals_intact
            ),
            needs_manual_review=nmr_base or (not originals_intact),
            pre_existing=pre_list,
            proceed_with_pre_existing=proceed_with_pre_existing,
        )

    def _warnings_for(status: RunStatus, proof: dict[str, Any]) -> list[WarningLabel]:
        nmr_final_local = status == RunStatus.NEEDS_MANUAL_REVIEW
        intact_local = bool(proof.get("originals_byte_identical")) and bool(
            proof.get("original_tree_untouched")
        )
        persistent_local = persistent_warning(
            status=status,
            pre_existing=pre_list,
            unresolved=unresolved_list,
            needs_manual_review=nmr_final_local,
            originals_proof=proof,
            warnings=extra_warnings,
            tests_added=tests_added_list,
            recommended_manual_fixes=fixes,
        )
        ws = _dedupe_warnings([persistent_local] + extra_warnings)
        # originals proof + originals-modified (never silent); note cancelled vs nmr
        ws.append(
            warning_label(
                "originals-proof",
                "originals byte-identical proven"
                if intact_local
                else "originals byte-identical check FAILED",
                dict(proof),
            )
        )
        if not proof.get("originals_byte_identical") or not proof.get(
            "original_tree_untouched"
        ):
            ws.append(
                warning_label(
                    "originals-modified",
                    "original test suite is not byte-identical vs base or original checkout not untouched",
                    dict(proof),
                )
            )
        if pre_list:
            ws.append(
                warning_label(
                    "pre-existing",
                    f"{len(pre_list)} pre-existing (baseline) failure(s); not blocking; "
                    "not counted as regression; never hidden",
                    {"pre_existing": [fa.model_dump(mode="json") for fa in pre_list]},
                )
            )
        if unresolved_list:
            ws.append(
                warning_label(
                    "unresolved",
                    f"{len(unresolved_list)} unresolved item(s); surfaced, not silently dropped",
                    {"unresolved": list(unresolved_list)},
                )
            )
        if nmr_final_local:
            ws.append(
                warning_label(
                    "needs-manual-review",
                    "needs-manual-review; never success",
                    {"recommended_manual_fixes": list(fixes)},
                )
            )
        return ws

    # ---------------- serialize + write evidence.json -------------------
    evidence_json = json_dumps_evidence(ev)
    evidence_path = root / EVIDENCE_JSON
    report_path = root / REPORT_MD

    # ---------------- patch paths (filled after commit) -----------------
    patch_path = sidecar_dir / PATCH_NAME
    format_patch_dir = sidecar_dir / FORMAT_PATCH_DIR

    def _render(
        proof: dict[str, Any],
        status: RunStatus,
        warnings_list: list[WarningLabel],
        commits_list: list[str],
    ) -> str:
        return _render_report(
            title=title,
            status=status,
            persistent=warnings_list[0]
            if warnings_list
            else persistent_warning(
                status=status,
                pre_existing=pre_list,
                unresolved=unresolved_list,
                needs_manual_review=status == RunStatus.NEEDS_MANUAL_REVIEW,
                originals_proof=proof,
                warnings=extra_warnings,
                tests_added=tests_added_list,
                recommended_manual_fixes=fixes,
            ),
            verification=verification,
            evidence=ev,
            proof=proof,
            per_attempt_commits=per_attempt,
            commits=commits_list,
            pre_existing=pre_list,
            unresolved=unresolved_list,
            recommended_manual_fixes=fixes,
            needs_manual_review=status == RunStatus.NEEDS_MANUAL_REVIEW,
            warnings=warnings_list,
            tests_added=tests_added_list,
            patch_path=patch_path,
            format_patch_dir=format_patch_dir,
            base=base_ref,
            notes=mig_notes,
            attempts_log_retained=attempts_log_retained,
            extra={},
        )

    committed_commits = list(per_attempt)
    artifacts_commits: list[str] = []

    # preliminary status/proof for draft
    pre_intact = bool(
        pre_originals["originals_byte_identical"]
        and pre_originals["original_tree_untouched"]
    )
    status = _status_for(pre_intact)
    all_warnings = _warnings_for(status, pre_originals)

    # write committed artifacts FIRST, then commit, then re-check originals, then commit final report
    # Task 22: never write secrets to disk artifacts; scrub rendered text.
    from app.secrets import scrub as _scrub

    evidence_json = _scrub(evidence_json)
    evidence_path.write_text(evidence_json, encoding="utf-8")
    report_path.write_text(
        _scrub(_render(pre_originals, status, all_warnings, committed_commits)),
        encoding="utf-8",
    )

    # ---------------- commit artifacts (local; allow empty; never push) ---
    if commit:
        artifacts_commits.append(
            commit_attempt(worktree, f"evidence + migration report ({status.value})")
        )
        committed_commits = committed_commits + list(artifacts_commits)

    # ---------------- re-check originals for proof AFTER commit ---------
    # fold POST-COMMIT truth into status + originals-modified + rendered report
    final_originals = originals_proof(
        worktree,
        base=base_ref,
        original_tests_hash_baseline=original_tests_hash_baseline,
        tests_added=tests_added_list,
        per_attempt_commits=per_attempt,
        verification=verification,
    )
    final_originals["original_tree_untouched"] = bool(original_tree_untouched(repo))
    final_originals["originals_intact"] = bool(
        final_originals["originals_byte_identical"]
        and final_originals["original_tree_untouched"]
    )
    final_intact = bool(final_originals["originals_intact"])
    final_status = _status_for(final_intact)
    final_warnings = _warnings_for(final_status, final_originals)

    # render FINAL proof + status in migration-report.md
    report_path.write_text(
        _scrub(
            _render(final_originals, final_status, final_warnings, committed_commits)
        ),
        encoding="utf-8",
    )

    if commit:
        artifacts_commits.append(
            commit_attempt(
                worktree, f"originals proof + final report ({final_status.value})"
            )
        )
        committed_commits = committed_commits + [artifacts_commits[-1]]

    # proof re-check once more (artifacts commit cannot affect originals) + render final
    final_originals["original_tree_untouched"] = bool(original_tree_untouched(repo))
    final_originals["originals_intact"] = bool(
        final_originals["originals_byte_identical"]
        and final_originals["original_tree_untouched"]
    )

    status = final_status
    all_warnings = final_warnings

    # ---------------- generate patch AFTER committing artifacts ---------
    _emit_patch(root, base_ref, patch_path, format_patch_dir)

    # ---------------- sidecar copies (app.artifacts.Artifacts) ----------
    art.write_text(art.path_for(run, SIDECAR_EVIDENCE), evidence_json)
    art.write_text(
        art.path_for(run, SIDECAR_REPORT),
        _scrub(_render(final_originals, status, all_warnings, committed_commits)),
    )

    artifacts_commit = ",".join(artifacts_commits)

    # sidecar patch artifacts (NOT committed self-referentially)
    # (patch files already in sidecar dir, outside worktree)

    # sidecar patch artifacts (NOT committed self-referentially)
    # (patch files already in sidecar dir, outside worktree)

    output_layout = dict(OUTPUT_LAYOUT)
    output_layout.update(
        {
            "worktree_root": str(root),
            "evidence_json_committed": str(evidence_path),
            "migration_report_committed": str(report_path),
            "sidecar_dir": str(sidecar_dir),
            "plain_patch": str(patch_path),
            "format_patch_dir": str(format_patch_dir),
            "base": base_ref,
            "run_id": run,
            "artifacts_commit": artifacts_commit or None,
            "status": status.value,
        }
    )

    return EmitResult(
        status=status,
        evidence=ev,
        evidence_json_path=evidence_path,
        report_path=report_path,
        patch_path=patch_path,
        format_patch_dir=format_patch_dir,
        warnings=all_warnings,
        originals_proof=final_originals,
        commits=committed_commits,
        sidecar_dir=sidecar_dir,
        output_layout=output_layout,
    )


def _dedupe_warnings(items: list[WarningLabel]) -> list[WarningLabel]:
    seen: set[str] = set()
    out: list[WarningLabel] = []
    for w in items:
        key = w.model_dump_json()
        if key not in seen:
            seen.add(key)
            out.append(w)
    return out


def _is_sha(ref: str) -> bool:
    import re

    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref or ""))


def _rev_parse(root: Path, ref: str) -> str:
    try:
        return gitcmd.git_output(root, "rev-parse", ref)
    except Exception:  # noqa: BLE001 - rev-parse failed; return ref unchanged
        return ref


def _emit_patch(
    root: Path, base: str, patch_path: Path, format_patch_dir: Path
) -> None:
    """git format-patch <base>..HEAD -o <dir> + plain .patch = git diff <base> HEAD."""
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    format_patch_dir.mkdir(parents=True, exist_ok=True)
    # clear any stale format-patch outputs
    for old in format_patch_dir.glob("*.patch"):
        old.unlink()
    gitcmd.run_git(root, "format-patch", f"{base}..HEAD", "-o", str(format_patch_dir))
    diff = gitcmd.git_output(root, "diff", base, "HEAD")
    patch_path.write_text(
        diff + ("\n" if diff and not diff.endswith("\n") else ""), encoding="utf-8"
    )


def json_dumps_evidence(ev: list[Evidence]) -> str:
    """evidence.json: a JSON array of Evidence records (nothing dropped)."""
    import json

    return (
        json.dumps([e.model_dump(mode="json") for e in ev], indent=2, sort_keys=True)
        + "\n"
    )
