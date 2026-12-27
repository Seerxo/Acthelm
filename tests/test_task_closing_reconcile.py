"""app/task_closing.py against the real reconcile pass: what the rule tells the founder is what the worker then does."""
import itertools

import pytest

from app import control, enums, models, stage_c, stage_c_ci, stage_c_merge_grant, stage_c_verify, stage_c_worker, task_closing
from tests.test_stage_c_publication_reconcile import failed_publication  # noqa: F401
from tests.test_stage_c_worker import (_merged_pr_facts, _published_task_for_merge_reconciliation,
                                       _same_repository_publishing)  # noqa: F401
from tests.test_worker import _db

S = enums.TaskStatus
FOLLOWED = "its pull request is not recorded as ended"
STAGES = ("PR_OPEN", "CI", "READY_TO_MERGE", "IMPLEMENTING", "INDEPENDENT_REVIEW", "MERGED", "VERIFYING", "MEASURED", "ABANDONED")
ERRORS = (None, "PR_FAILED", "RUNTIME_ERROR", "Merge not recorded: x", "PR closed without merge; the founder decides")


def facts(task, name):
    if name == "unreadable":
        raise RuntimeError("GitHub did not answer")
    merged = _merged_pr_facts(task, timestamps=True)
    return {"open": {**merged, "state": "open", "merged": False, "merged_by": None, "merge_commit": None, "checks": [], "checks_complete": False},
            "failed": {**merged, "state": "open", "merged": False, "merged_by": None, "merge_commit": None,
                       "checks": [{"name": "python", "status": "completed", "conclusion": "failure"}]},
            "closed": {**merged, "merged": False, "merged_by": None, "merge_commit": None},
            "closed moved": {**merged, "merged": False, "merged_by": None, "merge_commit": None, "head_sha": "b" * 40},
            "merged": merged, "merged by another": {**merged, "merged_by": "someone-else"}}[name]


GITHUB = ("open", "failed", "closed", "closed moved", "merged", "merged by another", "unreadable")


@pytest.fixture
def github(monkeypatch):
    """What GitHub answers from now on; the merge commit's own CI failed, which ends a MERGED task."""
    now = {}
    monkeypatch.setattr(stage_c_ci, "gh_facts", lambda *a, **k: facts(now["task"], now["name"]))
    monkeypatch.setattr(stage_c_worker, "live_shas", lambda db: ("d" * 40, "d" * 40))
    monkeypatch.setattr(stage_c_verify, "gh_facts", lambda *a, **k: {"main_ci": "failure", "live_contains_merge": True})
    monkeypatch.setattr(stage_c_worker, "admission", lambda db, task: now.get("refused"))
    return now


def build(status, stage, error, attempt=None):
    db = _db()
    task = _published_task_for_merge_reconciliation(db)
    if stage != "PR_OPEN":
        evidence = {"MERGED": {"merge_commit": "c" * 40}, "VERIFYING": {"verified_at": "2026-12-01T00:00:00+00:00"}}.get(stage, {})
        imp = task.context["improvement"]
        task.context = {**task.context, "improvement": {**imp, "stage": stage, "history": [
            *imp["history"], {"stage": stage, "at": "2026-12-01T00:00:00+00:00", "actor": "test", "evidence": evidence}]}}
    task.status, task.error = status, error
    if attempt:
        db.add(models.ControlState(key=stage_c_merge_grant.KEY_PREFIX + task.key, updated_by="test", value={
            "task_key": task.key, "consumed_at": "2026-12-01T00:00:00+00:00", "attempt": attempt}))
    db.commit()
    return db, task


def seen(task):
    return task.status, task.error, task.context["improvement"]["stage"]


def one_pass(db, task):
    """One reconcile pass; what the rule said before it must have covered every change it made."""
    said, before = task_closing.check(db, task), seen(task)
    stage_c_worker.reconcile(db)
    db.refresh(task)
    changed = seen(task) != before
    if changed:
        assert said.hold or any("worker may still record" in c or "checks after the merge" in c for c in said.confirm), (before, seen(task), said)
    return said, changed


