"""The Desk against the real API. desk/src/lib/desk.contract.json holds what the Desk sends and what the API answers:
this test posts the first through the real routes and compares the second with the live answers; the Desk's own tests
(desk/src/lib/contract.test.ts) read the same file. After an intended change: DESK_CONTRACT=write pytest <this file>."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import control, enums, main, merge_authority, models, stage_c_worker
from tests import test_c6_merge as c6
from tests.test_founder_authorization import ASSERT, FID, SHA as DEPLOYED, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import _ready, _same_repository_publishing  # noqa: F401 (autouse)

FIXTURE = Path(__file__).parent.parent / "desk/src/lib/desk.contract.json"
SENT = json.loads(FIXTURE.read_text())["sent"]
ALIVE = {"status": "HEALTHY", "runtime": {"git_sha": DEPLOYED}, "autonomy": {"code_write_flag": True, "stage": "C"}}


def _seed(engine, monkeypatch):
    monkeypatch.setattr(main.worker, "worker_state", lambda db: ALIVE)
    with Session(engine) as db:
        db.add_all([models.Agent(key="developer", role="Software", enabled=True), models.Agent(key="ceo", role="Coordination", enabled=True),
                    models.Project(key="company-os", name="Company OS", status="ACTIVE", priority="P1", repository="Seerxo/Acthelm")])
        control.record_acceptance_candidate(db, DEPLOYED, {k: True for k in stage_c_worker.ACCEPTANCE_CHECKS})
        db.commit()


def _call(path, body=None):
    r = _founder().get(path, headers=ASSERT) if body is None else _founder().post(path, json=body, headers=ASSERT)
    return r.status_code, r.json()


def test_contract(env, monkeypatch, tmp_path):  # noqa: F811
    engine = env[0]
    _seed(engine, monkeypatch)
    (tmp_path / "ledger/host").mkdir(mode=0o700, parents=True)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "ledger"))
    monkeypatch.setenv("STAGE_C_MERGE_GRANT_KEY", "k" * 48)
    db, _, _ = _ready(engine)
    db.commit()
    db.close()
    c6._reviewed()
    now = datetime.now(timezone.utc).isoformat()
    merge_authority.record_call(8, "4" * 40)
    merge_authority.write_state({"head": "1" * 40, "unlinked": "2" * 40, "unlinked_found": 7, "checked_at": now, "failed_at": now,
                                 "merges": {f"8.{'4' * 40}": {"state": "CLOSED", "found": 6}},
                                 "problems": [{"found": 5, "commit": "3" * 40, "what": "a direct push", "at": now}]})
    got = {}

    def step(name, status, path, body=None, keep=lambda a: a):
        code, answer = _call(path, body)
        assert code == status, (name, code, answer)
        got[name] = keep(answer)
        return answer
    step("state", 200, "/desk/state", keep=lambda a: {
        "runtime": {k: {"git_sha": a["runtime"][k]["git_sha"]} for k in ("api", "worker")},
        "catalog": {"code_files": a["catalog"]["code_files"]},
        "needs_you": [n for n in a["needs_you"] if str(n["evidence"]).startswith("main_")]})
    key = step("created", 201, "/desk/command", SENT["create"])["key"]
    detail = step("code_task", 200, f"/tasks/{key}")
    assert detail["context"]["stage_c"] == {"paths": SENT["create"]["code_paths"]}      # nothing else of that scope
    stage_c = step("stage_c", 200, "/stage-c/state", keep=lambda a: {"runtime": {k: a["runtime"][k] for k in ("api_sha", "worker_sha", "acceptance")}})
    assert stage_c["runtime"]["acceptance"]["valid"] is not True
    step("accepted", 201, "/stage-c/acceptance", SENT["accept"])
    assert step("authorized", 201, "/stage-c/authorization", SENT["authorize"])["paths"] == detail["context"]["stage_c"]["paths"]
    step("merge_task", 200, "/tasks/TASK-0070")
    step("merge", 200, "/tasks/TASK-0070/merge")
    step("granted", 202, "/tasks/TASK-0070/merge", SENT["merge"])
    step("revoked", 200, "/tasks/TASK-0070/merge/revoke", {})
    with Session(engine) as db:                                     # nothing is live any more
        db.delete(db.scalar(select(models.ControlState).where(models.ControlState.key == c6.ex.KEY_PREFIX + "TASK-0070")))
        db.commit()
    step("nothing_revoked", 200, "/tasks/TASK-0070/merge/revoke", {})
    step("acknowledged", 200, "/main-watch/acknowledge", SENT["acknowledge"])
    step("baseline", 200, "/main-watch/baseline", SENT["baseline"])
    step("call_outcome", 200, "/main-watch/call", SENT["call"])
    # An ordinary request with the same text is active: the code task cannot join it, nor can another one be created.
    active = _call("/desk/command", {"text": SENT["create"]["text"]})[1]["key"]
    assert active in step("not_ready", 409, f"/tasks/{key}/status", {"status": "READY", "actor": "founder"})["detail"]
    assert active in step("not_created", 409, "/desk/command", SENT["create"])["detail"]

    live = {"sent": SENT, "answers": json.loads(re.sub(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(\+00:00|Z)?", "2026-12-22T22:07:42+00:00", json.dumps(got)))}
    if os.environ.get("DESK_CONTRACT") == "write":
        FIXTURE.write_text(json.dumps(live, indent=1, ensure_ascii=False) + "\n")
    assert json.loads(FIXTURE.read_text()) == live, "the API answers differently from what the Desk is tested with"


@pytest.mark.parametrize("pg", [0, 1])
def test_dup(env, monkeypatch, pg):  # noqa: F811
    """Equal requests: one is active at a time. The refusal names it and writes nothing, also when the index decides; once
    it is done or cancelled the same request can be created and made READY."""
    engine = env[0]
    if pg:
        engine = c6._pg_engine()
        models.Base.metadata.create_all(engine)

        def get_db():
            with Session(engine) as s:
                yield s
        main.app.dependency_overrides[main.get_db] = get_db
    try:
        _seed(engine, monkeypatch)
        with Session(engine) as db:
            control.accept_host(db, DEPLOYED, founder=FID)
            db.add(models.ControlState(key=stage_c_worker.RUNTIME_READINESS_KEY, updated_by="watchdog", value={
                "ready": True, "source_sha": DEPLOYED, "checked_at": datetime.now(timezone.utc).isoformat()}))
            db.commit()

        def create(ordinary=False):
            return _call("/desk/command", {"text": SENT["create"]["text"]} if ordinary else SENT["create"])

        def move(key, status="READY"):
            if status == "READY":
                return _call(f"/tasks/{key}/status", {"status": status, "actor": "founder", "evidence": "seen"})
            _call("/stage-c/authorization/revoke", {"reason": "closing"})        # a live authorization holds the task it names
            more = {"reason": "seen", "acknowledged": _call(f"/tasks/{key}")[1]["close_check"]["confirm"]}
            return _call(f"/tasks/{key}/status", {"status": status, "actor": "founder", "evidence": "seen", **more})

        def authorize(key):
            assert _call("/stage-c/authorization", {**SENT["authorize"], "task_key": key})[0] == 201
        first, second, third = (create()[1]["key"] for _ in range(3))         # waiting tasks do not refuse each other
        authorize(first)
        assert move(first)[0] == 200
        real = main._active_twin
        for raced in (False, True):
            misses = [None] * raced                                              # the check runs just before the other commits
            monkeypatch.setattr(main, "_active_twin", lambda *a: misses.pop() if misses else real(*a))
            code, answer = create(ordinary=raced)            # a raced code task only waits; an ordinary one is READY at once
            assert code == 409 and f"{first}, which is still active" in answer["detail"], answer
            misses[:] = [None] * raced
            authorize(second)
            code, answer = move(second)
            assert code == 409 and answer["detail"].startswith(f"{second} has the same request as {first}, which is"), answer
            assert _call(f"/tasks/{second}")[1]["status"] == "BACKLOG"
        with Session(engine) as db:
            assert not db.scalar(select(models.AuditLog.id).where(models.AuditLog.entity_key == second,
                                                                  models.AuditLog.action == "task.status"))
        for closed, following in (("DONE", second), ("CANCELLED", third)):
            assert move(first, closed)[0] == 200
            code, answer = create()                                               # the same request again
            assert code == 201
            for key in (following, answer["key"]):
                authorize(key)
                assert move(key)[0] == 200, closed
                first = key
                if key == following:
                    assert move(key, "CANCELLED")[0] == 200
    finally:
        if pg:
            models.Base.metadata.drop_all(engine)
            engine.dispose()


def test_a_run_report_does_not_make_a_second_equal_task_active(env, monkeypatch):  # noqa: F811
    _seed(env[0], monkeypatch)
    with Session(env[0]) as db:
        for key, status in (("TASK-0001", enums.TaskStatus.REVIEW), ("TASK-0002", enums.TaskStatus.BACKLOG)):
            db.add(models.Task(key=key, title="t", success_criteria="x", dedupe_key="desk:x", status=status))
        db.commit()
    code, answer = _call("/tasks/TASK-0002/run-report", {
        "herdr_state": {"state": "blocked", "workflow": {"name": "w"}, "created_at": "2026-10-20T10:00:00Z"},
        "reported_by": "herdr", "changed_files": []})
    assert code == 409 and answer["detail"].startswith("TASK-0002 has the same request as TASK-0001, which is still active"), answer
    with Session(env[0]) as db:
        assert db.query(models.AgentRun).count() == 0
        assert db.scalar(select(models.Task.status).where(models.Task.key == "TASK-0002")) == enums.TaskStatus.BACKLOG
