"""POST /tasks/{key}/status closes a task only when nothing of it is unfinished (app/task_closing.py)."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import cloudflare_access, control, enums, main, models, stage_c, stage_c_merge_grant, stage_c_worker

HOST, S = "desk.example.invalid", enums.TaskStatus
PR = "https://github.com/seerxo/acthelm/pull/7"
CLOSING = ("DONE", "CANCELLED", "FAILED")
HEADERS = {"Cf-Access-Jwt-Assertion": "founder"}


@pytest.fixture
def engine(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    monkeypatch.setenv("CF_ACCESS_DESK_HOST", HOST)
    monkeypatch.setenv("API_AUTH_MODE", "enforce")

    async def identity(token, **kw):
        return "founder@example.invalid" if token == "founder" else None
    monkeypatch.setattr(cloudflare_access, "verify_founder_identity", identity)

    def get_db():
        with Session(engine) as s:
            yield s
    main.app.dependency_overrides[main.get_db] = get_db
    yield engine
    main.app.dependency_overrides.clear()


def code(stage, *past, pr=PR):
    rows = [{"stage": s, "evidence": {"pr": pr, "commit": "a" * 40} if s == "PR_OPEN" else {}} for s in (*past, stage)]
    return {"write": True, "stage_c": {"paths": ["a.py"]}, "improvement": {"stage": stage, "history": rows}}


def client():
    return TestClient(main.app, base_url=f"https://{HOST}", client=("172.18.0.5", 50000))


def post(to, **over):
    body = {"status": to, **({"evidence": "seen"} if to == "DONE" else {}), **over}
    return client().post("/tasks/TASK-0001/status", json=body, headers=HEADERS)


def seed(engine, *, status=S.REVIEW, context=None, error=None, run=None, state=()):
    with Session(engine) as s:
        for t in (models.AuditLog, models.AgentRun, models.ControlState, models.Task):
            s.query(t).delete()
        task = models.Task(key="TASK-0001", title="t", success_criteria="s", status=status, context=context, error=error)
        s.add(task); s.flush()
        if run:
            agent = s.scalar(select(models.Agent)) or models.Agent(key="developer", role="r")
            s.add(agent); s.flush()
            s.add(models.AgentRun(agent_id=agent.id, task_id=task.id, status=run[0], provider=run[1]))
        for key, value in state:
            s.add(models.ControlState(key=key, value=value, updated_by="test"))
        s.commit()


def close(engine, to="CANCELLED", every_refusal=True, **task):
    """What the detail says, after proving that the route does exactly that: "hold", "confirm" or "free"."""
    seed(engine, **task)
    said = client().get("/tasks/TASK-0001", headers=HEADERS).json()["close_check"]
    hold, confirm = said["hold"], said["confirm"]
    full = {"acknowledged": confirm, "reason": "checked by hand"}
    refused = [full] if hold else [{}, {"reason": "r"}, {"acknowledged": confirm}, {**full, "reason": " "}, {**full, "acknowledged": confirm[1:]},
                                   {**full, "acknowledged": [*confirm, "more"]}] if confirm else [{**full, "acknowledged": ["gone"]}]
    for body in refused if every_refusal else refused[:1]:
        r = post(to, **body)
        assert r.status_code == 409 and (not hold or hold in r.json()["detail"]), (body, r.text)
    with Session(engine) as s:
        assert s.scalar(select(models.Task.status)) == task.get("status", S.REVIEW) and not s.scalars(select(models.AuditLog)).all()
    if hold:
        return "hold"
    r = post(to, **(full if confirm else {}))
    assert r.status_code == 200, r.text
    with Session(engine) as s:
        [row] = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "task.status"))
        assert s.scalar(select(models.Task.status)) == S(to) and (row.after.get("acknowledged") or []) == confirm
        assert not confirm or row.reason == "checked by hand"
    return "confirm" if confirm else "free"


def later(minutes=30):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def grant(**attempt):
    return ((stage_c_merge_grant.KEY_PREFIX + "TASK-0001", {"task_key": "TASK-0001", "attempt": attempt}),)


def pilot(**over):
    return ((control.PILOT_AUTHORIZATION, {"task_key": "TASK-0001", "expires_at": later(), **over}),)


def lease(**over):
    return ((stage_c.lease_key(stage_c_worker.REPOSITORY), {"token": 1, "holder": "stage-c-runner:TASK-0001", "expires_at": later(), **over}),)


STARTED, OPEN = enums.AgentRunStatus.STARTED, dict(state="UNRESOLVED")
HOLD = {
    "run": dict(run=(STARTED, "claude")),
    "merge in flight": dict(state=grant(state="IN_FLIGHT")),
    "merge unresolved": dict(state=grant(**OPEN, retired_at="x", pr_state="open")),
    "merged on GitHub, not handed over": dict(state=grant(**OPEN, retired_at="x", pr_state="closed", merged_on_github=True)),
    "authorized": dict(state=pilot()),
    "leased": dict(state=lease()),
}
CONFIRM = {
    "outside run": dict(run=(STARTED, "herdr")),
    "film stopped": dict(context={"film_state": "stopped"}),
    "film drawing": dict(status=S.IN_PROGRESS, context={"film_state": "finished"}, run=(STARTED, "film-runner")),
    "merge not recorded": dict(error="Merge not recorded: merged while the task was stopped"),
    "pr failed": dict(error="PR_FAILED: read-only verification exhausted"),
    "job": dict(error="STAGE_C_JOB_UNFINISHED: the job directory holds an unfinished launcher request"),
    "start unknown": dict(error="LEASE_LOST"),
    "merge handed over": dict(state=grant(state="MERGED_UNRECORDED")),
    "attempt unreadable": dict(state=((stage_c_merge_grant.KEY_PREFIX + "TASK-0001", {"attempt": "x"}),)),
    "grant unreadable": dict(state=((stage_c_merge_grant.KEY_PREFIX + "TASK-0001", ["x"]),)),
    "authorization unreadable": dict(state=pilot(expires_at="soon")),
    "lease unreadable": dict(state=lease(expires_at="soon")),
}
SETTLED = {
    "measured": dict(context=code("MEASURED", "PR_OPEN", "MERGED")),
    "abandoned": dict(context=code("ABANDONED", "PR_OPEN")),
    "never published": dict(context=code("IMPLEMENTING")),
    "pr closed": dict(context=code("CI", "PR_OPEN"), error="PR closed without merge; the founder decides"),
}


@pytest.mark.parametrize("settled", SETTLED)
def test_an_unfinished_sign_is_never_hidden_by_a_settled_one(engine, settled):
    for to in CLOSING:
        assert close(engine, to, **SETTLED[settled]) == "free"
        for kind, cases in (("hold", HOLD), ("confirm", CONFIRM)):
            for name, case in cases.items():
                assert close(engine, to, to == "DONE", **{**SETTLED[settled], **case}) == kind, (name, to)


def test_what_is_over_does_not_hold_a_task(engine):
    for state in (grant(state="MERGED"), grant(state="NOT_MERGED", no_call=True), grant(**OPEN, retired_at="x", pr_state="closed"),
                  pilot(consumed_at="x"), pilot(task_key="TASK-0002"), pilot(expires_at=later(-1)),
                  lease(expires_at=later(-1)), lease(holder="stage-c-runner:TASK-0002"), lease(holder=None)):
        assert close(engine, state=state, **SETTLED["abandoned"]) == "free", state


def test_a_pull_request_holds_only_while_the_worker_follows_it(engine, monkeypatch):
    refused = []
    monkeypatch.setattr(stage_c_worker, "admission", lambda db, task: refused and "stage_c_project_not_active")
    other = "https://github.com/seerxo/old/pull/7"
    for stage in ("PR_OPEN", "CI", "READY_TO_MERGE", "IMPLEMENTING"):                      # IMPLEMENTING: a CI repair
        past = () if stage == "PR_OPEN" else ("PR_OPEN",)
        for status, expected in ((S.READY, "hold"), (S.BLOCKED, "hold"), (S.REVIEW, "confirm" if stage == "IMPLEMENTING" else "hold"),
                                 (S.BACKLOG, "confirm"), (S.FAILED, "confirm"), (S.WAITING_EXTERNAL, "confirm")):
            assert close(engine, status=status, context=code(stage, *past)) == expected, (stage, status)
            assert close(engine, status=status, context=code(stage, *past, pr=other)) == "confirm", (stage, status)
    refused.append(1)
    assert close(engine, context=code("CI", "PR_OPEN")) == "confirm"


# Every reading but the short list of holds can be closed: no state is a dead end.
@pytest.mark.parametrize("status", [s for s in S if s not in (S.DONE, S.CANCELLED)])
def test_no_state_is_a_dead_end(engine, status):
    contexts = [None, ["x"], {"write": True}, {"improvement": []}, {"improvement": {"stage": "MEASURED"}}, code("CI"), code("PR_OPEN", pr=None)]
    contexts += [code(stage, "PR_OPEN") for stage in ("IMPLEMENTING", "MERGED", "VERIFYING", "MEASURED", "ABANDONED")]
    for context in contexts:
        for error in (None, "main CI failed on merge commit abc1234: a regression on main", "Merge not recorded: x", "PR closed without merge"):
            got = close(engine, every_refusal=False, status=status, context=context, error=error)
            followed = status == S.READY or status == S.BLOCKED and not (error or "").startswith("PR closed")
            again = context in [code(s, "PR_OPEN") for s in ("MEASURED", "ABANDONED")] and status == S.READY    # the worker reads any READY one
            repair = (context == code("IMPLEMENTING", "PR_OPEN") and followed or again) and not (error or "").startswith("Merge not")
            assert (got == "hold") == repair, (status, context, error)


def test_an_attempt_that_never_reported_its_end_does_not_hold_for_ever(engine):
    for context in (None, code("IMPLEMENTING")):
        assert close(engine, status=S.IN_PROGRESS, context=context) == "free"               # no run: a claim starts none after this
        assert close(engine, status=S.IN_PROGRESS, context=context, run=(STARTED, "herdr")) == "confirm"
        assert close(engine, status=S.IN_PROGRESS, context=context, run=(STARTED, "claude")) == ("hold" if context else "confirm")


def test_work_without_code_is_never_held_and_an_open_run_is_named(engine):
    assert close(engine, status=S.IN_PROGRESS) == "free"                       # a claim whose worker died
    assert close(engine, error="old failure") == "free"
    assert close(engine, status=S.IN_PROGRESS, run=(STARTED, "codex")) == "confirm"
    assert close(engine, run=(enums.AgentRunStatus.FAILED, "codex")) == "free"


def test_the_rule_reads_after_the_lock_is_taken(engine, monkeypatch):
    """A run that starts while the request waits for the row is seen, also when the request acknowledges what it read before."""
    real, provider = Session.refresh, []

    def refresh(self, obj, *a, with_for_update=None, **k):
        if with_for_update and isinstance(obj, models.Task) and provider:
            agent = self.scalar(select(models.Agent)) or models.Agent(key="late", role="r"); self.add(agent); self.flush()
            self.add(models.AgentRun(agent_id=agent.id, task_id=obj.id, status=STARTED, provider=provider.pop())); self.commit()
        return real(self, obj, *a, with_for_update=with_for_update, **k)
    monkeypatch.setattr(Session, "refresh", refresh)
    for late in ("claude", "herdr"):
        seed(engine, context=code("ABANDONED", "PR_OPEN"), error="LEASE_LOST")
        seen = client().get("/tasks/TASK-0001", headers=HEADERS).json()["close_check"]["confirm"]
        provider.append(late)
        assert post("DONE", acknowledged=seen, reason="checked").status_code == 409


def test_only_the_founder_acknowledges_and_only_when_closing(engine):
    seed(engine, context=code("ABANDONED", "PR_OPEN"), error="LEASE_LOST")
    said = client().get("/tasks/TASK-0001", headers=HEADERS).json()["close_check"]["confirm"]
    body = {"status": "CANCELLED", "acknowledged": said, "reason": "r"}
    assert client().post("/tasks/TASK-0001/status", json=body).status_code in (401, 403)
    assert post("BLOCKED", acknowledged=said, reason="r").status_code == 422
