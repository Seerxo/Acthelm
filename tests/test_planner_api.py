"""C3 Desk surface: founder-only plan request / view / subtask release, the worker-tick wiring, founder-only READY for
planned subtasks, and the end-to-end objective -> plan -> ordered BACKLOG -> released one by one."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import approval_identity as ai, cloudflare_access, control, enums, main, models, planner, planner_api, stage_c_worker, worker
from tests.test_planner import Fake, plan3
from tests.test_worker import SPECS, FakeProvider

SHA, ADMIN, DESK = "a" * 40, "b" * 40, "d" * 40
DESK_HOST, FOUNDER = "desk.example.invalid", "founder@example.invalid"
FID = f"founder:access:{FOUNDER}"
SCOPE = ["app/", "tests/", "docs/notes.md"]
T = enums.TaskStatus
H = {"Cf-Access-Jwt-Assertion": "founder"}


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(eng)
    with Session(eng) as db:
        for key in ("developer", "research", "ceo", "supervisor"):
            db.add(models.Agent(key=key, role=key, enabled=True))
        db.add(models.Task(key="TASK-0500", title="objective", objective="Split the C3 change", success_criteria="plan exists",
                           status=T.BACKLOG, risk_level=enums.RiskLevel.LOW, context={"scope": "acthelm"}))
        db.commit()
    for k, v in {"COMPANY_API_TOKEN_ADMIN": ADMIN, "COMPANY_API_TOKEN_DESK": DESK, "CF_ACCESS_DESK_HOST": DESK_HOST,
                 "API_AUTH_MODE": "enforce", "COMPANY_OS_GIT_SHA": SHA}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("REASONER_URL", raising=False)

    async def identity(token, **kw):
        return FOUNDER if token == "founder" else None
    monkeypatch.setattr(cloudflare_access, "verify_founder_identity", identity)
    # The Stage C host conditions are other modules' tests; the grant, flag state and ordering are real here.
    monkeypatch.setattr(worker, "worker_state", lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {"code_write_flag": True}})
    monkeypatch.setattr(stage_c_worker, "admission", lambda db, task: None)
    monkeypatch.setattr(stage_c_worker, "host_ready", lambda db: None)

    def get_db():
        with Session(eng) as s:
            yield s
    main.app.dependency_overrides[main.get_db] = get_db
    yield eng
    main.app.dependency_overrides.clear()


def founder():
    return TestClient(main.app, base_url=f"https://{DESK_HOST}", client=("172.18.0.5", 50000))


def other(kind):
    host = {"admin": "172.18.0.5", "desk": "172.18.0.5", "operator": "127.0.0.1", "host": "10.0.6.1", "anon": "172.18.0.5"}[kind]
    headers = {"admin": {"authorization": f"Bearer {ADMIN}"}, "desk": {"authorization": f"Bearer {DESK}"}}.get(kind, {})
    return TestClient(main.app, base_url="http://testserver", client=(host, 50000)), headers


NON_FOUNDERS = ["admin", "desk", "operator", "anon"]


def plan(engine, monkeypatch, fake=None, paths=SCOPE):
    fake = fake or Fake(plan3())
    monkeypatch.setattr(planner_api, "_reasoner", lambda: fake)
    r = founder().post("/tasks/TASK-0500/plan", json={"paths": paths}, headers=H)
    assert r.status_code == 200, r.text
    return r.json(), fake


def count(engine, model, *where):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def grants(engine):
    return count(engine, models.AuditLog, models.AuditLog.action == "stage-c.authorization.issue")


# ------------------------------------------------------------------ plan API

@pytest.mark.parametrize("kind", NON_FOUNDERS)
def test_only_the_founder_can_request_a_plan(engine, monkeypatch, kind):
    fake = Fake(plan3())
    monkeypatch.setattr(planner_api, "_reasoner", lambda: fake)
    c, h = other(kind)
    assert c.post("/tasks/TASK-0500/plan", json={"paths": SCOPE}, headers=h).status_code in (401, 403)
    assert fake.calls == 0 and count(engine, models.Task) == 1


@pytest.mark.parametrize("paths", [[], ["/etc/passwd"], ["../x"], [".env"], ["app/*"], "app/", ["app/a.py", "APP/a.py"]])
def test_bad_scope_is_422_and_changes_nothing(engine, monkeypatch, paths):
    fake = Fake(plan3())
    monkeypatch.setattr(planner_api, "_reasoner", lambda: fake)
    assert founder().post("/tasks/TASK-0500/plan", json={"paths": paths}, headers=H).status_code == 422
    assert fake.calls == 0 and count(engine, models.AuditLog) == 0


def test_plan_view_shape_and_idempotence(engine, monkeypatch):
    v, fake = plan(engine, monkeypatch)
    assert v["schema"] == "plan.v1" and v["state"] == "PLANNED" and v["outcome"] == "PLANNED" and v["scope"] == SCOPE
    a, b, c = v["subtasks"]
    assert set(a) == {"key", "ref", "index", "title", "objective", "success_criteria", "status", "paths", "depends_on",
                      "blocked_by", "releasable", "released"}
    assert (a["releasable"], b["releasable"]) == (True, False) and b["depends_on"] == [a["key"]] and c["blocked_by"] == [a["key"], b["key"]]
    assert a["status"] == "BACKLOG" and a["paths"] == ["app/a.py"] and a["released"] is False
    again = founder().post("/tasks/TASK-0500/plan", json={"paths": SCOPE}, headers=H).json()
    assert fake.calls == 1 and again["subtasks"] == v["subtasks"] and count(engine, models.Task) == 4
    assert founder().post("/tasks/TASK-0500/plan", json={"paths": ["app/"]}, headers=H).status_code == 409
    got = TestClient(main.app, base_url="http://testserver", client=("172.18.0.5", 50000)).get(
        "/tasks/TASK-0500/plan", headers={"authorization": f"Bearer {DESK}"})
    assert got.status_code == 200 and got.json()["subtasks"] == v["subtasks"] and got.json()["outcome"] is None


def test_without_a_reachable_reasoner_the_request_is_recorded_only(engine):
    r = founder().post("/tasks/TASK-0500/plan", json={"paths": SCOPE}, headers=H).json()
    assert r["state"] == "REQUESTED" and r["outcome"] == "no_reasoner" and r["subtasks"] == []


def test_view_of_an_unplanned_task_and_unknown_task(engine):
    c = founder()
    assert c.get("/tasks/TASK-0500/plan", headers=H).json()["state"] == "NONE"
    assert c.get("/tasks/TASK-9999/plan", headers=H).status_code == 404


def test_a_refused_plan_is_visible_in_the_view(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch, Fake({"subtasks": [{"x": 1}]}))
    assert v["state"] == "RETRY" and v["failures"] == 1 and v["reason"].startswith("plan_refused: malformed_plan") and v["subtasks"] == []


# ------------------------------------------------------------------ tick

def _two_parents(engine):
    with Session(engine) as db:
        db.add(models.Task(key="TASK-0501", title="o2", objective="second", success_criteria="plan exists", status=T.BACKLOG,
                           risk_level=enums.RiskLevel.LOW, context={"plan_request": {"paths": SCOPE}}))
        t = db.scalar(select(models.Task).where(models.Task.key == "TASK-0500"))
        t.context = {**t.context, "plan_request": {"paths": SCOPE}}
        db.commit()


def test_tick_flag_off_makes_no_model_call(engine, monkeypatch):
    _two_parents(engine)
    monkeypatch.delenv("RECONCILER_AUTONOMOUS_PLANNING", raising=False)
    prov = FakeProvider("claude", [plan3()])
    with Session(engine) as db:
        worker.run_once(db, {"claude": prov}, SPECS)
        assert planner.tick(db, {"claude": prov}) is None and "planner" not in db.get(models.ControlState, worker.WORKER_KEY).value
    assert prov.calls == 0 and count(engine, models.Task) == 2


def test_tick_paused_makes_no_model_call(engine, monkeypatch):
    _two_parents(engine)
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    prov = FakeProvider("claude", [plan3()])
    with Session(engine) as db:
        db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="t"))
        db.commit()
        assert worker.run_once(db, {"claude": prov}, SPECS)["paused"] is True
    assert prov.calls == 0 and count(engine, models.Task) == 2


def test_tick_flag_on_plans_one_per_sweep_and_records_a_heartbeat(engine, monkeypatch):
    _two_parents(engine)
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    prov = FakeProvider("claude", [plan3(), plan3()])
    with Session(engine) as db:
        worker.run_once(db, {"claude": prov}, SPECS)
        hb = db.get(models.ControlState, worker.WORKER_KEY).value
    assert prov.calls == 1 and count(engine, models.Task, models.Task.created_by == planner.ACTOR) == 3
    assert hb["planner"] == {"ran": True, "plans": [{"task": "TASK-0500", "state": "PLANNED"}]}
    with Session(engine) as db:
        worker.run_once(db, {"claude": prov}, SPECS)
    assert prov.calls == 2 and count(engine, models.Task, models.Task.created_by == planner.ACTOR) == 6   # next sweep, next plan


def test_tick_without_a_usable_provider_is_not_a_model_call(engine, monkeypatch):
    _two_parents(engine)
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    from app.providers import Health
    prov = FakeProvider("claude", [plan3()], health=Health.QUOTA_EXHAUSTED)
    with Session(engine) as db:
        worker.run_once(db, {"claude": prov}, SPECS)
        assert db.get(models.ControlState, worker.WORKER_KEY).value["planner"] == {"ran": False, "why": "no_provider"}
    assert prov.calls == 0


# ------------------------------------------------------------------ founder-only READY for planned subtasks

def key_of(v, i):
    return v["subtasks"][i]["key"]


@pytest.mark.parametrize("kind", ["admin", "operator"])
def test_operator_and_admin_cannot_make_a_planned_subtask_ready(engine, monkeypatch, kind):
    v, _ = plan(engine, monkeypatch)
    c, h = other(kind)
    r = c.post(f"/tasks/{key_of(v, 0)}/status", json={"status": "READY", "actor": "x", "reason": "x"}, headers=h)
    assert r.status_code == 403 and "founder" in r.json()["detail"]
    with Session(engine) as db:
        assert db.scalar(select(models.Task.status).where(models.Task.key == key_of(v, 0))) == T.BACKLOG


def test_operator_run_report_never_requeues_a_planned_subtask(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    k = key_of(v, 0)
    with Session(engine) as db:
        t = db.scalar(select(models.Task).where(models.Task.key == k))
        t.status = T.IN_PROGRESS
        db.commit()
    c, _h = other("operator")
    r = c.post(f"/tasks/{k}/run-report", json={"herdr_state": {"state": "cancelled", "workflow": {"name": "w"},
               "created_at": "2026-10-20T10:00:00Z"}, "reported_by": "herdr", "changed_files": []})
    assert r.status_code == 201, r.text
    with Session(engine) as db:
        assert db.scalar(select(models.Task.status).where(models.Task.key == k)) == T.IN_PROGRESS
        row = db.scalar(select(models.AuditLog).where(models.AuditLog.entity_key == k, models.AuditLog.action == "task.run-report"))
        assert "founder" in row.after["requeue_refused"]


def test_the_founder_is_not_blocked_by_the_founder_only_rule(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    r = founder().post(f"/tasks/{key_of(v, 1)}/status", json={"status": "READY", "actor": "x", "reason": "x"}, headers=H)
    assert r.status_code == 409 and "not DONE" in r.json()["detail"]      # past the 403, stopped by the ordering gate


def test_dependency_wait_release_skips_planned_subtasks(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    with Session(engine) as db:
        for t in db.scalars(select(models.Task).where(models.Task.created_by == planner.ACTOR)):
            t.context = {**t.context, "release_on_dependencies": True}
        a = db.scalar(select(models.Task).where(models.Task.key == key_of(v, 0)))
        a.status = T.DONE
        db.commit()
        assert worker.release_dependency_waits(db) == []


def test_founder_only_refusal_helper():
    t = models.Task(context={"planner": {"ref": "a"}})
    assert planner.founder_only_refusal(t, ai.founder(FOUNDER)) is None
    for who in (ai.from_caller("host"), ai.from_caller("local"), ai.ANONYMOUS):
        assert planner.founder_only_refusal(t, who)
    assert planner.founder_only_refusal(models.Task(context={}), ai.from_caller("host")) is None


# ------------------------------------------------------------------ release

def release(k, c=None, headers=H):
    return (c or founder()).post(f"/tasks/{k}/release-plan-subtask", headers=headers)


def snapshot(engine, k):
    with Session(engine) as db:
        t = db.scalar(select(models.Task).where(models.Task.key == k))
        return t.status, t.context.get("autonomous"), t.approval_required, db.get(models.ControlState, control.PILOT_AUTHORIZATION)


@pytest.mark.parametrize("kind", NON_FOUNDERS + ["host"])
def test_release_is_founder_only(engine, monkeypatch, kind):
    v, _ = plan(engine, monkeypatch)
    c, h = other(kind)
    assert release(key_of(v, 0), c, h).status_code in (401, 403)
    assert snapshot(engine, key_of(v, 0)) == (T.BACKLOG, False, False, None) and grants(engine) == 0


def test_release_refused_while_dependencies_are_not_done(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    r = release(key_of(v, 1))
    assert r.status_code == 409 and key_of(v, 0) in r.json()["detail"]
    assert snapshot(engine, key_of(v, 1)) == (T.BACKLOG, False, False, None) and grants(engine) == 0


def test_release_refuses_a_task_that_is_not_a_planned_subtask(engine):
    r = release("TASK-0500")
    assert r.status_code == 422 and "not a planned subtask" in r.json()["detail"] and grants(engine) == 0
    assert release("TASK-9999").status_code == 404


def test_release_paths_outside_the_founder_scope_are_refused_without_a_grant(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    with Session(engine) as db:      # the scope was narrowed after planning (or the paths were edited)
        p = db.scalar(select(models.Task).where(models.Task.key == "TASK-0500"))
        p.context = {**p.context, "plan_request": {"paths": ["docs/notes.md"]}}
        db.commit()
    r = release(key_of(v, 0))
    assert r.status_code == 422 and "outside the allowed scope" in r.json()["detail"]
    assert snapshot(engine, key_of(v, 0)) == (T.BACKLOG, False, False, None) and grants(engine) == 0


def test_release_refuses_an_edited_secret_path(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    with Session(engine) as db:
        t = db.scalar(select(models.Task).where(models.Task.key == key_of(v, 0)))
        t.context = {**t.context, "stage_c": {"paths": ["app/api_token.py"]}}
        db.commit()
    r = release(key_of(v, 0))
    assert r.status_code == 422 and "secret path" in r.json()["detail"] and grants(engine) == 0


def test_a_refused_ready_rolls_back_the_grant_and_the_flip(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    monkeypatch.setattr(stage_c_worker, "host_ready", lambda db: "stage_c_host_not_accepted")
    r = release(key_of(v, 0))
    assert r.status_code == 409 and "stage_c_host_not_accepted" in r.json()["detail"]
    assert snapshot(engine, key_of(v, 0)) == (T.BACKLOG, False, False, None)
    assert grants(engine) == 1 and count(engine, models.AuditLog, models.AuditLog.action == "stage-c.authorization.revoke") == 1


def test_sha_mismatch_refuses_before_any_grant(engine, monkeypatch):
    v, _ = plan(engine, monkeypatch)
    monkeypatch.setattr(worker, "worker_state", lambda db: {"runtime": {"git_sha": "c" * 40}})
    assert release(key_of(v, 0)).status_code == 409 and grants(engine) == 0


def test_end_to_end_objective_to_ordered_releases(engine, monkeypatch):
    v, fake = plan(engine, monkeypatch)
    k1, k2, k3 = (s["key"] for s in v["subtasks"])
    assert [s["status"] for s in v["subtasks"]] == ["BACKLOG"] * 3 and count(engine, models.AgentRun) == 0
    assert grants(engine) == 0
    # 2 is refused until 1 is DONE
    assert release(k2).status_code == 409
    # founder releases 1: grant + READY, exactly one grant
    r = release(k1)
    assert r.status_code == 200 and r.json()["status"] == "READY" and r.json()["grant"]["task_key"] == k1
    assert r.json()["grant"]["issued_by"] == FID
    assert snapshot(engine, k1)[:3] == (T.READY, True, False) and grants(engine) == 1
    assert release(k1).status_code == 409 and grants(engine) == 1                 # idempotent: no second grant
    assert founder().get("/tasks/TASK-0500/plan", headers=H).json()["subtasks"][0]["released"] is True
    # 2 still refused while 1 is READY (not DONE)
    assert release(k2).status_code == 409 and grants(engine) == 1
    with Session(engine) as db:
        db.scalar(select(models.Task).where(models.Task.key == k1)).status = T.DONE
        db.commit()
    # 1's grant is still pending (never consumed): a second grant must not silently replace it
    assert release(k2).status_code == 409 and "still pending" in release(k2).json()["detail"] and grants(engine) == 1
    with Session(engine) as db:                                                    # the worker consumed it
        row = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
        row.value = {**row.value, "consumed_at": "2026-12-03T00:00:00+00:00"}
        db.commit()
    assert release(k3).status_code == 409                                         # 3 still waits for 2
    r2 = release(k2)
    assert r2.status_code == 200 and r2.json()["grant"]["task_key"] == k2 and grants(engine) == 2
    assert snapshot(engine, k2)[0] == T.READY and snapshot(engine, k3)[0] == T.BACKLOG
    assert count(engine, models.AgentRun) == 0                                     # planning and release never run a coder
