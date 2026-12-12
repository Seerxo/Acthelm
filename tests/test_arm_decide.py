"""The arming decision (app/stage_c_arm.decide) answers ARM only while the founder's one-task authorization, or the
authorized task's own run, exists; it never writes. Break caught: an ARM without live founder authority, a finished
run's lease keeping it ARM, or a read error answering ARM."""
from datetime import datetime, timedelta, timezone

import pytest

from app import control, enums, models, stage_c, stage_c_arm, stage_c_worker
from tests.test_stage_c_worker import FOUNDER_ID, SHA_A, SHA_B, fully_accepted, runtime_report, write_task

LEASE = stage_c.lease_key(stage_c_worker.REPOSITORY)


def _consume(db, task, *, started=True, lease=None, old=False):
    """Consume the grant with one run. lease: None (no lease), "own" (this run's lease), "other" (an earlier run's
    lease of the same task), "bare" (no run id recorded), "exp" (this run's, expired), "task" (another task's).
    old: the run started before CONSUME_GAP, so only a lease can keep the worker armed."""
    now = datetime.now(timezone.utc)
    task.status = enums.TaskStatus.IN_PROGRESS
    run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED if started else
                          enums.AgentRunStatus.FAILED)
    db.add(run)
    db.flush()
    assert control.consume_pilot_authorization(db, task.key, SHA_A, run.id) is None
    if old:
        run.started_at = now - stage_c_arm.CONSUME_GAP - timedelta(minutes=1)
    if lease:
        holder = "stage-c-runner:TASK-9999" if lease == "task" else f"stage-c-runner:{task.key}"
        owner = {"own": run.id, "exp": run.id, "task": run.id, "other": run.id + 1000, "bare": None}[lease]
        at = now - timedelta(hours=2) if lease == "exp" else now
        stage_c.acquire(db, stage_c_worker.REPOSITORY, holder, timedelta(minutes=30), now=at, run_id=owner)
    db.commit()


def _setup(db, task, case):
    now = datetime.now(timezone.utc)
    if case in ("ok", "pause", "acc", "stale", "run", "lease", "idle", "rev_run", "old_run", "gap_in", "gap_out",
                "l_fail", "l_other", "l_bare", "l_exp", "l_task"):
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
    if case == "rev":
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
        control.revoke_pilot_authorization(db, actor=FOUNDER_ID)
    if case == "exp":
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID, now=now - timedelta(hours=1))
    if case == "sha":
        control.authorize_pilot(db, task.key, SHA_B, founder=FOUNDER_ID)
    if case == "pause":
        control.set_agents_paused(db, True, actor="operator:test", reason="test")
    if case == "acc":
        db.delete(db.get(models.ControlState, control.ACCEPTANCE))
        db.commit()
    if case == "stale":
        runtime_report(db, SHA_A, age=timedelta(minutes=20))
    if case in ("run", "idle", "old_run"):
        _consume(db, task, started=case != "idle")
    if case in ("gap_in", "gap_out"):   # STARTED, no lease: armed only within CONSUME_GAP (120 s) of its start
        _consume(db, task)
        run = db.query(models.AgentRun).filter_by(task_id=task.id).one()
        run.started_at = now - stage_c_arm.CONSUME_GAP + (timedelta(seconds=1) if case == "gap_in" else
                                                          timedelta(seconds=1) * -1)
        db.commit()
    if case == "old_run":   # an interrupted run never recovered: STARTED, no lease, older than the consume gap
        run = db.query(models.AgentRun).filter_by(task_id=task.id).one()
        run.started_at = now - stage_c_arm.CONSUME_GAP - timedelta(minutes=1)
        db.commit()
    if case in ("lease", "rev_run"):
        _consume(db, task, lease="own", old=True)
    if case == "l_fail":   # R4a-1v6 review finding 1: a finished (FAILED) run's lease never keeps the worker armed
        _consume(db, task, started=False, lease="own", old=True)
    if case in ("l_other", "l_bare", "l_exp", "l_task"):
        _consume(db, task, lease=case[2:], old=True)
    if case == "rev_run":
        control.revoke_pilot_authorization(db, actor=FOUNDER_ID)


CASES = [
    ("ok", ("ARM", "TASK-0100")),
    ("none", ("DISARM", "stage_c_authorization_missing")),
    ("rev", ("DISARM", "stage_c_authorization_missing")),
    ("exp", ("DISARM", "stage_c_authorization_expired")),
    ("sha", ("DISARM", "stage_c_authorization_invalid")),
    ("pause", ("DISARM", "paused")),
    ("acc", ("DISARM", "not_accepted")),
    ("stale", ("DISARM", "not_ready")),
    ("run", ("ARM", "TASK-0100")),
    ("lease", ("ARM", "TASK-0100")),
    ("l_fail", ("DISARM", "stage_c_authorization_consumed")),
    ("l_other", ("DISARM", "stage_c_authorization_consumed")),
    ("l_bare", ("DISARM", "stage_c_authorization_consumed")),
    ("l_exp", ("DISARM", "stage_c_authorization_consumed")),
    ("l_task", ("DISARM", "stage_c_authorization_consumed")),
    ("idle", ("DISARM", "stage_c_authorization_consumed")),
    ("old_run", ("DISARM", "stage_c_authorization_consumed")),
    ("gap_in", ("ARM", "TASK-0100")),
    ("gap_out", ("DISARM", "stage_c_authorization_consumed")),
    ("rev_run", ("DISARM", "stage_c_authorization_missing")),
]


@pytest.mark.parametrize("case,want", CASES, ids=[c for c, _ in CASES])
def test_decide(monkeypatch, tmp_path, case, want):
    db = fully_accepted(monkeypatch, tmp_path, SHA_A)
    runtime_report(db, SHA_A)
    task = write_task(db)
    _setup(db, task, case)
    had_lease = db.get(models.ControlState, LEASE) is not None
    assert stage_c_arm.decide(db, SHA_A) == want
    # Read-only: nothing added or changed, and no lease row created where there was none.
    assert not db.new and not db.dirty and (db.get(models.ControlState, LEASE) is not None) == had_lease


def test_decide_errors(monkeypatch, tmp_path):
    db = fully_accepted(monkeypatch, tmp_path, SHA_A)
    runtime_report(db, SHA_A)
    control.authorize_pilot(db, write_task(db).key, SHA_A, founder=FOUNDER_ID)
    assert stage_c_arm.decide(object(), SHA_A) == ("DISARM", "read_error")      # unreadable database
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", SHA_B)
    assert stage_c_arm.decide(db, SHA_A) == ("DISARM", "api_sha_mismatch")
