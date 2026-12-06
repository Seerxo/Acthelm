"""C3 Desk surface: founder-only plan request / view, the worker-tick wiring and founder-only READY for planned
subtasks. Release is the production handoff (tests/test_acceptance_9.py on the integration branch)."""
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


def test_invalid_scope_does_not_expose_exception_details(
    engine, monkeypatch
):
    def refused(paths):
        raise planner.PlanRefused("internal-test-marker")

    monkeypatch.setattr(planner, "parse_scope", refused)

    r = founder().post(
        "/tasks/TASK-0500/plan",
        json={"paths": ["app/"]},
        headers=H,
    )

    assert r.status_code == 422
    assert "internal-test-marker" not in r.text
    assert r.json()["detail"] == "scope_invalid: invalid planning paths"
    assert count(engine, models.AuditLog) == 0


def test_provider_exception_diagnostics_are_not_exposed(engine, monkeypatch):
    diagnostic = "INTERNAL_DIAGNOSTIC_MARKER /srv/private/provider.py"

    def broken_reasoner(*args, **kwargs):
        raise RuntimeError(diagnostic)

    monkeypatch.setattr(planner_api, "_reasoner", lambda: broken_reasoner)

    client = founder()
    response = client.post(
        "/tasks/TASK-0500/plan",
        json={"paths": SCOPE},
        headers=H,
    )

    assert response.status_code == 200
    assert response.json()["state"] == "RETRY"
    assert response.json()["failures"] == 1
    assert response.json()["reason"] == "provider_error: provider unavailable"
    assert diagnostic not in response.text

    read = client.get("/tasks/TASK-0500/plan", headers=H)
    assert read.status_code == 200
    assert diagnostic not in read.text

    with Session(engine) as db:
        task = db.scalar(select(models.Task).where(models.Task.key == "TASK-0500"))
        assert diagnostic not in str(task.context)
        for row in db.scalars(select(models.AuditLog)):
            assert diagnostic not in str(row.reason)