@pytest.mark.parametrize("status", [S.REVIEW, S.BLOCKED, S.READY, S.BACKLOG, S.FAILED, S.IN_PROGRESS, S.WAITING_EXTERNAL])
def test_the_worker_changes_no_task_the_rule_calls_settled_and_every_hold_ends(github, status):
    retired = {"state": "UNRESOLVED", "retired_at": "x", "pr_state": "closed"}
    for stage, (error, attempt) in itertools.product(STAGES, [*((e, None) for e in ERRORS), (None, retired)]):
        # The worker reads GitHub for the first three only; for the others two answers prove that it does not.
        for name in GITHUB if status in (S.REVIEW, S.BLOCKED, S.READY) else ("closed", "merged"):
            db, task = build(status, stage, error, attempt)
            github.update(task=task, name=name)
            said, _ = one_pass(db, task)
            if said.hold and name in ("closed", "closed moved", "merged", "merged by another"):   # what it names really ends it
                assert said.hold.startswith(FOLLOWED)
                stage_c_worker.reconcile(db)
                db.refresh(task)
                assert task_closing.check(db, task).hold is None, (stage, error, seen(task))
            db.close()


@pytest.mark.parametrize("first", GITHUB)
def test_the_rule_stays_true_after_what_the_worker_itself_recorded(github, first):
    """The second pass starts from real records: also a merge block the worker may still take back."""
    for stage, name in itertools.product(("PR_OPEN", "CI", "READY_TO_MERGE"), GITHUB):
        db, task = build(S.REVIEW, stage, None)
        github.update(task=task, name=first)
        one_pass(db, task)
        github.update(name=name)
        one_pass(db, task)
        github.update(name="closed")
        for _ in range(2):
            stage_c_worker.reconcile(db)
        db.refresh(task)
        assert task_closing.check(db, task).hold is None, (stage, first, name, seen(task))
        db.close()


def test_a_merge_the_worker_may_still_record_says_so(github):
    db, task = build(S.REVIEW, "PR_OPEN", None)
    github.update(task=task, name="merged by another")
    one_pass(db, task)
    assert task.error.startswith(stage_c_ci.MERGE_NOT_RECORDED) and stage_c_ci.merge_recovery_block(db, task)
    assert any("may still record" in c for c in task_closing.check(db, task).confirm)
    task.context = {**task.context, "improvement": {**task.context["improvement"], "stage": "IMPLEMENTING"}}
    assert any("does not record" in c for c in task_closing.check(db, task).confirm)


def test_a_task_the_worker_does_not_admit_is_not_said_to_be_followed(github):
    db, task = build(S.REVIEW, "CI", None)
    github.update(task=task, name="closed", refused="stage_c_project_not_active")
    said, changed = one_pass(db, task)
    assert not changed and said.hold is None and any("does not follow" in c for c in said.confirm)


def test_a_publication_the_worker_still_looks_for_holds_until_it_is_found(failed_publication):  # noqa: F811
    db, task, *_ = failed_publication
    said = task_closing.check(db, task)
    assert said.hold.startswith("the worker is still asking GitHub")
    db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="test"))
    db.commit()
    assert task_closing.check(db, task).hold.endswith("reads GitHub again only after Resume")
    db.delete(db.get(models.ControlState, control._PAUSE_KEY))
    db.commit()
    stage_c_worker.reconcile(db)
    assert task.status == S.REVIEW and task_closing.check(db, task).hold.startswith(FOLLOWED)


def test_a_publication_the_worker_gave_up_on_can_be_closed_with_an_acknowledgement(failed_publication):  # noqa: F811
    db, task, run, *_ = failed_publication
    run.tool_calls = {**run.tool_calls, "publication_recovery": {"attempts": 99, "next_check_at": "x"}}
    db.commit()
    assert task_closing.check(db, task).hold
    stage_c_worker.reconcile(db)
    said = task_closing.check(db, task)
    assert said.hold is None and any("PR_FAILED: read-only" in c for c in said.confirm)


@pytest.mark.parametrize("closed", [S.CANCELLED, S.DONE])
def test_the_worker_never_blocks_a_task_that_was_closed_meanwhile(github, closed):
    db, task = build(closed, "IMPLEMENTING", None)              # reconcile listed it as READY, then the founder closed it
    github.update(task=task, name="closed")
    assert stage_c_worker.published_guard(db, task) == "task_changed"
    db.refresh(task)
    assert task.status == closed and task.error is None
