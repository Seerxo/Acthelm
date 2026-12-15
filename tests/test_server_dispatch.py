"""C9: founder-only server-side dispatch (POST /tasks/{key}/dispatch): the worker's own gate decides, nothing is granted."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import cloudflare_access, control, enums, main, models

DESK_HOST, FOUNDER = "desk.example.invalid", "founder@example.invalid"
ADMIN, DESK = "a" * 40, "d" * 40
H = {"Cf-Access-Jwt-Assertion": "founder"}


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(eng)
    with Session(eng) as db:
        for key in ("research", "ceo", "developer", "supervisor"):
            db.add(models.Agent(key=key, role=key, enabled=True))
        db.commit()
    for k, v in {"COMPANY_API_TOKEN_ADMIN": ADMIN, "COMPANY_API_TOKEN_DESK": DESK, "CF_ACCESS_DESK_HOST": DESK_HOST,
                 "API_AUTH_MODE": "enforce"}.items():
        monkeypatch.setenv(k, v)

    async def identity(token, **kw):
        return FOUNDER if token == "founder" else None
    monkeypatch.setattr(cloudflare_access, "verify_founder_identity", identity)

    def get_db():
        with Session(eng) as s:
            yield s
    main.app.dependency_overrides[main.get_db] = get_db
    yield eng
    main.app.dependency_overrides.clear()


def task(engine, key="TASK-0100", **over):
    with Session(engine) as db:
        agent = db.scalar(select(models.Agent).where(models.Agent.key == over.pop("agent", "research")))
        t = models.Task(key=key, title="probe", objective="Answer the question", success_criteria="a written answer exists",
                        status=enums.TaskStatus.READY, priority=enums.Priority.P3, risk_level=enums.RiskLevel.LOW,
                        assigned_agent_id=agent.id, context={"autonomous": True, "scope": "company-os"})
        for k, v in over.items():
            setattr(t, k, v)
        db.add(t)
        db.commit()


def founder():
    return TestClient(main.app, base_url=f"https://{DESK_HOST}", client=("172.18.0.5", 50000))


def audits(engine, action="task.dispatch"):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.action == action))


def test_founder_dispatches_eligible_task(engine):
    task(engine)
    r = founder().post("/tasks/TASK-0100/dispatch", headers=H)
    assert r.status_code == 200 and r.json() == {
        "task": "TASK-0100", "eligible": True, "started": False, "executor": "company-worker", "next_command": None,
        "runs": "when the worker picks it: one task per tick in priority order, if it is still eligible then"}
    assert audits(engine) == 1


def test_paused_dispatch_refused(engine):
    task(engine)
    with Session(engine) as db:
        db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="t"))
        db.commit()
    r = founder().post("/tasks/TASK-0100/dispatch", headers=H)
    assert r.status_code == 409 and r.json()["detail"] == "agents_paused" and audits(engine) == 0


@pytest.mark.parametrize("who", ["admin", "desk", "operator", "anon"])
def test_only_founder_can_dispatch(engine, who):
    task(engine)
    host = "127.0.0.1" if who == "operator" else "172.18.0.5"
    headers = {"admin": {"authorization": f"Bearer {ADMIN}"}, "desk": {"authorization": f"Bearer {DESK}"}}.get(who, {})
    c = TestClient(main.app, base_url="http://testserver", client=(host, 50000))
    assert c.post("/tasks/TASK-0100/dispatch", headers=headers).status_code in (401, 403)
    assert audits(engine) == 0


@pytest.mark.parametrize("over,reason", [
    ({"status": enums.TaskStatus.BACKLOG}, "task_not_ready"),
    ({"risk_level": enums.RiskLevel.HIGH}, None), ({"approval_required": True}, None), ({"retry_count": 3}, "attempts_exhausted")])
def test_ineligible_refused_nothing_granted(engine, over, reason):
    task(engine, **over)
    r = founder().post("/tasks/TASK-0100/dispatch", headers=H)
    assert r.status_code == 409 and (reason is None or r.json()["detail"] == reason)
    assert audits(engine) == 0


def test_dispatch_never_grants_autonomy(engine):
    task(engine)
    with Session(engine) as db:
        t = db.scalar(select(models.Task))
        t.context = {**t.context, "autonomous": False}
        db.commit()
    r = founder().post("/tasks/TASK-0100/dispatch", headers=H)
    assert r.status_code == 409 and r.json()["detail"] == "not_opted_in"
    with Session(engine) as db:
        assert db.scalar(select(models.Task)).context["autonomous"] is False


def test_stage_c_auth_needed_not_by_dispatch(engine):
    task(engine, agent="developer", context={"autonomous": True, "write": True, "stage_c": {"paths": ["app/goals.py"]}})
    r = founder().post("/tasks/TASK-0100/dispatch", headers=H)
    assert r.status_code == 409
    with Session(engine) as db:
        assert db.get(models.ControlState, "stage-c-pilot-authorization") is None


def test_unknown_task_404(engine):
    assert founder().post("/tasks/TASK-9999/dispatch", headers=H).status_code == 404
