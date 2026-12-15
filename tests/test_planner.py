"""C3 planner: a founder objective -> ordered BACKLOG Stage C subtasks. The model proposes; validation decides."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import control, enums, models, planner, worker
from app.providers import Health, ProviderResult
from tests.test_worker import _db, _task

SCOPE = ["app/", "tests/", "docs/notes.md"]


def sub(ref, deps=(), paths=("app/a.py",), **over):
    return {"ref": ref, "title": f"Step {ref}", "objective": f"Do step {ref} of the change",
            "success_criteria": f"Tests for {ref} pass with recorded output", "write_paths": list(paths),
            "depends_on": list(deps), **over}


def plan3():
    return {"subtasks": [sub("a"), sub("b", ["a"], ["app/b.py"]), sub("c", ["a", "b"], ["tests/test_c.py"])]}


def refused(raw, scope=SCOPE):
    with pytest.raises(planner.PlanRefused) as e:
        planner.validate_plan(raw, scope)
    return str(e.value)


# ------------------------------------------------------------------ validator

def test_valid_plan_passes():
    assert [s.ref for s in planner.validate_plan(plan3(), SCOPE)] == ["a", "b", "c"]


def test_cycle_reported_cycle():
    assert refused({"subtasks": [sub("a", ["b"]), sub("b", ["a"])]}).startswith("cycle:")
    assert refused({"subtasks": [sub("a", ["a"])]}).startswith("cycle:")


def test_forward_unknown_deps_refused():
    assert refused({"subtasks": [sub("a"), sub("b", ["c"]), sub("c")]}).startswith("forward_dependency:")
    assert refused({"subtasks": [sub("a", ["zzz"])]}).startswith("forward_dependency:")


@pytest.mark.parametrize("raw,prefix", [
    ({"subtasks": [sub("a"), sub("a", paths=["app/b.py"])]}, "duplicate: repeated subtask ref"),
    ({"subtasks": [sub("a"), sub("b", title="step a")]}, "duplicate: repeated subtask title"),
    ({"subtasks": [sub("a", paths=["app/a.py", "APP/A.py"])]}, "duplicate: a repeats a write path"),
    ({"subtasks": [sub("a"), sub("b", ["a", "a"])]}, "duplicate: b repeats a dependency"),
])
def test_duplicates_refused(raw, prefix):
    assert refused(raw).startswith(prefix)


@pytest.mark.parametrize("raw", [
    {"subtasks": []},
    {"subtasks": [sub(f"s{i}") for i in range(planner.MAX_SUBTASKS + 1)]},
    {"subtasks": [sub("a", title="x" * 201)]},
    {"subtasks": [sub("a", success_criteria="short")]},
    {"subtasks": [sub("a", paths=[f"app/f{i}.py" for i in range(21)])]},
    {"subtasks": [sub("a", paths=[])]},
    {"subtasks": [sub("a", objective="y" * 2001)]},
])
def test_oversize_refused(raw):
    assert refused(raw).startswith("oversize:")


def test_exactly_max_subtasks_allowed():
    raw = {"subtasks": [sub(f"s{i}", [f"s{i-1}"] if i else []) for i in range(planner.MAX_SUBTASKS)]}
    assert len(planner.validate_plan(raw, SCOPE)) == 8


@pytest.mark.parametrize("raw", [None, [], {"subtasks": "x"}, {"subtasks": [sub("a", extra=1)]},
                                 {"subtasks": [{**sub("a"), "depends_on": "a"}]}, {"x": 1}])
def test_malformed_refused(raw):
    assert refused(raw).startswith("malformed_plan")


@pytest.mark.parametrize("path,why", [
    ("../app/a.py", "parent"), ("app/../x.py", "parent"), ("/etc/passwd", "absolute"), ("~/x.py", "absolute"),
    ("C:x.py", "absolute"), ("app\\a.py", "backslash"), ("app/*.py", "glob"), ("app/{a,b}.py", "glob"),
    ("app//a.py", "parent, empty"), ("app/./a.py", "parent, empty"), ("", "empty"),
])
def test_path_escapes_refused(path, why):
    assert why in refused({"subtasks": [sub("a", paths=[path])]})


def test_path_outside_scope_refused():
    assert "outside the allowed scope" in refused({"subtasks": [sub("a", paths=["scripts/x.py"])]})


@pytest.mark.parametrize("path", ["app/api_token.py", "app/.env", "app/server.pem", "app/id_rsa", "tests/credentials.json"])
def test_secret_paths_refused(path):
    assert "secret path" in refused({"subtasks": [sub("a", paths=[path])]})


def test_secret_cannot_put_scope():
    with pytest.raises(planner.PlanRefused, match="scope_invalid.*secret"):
        planner.parse_scope(["app/", ".env"])


@pytest.mark.parametrize("path", ["app/Dockerfile", "app/deploy/run.sh", "app/docker-compose.yml", "app/.github/x.yml"])
def test_infra_paths_under_dir_scope_refused(path):
    assert "infra path not explicitly listed" in refused({"subtasks": [sub("a", paths=[path])]}, ["app/"])


def test_infra_file_listed_is_allowed():
    scope = planner.parse_scope(["app/", ".github/workflows/ci.yml"])
    assert planner.validate_plan({"subtasks": [sub("a", paths=[".github/workflows/ci.yml"])]}, scope)


def test_infra_dir_scope_refused():
    with pytest.raises(planner.PlanRefused, match="infra directory"):
        planner.parse_scope([".github/"])


@pytest.mark.parametrize("bad", [None, [], "app/", ["/abs"], ["../x"], ["app/*"], ["app/a.py", "APP/a.py"]])
def test_bad_scope_refused(bad):
    with pytest.raises(planner.PlanRefused, match="scope_invalid"):
        planner.parse_scope(bad)


def test_cred_shaped_text_refused():
    raw = {"subtasks": [sub("a", objective="use sk-ant-api03-" + "A" * 40 + " to call the API")]}
    assert refused(raw).startswith("secret_like_text")


# ------------------------------------------------------------------ integration

class Fake:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self, prompt, schema):
        self.calls += 1
        a = self.answers[min(self.calls, len(self.answers)) - 1]
        if isinstance(a, Exception):
            raise a
        return a


@pytest.fixture
def db():
    s = _db()
    yield s
    s.close()


def founder_task(db, key="TASK-0500", **ctx):
    return _task(db, key=key, status=enums.TaskStatus.BACKLOG, objective="Split the C3 change",
                 context={"scope": "acthelm", "plan_request": {"paths": SCOPE}, **ctx})


def subtasks(db):
    return list(db.scalars(select(models.Task).where(models.Task.created_by == planner.ACTOR).order_by(models.Task.id)))


def test_objective_becomes_ordered_subtasks(db):
    parent, fake = founder_task(db), Fake(plan3())
    out = planner.plan(db, parent, fake)
    assert out["state"] == "PLANNED" and len(out["created"]) == 3
    a, b, c = subtasks(db)
    for t in (a, b, c):
        assert t.status == enums.TaskStatus.BACKLOG and not t.approval_required and t.risk_level == enums.RiskLevel.LOW
        assert t.context["autonomous"] is False and t.context["depth"] == 1 and t.context["parent"] == parent.key
    assert a.context["stage_c"]["paths"] == ["app/a.py"] and c.context["planner"] == {
        "parent": parent.key, "ref": "c", "index": 3, "of": 3, "depends_on": ["a", "b"]}
    deps = {(d.task_id, d.depends_on_id) for d in db.scalars(select(models.TaskDependency))}
    assert deps == {(b.id, a.id), (c.id, a.id), (c.id, b.id)}
    db.refresh(parent)
    assert parent.status == enums.TaskStatus.BACKLOG and parent.context["planning"]["tasks"] == [a.key, b.key, c.key]


def test_planning_never_makes_grant_release(db):
    before = db.scalar(select(func.count()).select_from(models.ControlState))
    planner.plan(db, founder_task(db), Fake(plan3()))
    assert db.scalar(select(func.count()).select_from(models.AgentRun)) == 0
    assert db.scalar(select(func.count()).select_from(models.ControlState)) == before
    assert db.scalar(select(func.count()).select_from(models.Task).where(
        models.Task.status != enums.TaskStatus.BACKLOG)) == 0
    assert {r.action for r in db.scalars(select(models.AuditLog))} >= {"planner.call", "task.create", "planner.planned"}


def test_later_release_refused_until_done(db):
    planner.plan(db, founder_task(db), Fake(plan3()))
    a, b, c = subtasks(db)
    assert "not DONE: " + a.key in worker.ready_refusal(db, b)
    assert a.key in worker.ready_refusal(db, c) and b.key in worker.ready_refusal(db, c)
    a.status = enums.TaskStatus.DONE
    db.commit()
    later = worker.ready_refusal(db, b)
    assert not later or "earlier planned subtasks" not in later          # other Stage C gates may still apply
    assert "earlier planned subtasks" in worker.ready_refusal(db, c)     # b is still open


def test_ordinary_tasks_unaffected_by_planner(db):
    t = _task(db, key="TASK-0600", status=enums.TaskStatus.BACKLOG)
    assert worker.ready_refusal(db, t) is None


def test_pause_fence_stops_planning(db):
    parent, fake = founder_task(db), Fake(plan3())
    db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="t"))
    db.commit()
    assert planner.plan(db, parent, fake)["state"] == "paused"
    assert fake.calls == 0 and subtasks(db) == []


def test_autonomy_flag_gates_unattended_sweep(db, monkeypatch):
    founder_task(db)
    fake = Fake(plan3())
    monkeypatch.delenv("RECONCILER_AUTONOMOUS_PLANNING", raising=False)
    assert planner.run_pending(db, fake) == [] and fake.calls == 0
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    out = planner.run_pending(db, fake)
    assert [r["state"] for r in out] == ["PLANNED"] and fake.calls == 1
    assert planner.run_pending(db, fake) == []        # planned parents are skipped


def test_sweep_plans_most_one_parent_per_run(db, monkeypatch):
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    founder_task(db, "TASK-0500")
    founder_task(db, "TASK-0501")
    fake = Fake(plan3())
    assert len(planner.run_pending(db, fake)) == 1 and fake.calls == 1


def test_planning_idempotent(db):
    parent, fake = founder_task(db), Fake(plan3())
    planner.plan(db, parent, fake)
    assert planner.plan(db, parent, fake)["state"] == "PLANNED" and fake.calls == 1 and len(subtasks(db)) == 3


def test_invalid_plan_refused_then_terminal(db):
    parent, fake = founder_task(db), Fake({"subtasks": [sub("a", ["b"]), sub("b", ["a"])]})
    t0 = datetime(2026, 12, 3, tzinfo=timezone.utc)
    out = planner.plan(db, parent, fake, t0)
    assert out["state"] == "RETRY" and out["reason"].startswith("plan_refused: cycle") and subtasks(db) == []
    assert planner.plan(db, parent, fake, t0 + timedelta(minutes=1))["state"] == "backoff" and fake.calls == 1
    assert planner.plan(db, parent, fake, t0 + timedelta(minutes=16))["state"] == "RETRY"
    assert planner.plan(db, parent, fake, t0 + timedelta(hours=3))["state"] == "FAILED"
    assert fake.calls == 3
    assert planner.plan(db, parent, fake, t0 + timedelta(days=9))["state"] == "FAILED" and fake.calls == 3   # no infinite retry
    db.refresh(parent)
    assert parent.context["planning"]["failures"] == 3 and subtasks(db) == []
    assert db.scalar(select(models.AuditLog).where(models.AuditLog.action == "planner.failed"))


def test_provider_error_bounded_infra_redacted(db):
    parent = founder_task(db)
    fake = Fake(RuntimeError("quota exhausted token sk-ant-api03-" + "B" * 40))
    out = planner.plan(db, parent, fake)
    assert out["state"] == "RETRY" and out["reason"].startswith("provider_error")
    assert "sk-ant-api03" not in out["reason"] and subtasks(db) == []


def test_unhealthy_provider_maps_to_infra_fail(db):
    class P:
        def run(self, *a, **k):
            return ProviderResult("claude", Health.QUOTA_EXHAUSTED, error="usage limit")
    out = planner.plan(db, founder_task(db), planner.provider_reasoner(P()))
    assert out["state"] == "RETRY" and "PlannerInfraError" in out["reason"] and "QUOTA_EXHAUSTED" in out["reason"]


def test_provider_reasoner_returns_output(db):
    class P:
        def run(self, prompt, schema, **k):
            assert "properties" in schema and k["max_turns"] == 1
            return ProviderResult("claude", Health.AVAILABLE, output=plan3())
    assert planner.plan(db, founder_task(db), planner.provider_reasoner(P()))["state"] == "PLANNED"


def test_bad_scope_final_without_model_call(db):
    parent, fake = founder_task(db), Fake(plan3())
    parent.context = {**parent.context, "plan_request": {"paths": [".env"]}}
    db.commit()
    out = planner.plan(db, parent, fake)
    assert out["state"] == "FAILED" and "scope_invalid" in out["reason"] and fake.calls == 0


def test_proposed_task_cannot_planned(db):
    parent, fake = founder_task(db, depth=1), Fake(plan3())
    assert planner.plan(db, parent, fake)["state"] == "FAILED" and fake.calls == 0


def test_daily_call_budget(db):
    parent, fake = founder_task(db), Fake(plan3())
    for _ in range(planner.MAX_CALLS_PER_DAY):
        db.add(models.AuditLog(actor=planner.ACTOR, action=planner.CALL_ACTION, entity_type="task"))
    db.commit()
    assert planner.plan(db, parent, fake)["state"] == "daily_budget" and fake.calls == 0


def test_concurrent_planner_dup_writes_nothing(db):
    parent = founder_task(db)
    db.add(models.Task(key="TASK-0999", title="x", success_criteria="x", status=enums.TaskStatus.BACKLOG, dedupe_key=f"plan:{parent.key}:b",
                       priority=enums.Priority.P3, risk_level=enums.RiskLevel.LOW))
    db.commit()
    fake = Fake(plan3())
    out = planner.plan(db, parent, fake)
    assert out["state"] == "duplicate" and subtasks(db) == [] and fake.calls == 0
    db.refresh(parent)
    assert "planning" not in parent.context


# ------------------------------------------------------------------ one planner per parent

def test_second_request_is_in_progress(db):
    parent, second, inner = founder_task(db), Fake(plan3()), []

    def slow(prompt, schema):                            # a second request arrives while the first model call runs
        inner.append(planner.plan(db, parent, second)["state"])
        return plan3()
    assert planner.plan(db, parent, slow)["state"] == "PLANNED"
    assert inner == ["in_progress"] and second.calls == 0 and len(subtasks(db)) == 3
    db.refresh(parent)
    assert "claim" not in parent.context["planning"]


@pytest.mark.parametrize("late", [plan3(), RuntimeError("late")], ids=["plan", "error"])
def test_expired_claim_writes_nothing(db, late):
    parent, t0 = founder_task(db), datetime(2026, 12, 3, tzinfo=timezone.utc)

    def overdue(prompt, schema):                         # outlives its claim; another planner takes over and finishes
        assert planner.plan(db, parent, Fake(plan3()), t0 + planner.CLAIM_TTL)["state"] == "PLANNED"
        return Fake(late)(prompt, schema)
    assert planner.plan(db, parent, overdue, t0) == {"state": "superseded", "created": []}
    db.refresh(parent)
    assert parent.context["planning"]["state"] == "PLANNED" and len(subtasks(db)) == 3


def test_crashed_planner_frees_parent(db):
    parent, t0 = founder_task(db), datetime(2026, 12, 3, tzinfo=timezone.utc)
    with pytest.raises(KeyboardInterrupt):
        planner.plan(db, parent, lambda p, s: (_ for _ in ()).throw(KeyboardInterrupt()), t0)
    fake = Fake(plan3())
    assert planner.plan(db, parent, fake, t0 + timedelta(minutes=1))["state"] == "in_progress" and fake.calls == 0
    assert planner.plan(db, parent, fake, t0 + planner.CLAIM_TTL)["state"] == "PLANNED"


def test_claimed_parent_keeps_sweep(db, monkeypatch):
    monkeypatch.setenv("RECONCILER_AUTONOMOUS_PLANNING", "true")
    soon = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    founder_task(db, "TASK-0500", planning={"claim": "x", "claim_until": soon})
    founder_task(db, "TASK-0501")
    assert [r["state"] for r in planner.run_pending(db, Fake(plan3()))] == ["in_progress", "PLANNED"]


def test_no_request_noop(db):
    t = _task(db, key="TASK-0700", status=enums.TaskStatus.BACKLOG)
    fake = Fake(plan3())
    assert planner.plan(db, t, fake)["state"] == "no_request" and fake.calls == 0
