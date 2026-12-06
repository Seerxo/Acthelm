"""The 9 production acceptance criteria as one live scoreboard, walked with the real route and worker code.

Only external systems are doubled: GitHub (PR/CI/merge facts, the publish remote), the coder and the reviewers
(tests/test_stage_c_worker.pipeline, Reviewer), Cloudflare Access (the identity assertions) and the planning model
(a fake reasoner). Two isolated apps and databases stand for production (Desk, planner, handoff sender) and Stage C
(receiver, worker, merge gate), as in tests/test_b5.py.

Reading it: every `test_cN_*` that passes is a criterion proven on this branch; every `xfail(strict=True)` names the exact
missing piece and asserts the capability that does not exist yet, so the day it lands the test XPASSes (a strict
failure) and must be promoted to a plain test.

    1 Desk task creation                     pass
    2 Safe production -> Stage C link        pass
    3 Autonomous task planning (C3)          pass
    4 Claude auto-development                pass
    5 Codex independent review               pass
    6 Auto CI/CD + authorized delivery       pass (founder-authorized publish and merge, C6 executor)
    7 Failure handling + recovery            pass (handoff retry and owner-based crash recovery)
    8 Safe stop + cancel                     pass (pause, revoke, cancel)
    9 Terminal-free daily management         pass (Desk-scope routes incl. merge, G3 auto-close)
"""
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import api_auth, control, enums, main, models, planner_api, stage_c, stage_c_ci, stage_c_handoff as h, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_b5 import ASSERT, HEAD, MERGE, SHA, _authorize, _chain_worker, _expire, _try_claim, w  # noqa: F401

SCOPE = ["tests/test_metrics.py", "tests/test_goals.py"]
PLAN = {"subtasks": [
    {"ref": "a", "title": "Make the metrics test pass", "objective": "tests/test_metrics.py asserts the right value",
     "success_criteria": "tests/test_metrics.py passes and the suite stays green", "write_paths": ["tests/test_metrics.py"],
     "depends_on": []},
    {"ref": "b", "title": "Harden the goals tests", "objective": "tests/test_goals.py covers the rounding fix",
     "success_criteria": "tests/test_goals.py passes and the suite stays green", "write_paths": ["tests/test_goals.py"],
     "depends_on": ["a"]}]}
PR = 7


class Fake:
    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def __call__(self, prompt, schema):
        self.calls += 1
        return self.answer


# ------------------------------------------------------------------------------------------------ the journey
class Journey:
    """The founder's path, one method per act. Each act uses only HTTP routes or the worker code the product runs."""

    def __init__(self, w, tmp_path):
        self.w, self.tmp_path, self.reviewers = w, tmp_path, {}
        self.fork = self.remote = self.hooks = None

    # 1. Desk: the objective
    def desk_objective(self):
        with self.w.on("prod"):
            r = self.w.client().post("/desk/command", headers=ASSERT, json={
                "text": "Fix the metric tests, then harden the goal tests", "agent": "developer",
                "success_criteria": "Both test files pass, reviewed by an independent provider"})
        assert r.status_code == 201, r.text
        self.objective = r.json()["key"]
        return r.json()

    # 3. C3: plan the objective
    def plan(self, answer=PLAN, scope=SCOPE):
        self.fake = Fake(answer)
        self.w.mp.setattr(planner_api, "_reasoner", lambda: self.fake)
        with self.w.on("prod"):
            r = self.w.client().post(f"/tasks/{self.objective}/plan", headers=ASSERT, json={"paths": scope})
        assert r.status_code == 200, r.text
        self.view = r.json()
        self.keys = [s["key"] for s in self.view["subtasks"]]
        return self.view

    def ptask(self, key):
        with Session(self.w.prod) as s:
            return s.scalar(select(models.Task).where(models.Task.key == key))

    # 2. the founder releases a subtask to Stage C (the Desk's Release button)
    def handoff(self, key):
        self.w.mp.setattr(main.worker, "worker_state", lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {
            "code_write_flag": False, "handoff_signing_key": True, "handoff_access": True}})   # production: write off
        with self.w.on("prod"):
            return self.w.client().post(f"/tasks/{key}/handoff", headers=ASSERT, json={"source_sha256": self.w.shown(key)})

    def deliver_import(self, key):
        r = self.handoff(key)
        assert r.status_code == 201, r.text
        self.rel = r.json()
        assert [self.w.sync()["requests"][0]["outcome"] for _ in range(2)] == ["IMPORTED", "OBSERVED"]
        [self.imp] = self.w.sc_tasks()
        return self.rel

    # 3b. the founder's one-task Stage C grant, confirmed by production
    def grant(self, **extra):
        return _authorize(self.w, self.imp.key, handoff_id=self.rel["id"], payload_sha256=self.rel["payload_sha256"], **extra)

    # 4-5. claim, coder (Claude), independent reviewer (Codex), DELIVERY_READY
    def run(self):
        from app import stage_c_worker, worker
        from tests.test_stage_c_worker import Reviewer
        from tests.test_worker import SPECS
        w = self.w
        self.reviewers = {n: Reviewer(n) for n in ("claude", "codex")}
        w.mp.setattr(main.worker, "worker_state", lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {
            "code_write_flag": True, "handoff_signing_key": True, "handoff_access": True}})
        w.mp.setattr(stage_c_worker, "host_ready", lambda db: None)
        with w.on("sc"), Session(w.sc) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == self.imp.key))
            s.get(models.Agent, task.assigned_agent_id).enabled = True
            s.commit()
            r = w.client().post(f"/tasks/{task.key}/status", headers=ASSERT,
                                json={"status": "READY", "actor": "founder", "evidence": "run it"})
            assert r.status_code == 200, r.text
            s.expire_all()
            return worker.run_once(s, self.reviewers, SPECS)

    def start_pipeline(self):
        with Session(self.w.prod) as s:   # the coder double edits the one file its fixture knows
            pass
        self.fork, self.remote, self.hooks, self.scans = _chain_worker(self.w, self.tmp_path)

    def delivery_commit(self):
        with Session(self.w.sc) as s:
            [ev] = s.scalars(select(models.AuditLog).where(models.AuditLog.action == h.DELIVERY_EVIDENCE)).all()
            return ev.after["commit"]

    def stages(self):
        with Session(self.w.sc) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == self.imp.key))
            return [x["stage"] for x in (task.context.get("improvement") or {}).get("history", [])]

    # 6. founder publication grant for exactly the delivery commit, then publish() -> PR_OPEN
    def publish(self, commit):
        assert self.grant(publish_commit=commit).status_code == 201
        return self.run()

    def facts(self, commit):
        from app import repo_guardian_github, stage_c_merge_gate
        _, contexts = repo_guardian_github.merge_statuses(stage_c_merge_gate._policy())
        self.contexts = contexts
        return {"state": "open", "merged": False, "draft": False, "head_sha": commit, "head_ref": f"task/{self.imp.key}",
                "head_repo": self.fork, "base_ref": "main", "checks_complete": True, "statuses_complete": True,
                "statuses": {c: "success" for c in contexts}, "status_problems": [],
                "checks": [{"name": "test", "status": "completed", "conclusion": "success"}]}

    # 6b. CI ingest, the merge gate, the founder's merge observed
    def ci_and_merge(self, commit):
        from app import stage_c_ci, stage_c_merge_gate
        facts = self.facts(commit)
        kw = dict(repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main", required_statuses=self.contexts,
                  head_repository=self.fork)
        out = {}
        with self.w.on("sc"), Session(self.w.sc) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == self.imp.key))
            out["ci"] = stage_c_ci.ingest(s, task, facts, **kw)["outcome"]
            s.commit()
            task = stage_c_merge_gate.task_for_pr(s, 999, facts)
            receipt = stage_c_merge_gate.authorize(s, task, 999, commit, facts)
            merged = {**facts, "state": "closed", "merged": True, "merged_by": stage_c_merge_gate.FOUNDER,
                      "merge_commit": MERGE, "merged_at": datetime.now(timezone.utc).isoformat()}
            out["completed"] = stage_c_merge_gate.complete(s, task, 999, commit, receipt["authorization_id"], merged)["completed"]
            out["merged"] = stage_c_ci.ingest(s, task, merged, founder_login=stage_c_merge_gate.FOUNDER, **kw)
            s.commit()
        return out

    # 9. the founder closes the task on production (Desk status route), then the lease applies it
    def verify_production(self, key, merge):
        """Production runs the merge commit and main CI is green on it: the VERIFIED state a DONE needs (the same steps
        as the phasec e2e). Nothing here writes the DONE; the status route still refuses without VERIFIED."""
        import os
        from unittest import mock
        from app import stage_c_verify, watchdog
        main = {"main_ci": "success", "live_contains_merge": True}   # the shape gh_facts gives (phasec e2e)
        with mock.patch.object(stage_c_verify, "gh_facts", lambda *a, **k: dict(main)), \
                mock.patch.dict(os.environ, {"COMPANY_OS_GIT_SHA": merge}):
            with Session(self.w.prod) as s:
                watchdog.record_host_metrics(s, {"cpu_used_pct": 1, "runtime": {"api_sha": merge, "worker_sha": merge}})
            # Stage C reads main CI on the merge commit (its reconcile records it for the snapshot); production polls it.
            from app import stage_c_worker
            with self.w.on("sc"), Session(self.w.sc) as s:
                stage_c_worker.reconcile(s)
                s.commit()
            with Session(self.w.prod) as s:
                task = s.scalar(select(models.Task).where(models.Task.key == key))
                task.context = {**(task.context or {}), "remote_stage_c": {
                    **((task.context or {}).get("remote_stage_c") or {}), "next_attempt_at": None}}
                s.commit()
            self.w.sync()

    def close(self, key, status="DONE", **body):
        extra = {}
        if status == "DONE":
            self.verify_production(key, MERGE)
            extra = {"COMPANY_OS_GIT_SHA": MERGE}   # the production API serving this request runs the merge commit
        with self.w.on("prod", **extra):
            r = self.w.client().post(f"/tasks/{key}/status", headers=ASSERT, json={
                "status": status, "actor": "founder", "result": f"merged as PR {PR}", "evidence": "CI green, PR merged", **body})
        assert r.status_code == 200, r.text
        assert self.w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
        _expire(self.w)
        return self.ptask(key)


@pytest.fixture
def j(w, tmp_path):  # noqa: F811
    return Journey(w, tmp_path)


def _to_delivery(j):
    """Objective -> plan -> release subtask 1 -> import -> grant -> claim, Claude codes, Codex reviews -> DELIVERY_READY."""
    j.desk_objective()
    j.plan()
    j.start_pipeline()
    j.deliver_import(j.keys[0])
    assert j.grant().status_code == 201
    out = j.run()
    assert out["verdict"] == "DELIVERY_READY", out
    return out


LOGIN = "stagec-merger"


class GitHub:
    """The PR as GitHub reports it; the merge call is the only thing that changes it."""
    def __init__(self, j, commit, *, merge_result="merged", merged_by=LOGIN):
        self.j, self.commit, self.result, self.merged_by = j, commit, merge_result, merged_by
        self.merged, self.merge_calls, self.reads = False, [], 0

    def facts(self, number):
        self.reads += 1
        f = self.j.facts(self.commit)
        if self.merged:
            f = {**f, "state": "closed", "merged": True, "merged_by": self.merged_by, "merge_commit": MERGE,
                 "merged_at": datetime.now(timezone.utc).isoformat()}
        return f

    def merge(self, number, head, token=None):
        self.merge_calls.append((number, head))
        if self.result == "merged":
            self.merged = True
            return 0, "ok"
        if self.result == "timeout_then_merged":
            self.merged = True          # the request completes on GitHub although the call timed out
            return 124, "timeout"
        return 124, "timeout"           # timed out and still open


def _ready(j):
    """Objective -> ... -> PR_OPEN -> CI success: READY_TO_MERGE for the delivery commit."""
    _to_delivery(j)
    commit = j.delivery_commit()
    assert j.publish(commit)["verdict"] == "PR_OPEN"
    facts = j.facts(commit)
    with j.w.on("sc"), Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        kw = dict(repository=gate.REPOSITORY, tracked_branch="main", required_statuses=j.contexts, head_repository=j.fork)
        assert stage_c_ci.ingest(s, task, facts, **kw)["outcome"] == "READY_TO_MERGE"
        s.commit()
    return commit



# ------------------------------------------------------------------------------------------------ criterion 1
def test_c1_desk_creates_the_objective(j):
    r = j.desk_objective()
    t = j.ptask(r["key"])
    assert t.created_by == "founder" and t.objective and t.success_criteria
    with Session(j.w.prod) as s:
        row = s.scalar(select(models.AuditLog).where(models.AuditLog.entity_key == t.key, models.AuditLog.action == "task.create"))
        assert row is not None
    with j.w.on("prod"):   # a non-founder credential (the Desk service token alone) cannot ask the planner either
        r = j.w.client().post(f"/tasks/{t.key}/plan", headers={"authorization": "Bearer " + "d" * 40}, json={"paths": SCOPE})
        assert r.status_code in (401, 403)


# ------------------------------------------------------------------------------------------------ criterion 2
def test_c2_safe_link_to_stage_c(j):
    j.desk_objective()
    j.plan()
    j.deliver_import(j.keys[0])
    imp = j.imp
    assert imp.created_by == "service:handoff" and imp.status == enums.TaskStatus.BACKLOG
    assert (imp.context or {}).get("autonomous") is not True              # never opted in by the import itself
    with j.w.on("prod"):   # the admin credential is not the founder: it cannot release
        r = j.w.client(host="api.example.invalid").post(f"/tasks/{j.keys[1]}/handoff", headers={"authorization": "Bearer " + "a" * 40},
                                                        json={"source_sha256": j.w.shown(j.keys[1])})
        assert r.status_code in (401, 403)
    assert j.grant().status_code == 201          # Stage C's own per-task founder grant is the execution gate


# ------------------------------------------------------------------------------------------------ criterion 3
def test_c3_planning_is_ordered_bounded_and_gated(j):
    j.desk_objective()
    view = j.plan()
    a, b = view["subtasks"]
    assert view["state"] == "PLANNED" and [s["status"] for s in view["subtasks"]] == ["BACKLOG", "BACKLOG"]
    assert b["depends_on"] == [a["key"]] and (a["releasable"], b["releasable"]) == (True, False)
    assert j.ptask(a["key"]).context["autonomous"] is False                      # planning grants nothing
    with Session(j.w.prod) as s:
        assert s.scalar(select(models.AgentRun)) is None
        assert s.get(models.ControlState, control.PILOT_AUTHORIZATION) is None
    r = j.handoff(b["key"])                                                       # subtask 2 before subtask 1 is DONE
    assert r.status_code == 409 and r.json()["detail"] == "DEPENDENCIES_OPEN"
    assert j.handoff(a["key"]).status_code == 201                                 # subtask 1 may go
    refused = Fake({"subtasks": [{"x": 1}]})                                      # an invalid plan is refused visibly
    j.w.mp.setattr(planner_api, "_reasoner", lambda: refused)
    with j.w.on("prod"):
        j.objective2 = j.w.client().post("/desk/command", headers=ASSERT, json={
            "text": "A second objective", "agent": "developer", "success_criteria": "Both files pass"}).json()["key"]
        r = j.w.client().post(f"/tasks/{j.objective2}/plan", headers=ASSERT, json={"paths": SCOPE}).json()
    assert r["state"] == "RETRY" and r["reason"].startswith("plan_refused") and r["subtasks"] == []


# ------------------------------------------------------------------------------------------------ criterion 4
def test_c4_claude_develops_to_a_recorded_delivery(j):
    _to_delivery(j)
    commit = j.delivery_commit()
    assert j.hooks["opened"] == [] and j.scans == []                              # nothing pushed: DELIVERY_READY only
    with Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        assert task.status == enums.TaskStatus.REVIEW and task.artifacts["commit"] == commit
        history = (task.context["improvement"]["history"])
        coder = next(x["evidence"]["coder"] for x in history if x["stage"] == "TESTING")
        assert coder == "claude" and [x["stage"] for x in history][:4] == ["DETECTED", "PLANNED", "IMPLEMENTING", "TESTING"]


# ------------------------------------------------------------------------------------------------ criterion 5
def test_c5_the_reviewer_is_not_the_coder(j):
    from app import stage_c_worker
    _to_delivery(j)
    assert j.reviewers["codex"].packets and not j.reviewers["claude"].packets    # Codex reviewed, Claude only coded
    with Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        imp = {"stage": "INDEPENDENT_REVIEW", "history": [{"stage": "TESTING", "evidence": {"coder": "claude"}}]}
        task.context = {**task.context, "improvement": imp}
        only_claude = [j.reviewers["claude"]]
        assert stage_c_worker.provider_gate(task, only_claude) == "stage_c_reviewer_unavailable"   # no self-review
        assert stage_c_worker.provider_gate(task, [j.reviewers["codex"]]) is None
        assert stage_c_worker.CAN_CODE == ("claude",)                                               # Codex never codes


# ------------------------------------------------------------------------------------------------ criterion 6
def test_c6_authorized_publication_ci_and_merge(j):
    _to_delivery(j)
    commit = j.delivery_commit()
    assert "PR_OPEN" not in j.stages()
    out = j.publish(commit)                                                        # founder grant for exactly that commit
    assert out["verdict"] == "PR_OPEN" and set(j.scans) == {commit}
    assert [o[0] for o in j.hooks["opened"]] == [f"task/{j.imp.key}"] and j.hooks["opened"][0][3] == commit
    res = j.ci_and_merge(commit)                                                   # CI on the exact head, merge gate, merge
    assert res["ci"] == "READY_TO_MERGE" and res["completed"] and res["merged"] == {"outcome": "MERGED"}
    assert j.stages()[-1] == "MERGED"
    with Session(j.w.sc) as s:                                                     # the gate bound the merge to the delivery
        assert s.scalar(select(models.AuditLog).where(models.AuditLog.action == h.DELIVERY_EVIDENCE)).after["commit"] == commit


def test_c6_merge_within_founder_authority_only(j, monkeypatch):
    """C6: with a founder merge grant for the exact head, the executor merges through the existing gate and records it;
    without one nothing merges. (The credential is a dedicated GitHub App, off unless configured.)"""
    commit = _ready(j)
    gh = GitHub(j, commit)

    def attempt():
        with j.w.on("sc"), Session(j.w.sc) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
            return ex.execute(s, task, facts_fn=gh.facts, merge_fn=gh.merge, sleep=lambda n: None,
                              mint_fn=lambda: ("t", datetime.now(timezone.utc) + timedelta(minutes=55), LOGIN))
    assert attempt() == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_missing"} and gh.merge_calls == []
    with j.w.on("sc"):
        r = j.w.client().post(f"/tasks/{j.imp.key}/merge", headers=ASSERT, json={"head_sha": commit, "typed_head": commit})
    assert r.status_code == 202
    assert attempt()["outcome"] == "MERGED" and gh.merge_calls == [(999, commit)] and j.stages()[-1] == "MERGED"


def test_c6_publication_requires_exact_founder_grant(j):
    _to_delivery(j)
    commit = j.delivery_commit()

    assert "PR_OPEN" not in j.stages()
    assert j.hooks["opened"] == []
    assert j.scans == []

    out = j.publish(commit)
    assert out["verdict"] == "PR_OPEN"
    assert len(j.hooks["opened"]) == 1
    assert set(j.scans) == {commit}


# ------------------------------------------------------------------------------------------------ criterion 7
def test_c7_a_transport_failure_is_bounded_and_recovers(j):
    j.desk_objective()
    j.plan()
    assert j.handoff(j.keys[0]).status_code == 201
    down = lambda m, p, b, hd=None: (0, b"", None)  # noqa: E731
    first = j.w.sync(down)["requests"][0]
    task = j.ptask(j.keys[0])
    assert first["outcome"] != "IMPORTED" and task.context["remote_stage_c"]["attempts"] == 1   # counted, not lost
    assert task.status == enums.TaskStatus.WAITING_EXTERNAL and j.w.sc_tasks() == []             # nothing imported
    nxt = datetime.now(timezone.utc) + timedelta(minutes=h.MAX_BACKOFF.seconds // 60 + 1)
    assert j.w.sync(now=nxt)["requests"][0]["outcome"] == "IMPORTED"                            # the retry recovers
    assert len(j.w.sc_tasks()) == 1 and j.w.sync()["requests"][0]["outcome"] == "OBSERVED"


@pytest.mark.parametrize("owner_state", ["dead", "held", "unknown"])
def test_c7_a_crashed_run_recovers_without_waiting_an_hour(
    j, monkeypatch, owner_state
):
    from app import worker
    from tests.test_worker import SPECS

    j.desk_objective()
    j.plan()
    j.deliver_import(j.keys[0])

    owner = {"token": "ab" * 16, "ino": 12345}
    proof = {
        "dead": worker.OWNER_LOCK_FREE,
        "held": "held",
        "unknown": "unknown",
    }[owner_state]

    monkeypatch.setattr(worker, "owner_check", lambda value: proof)

    with j.w.on("sc"), Session(j.w.sc) as s:
        run = models.AgentRun(
            task_id=j.imp.id,
            provider="claude",
            status=enums.AgentRunStatus.STARTED,
            tool_calls={"stage_c": True, "owner": owner},
            started_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        s.add(run)
        s.commit()

        worker.recover_stale(s, SPECS)
        s.refresh(run)

        if owner_state == "dead":
            assert run.status == enums.AgentRunStatus.FAILED
            assert run.tool_calls["recovered_by"]["proof"] == proof
        else:
            assert run.status == enums.AgentRunStatus.STARTED


# ------------------------------------------------------------------------------------------------ criterion 8
def test_c8_revoke_stops_the_claim(j):
    j.desk_objective()
    j.plan()
    j.deliver_import(j.keys[0])
    assert j.grant().status_code == 201
    with j.w.on("sc"), Session(j.w.sc) as s:
        assert control.revoke_pilot_authorization(s, actor="founder:access:founder@example.invalid")
    assert _try_claim(j.w, j.imp.key) is not None                                  # a revoked grant never spends


def test_c8_cancel_withdraws_the_import_and_stops_work(j):
    j.desk_objective()
    j.plan()
    j.deliver_import(j.keys[0])
    assert j.grant().status_code == 201
    task = j.close(j.keys[0], "CANCELLED")
    assert task.status == enums.TaskStatus.CANCELLED
    assert _try_claim(j.w, j.imp.key) is not None                                  # the grant is gone: nothing to spend
    assert j.grant().status_code != 201                                            # and a new one is refused for good


def test_c8_pause_stops_deliveries_but_not_withdrawals(j):
    j.desk_objective()
    j.plan()
    assert j.handoff(j.keys[0]).status_code == 201
    with Session(j.w.prod) as s, j.w.on("prod"):
        assert h.sync(s, j.w.transport, paused=True)["requests"] == []             # paused: nothing is sent
    assert j.w.sc_tasks() == []
    j.close(j.keys[0], "CANCELLED")                                                # the safe direction still goes out
    assert j.ptask(j.keys[0]).status == enums.TaskStatus.CANCELLED


# ------------------------------------------------------------------------------------------------ criterion 9
FOUNDER_ACTS = [("POST", "/desk/command"), ("POST", "/tasks/TASK-0001/plan"), ("POST", "/tasks/TASK-0001/handoff"),
                ("POST", "/stage-c/authorization"), ("POST", "/stage-c/authorization/revoke"),
                ("POST", "/tasks/TASK-0001/status"), ("POST", "/stage-c/acceptance")]


def test_c9_every_founder_act_is_a_desk_reachable_route():
    """The Desk runs the chain as the verified founder; none of these is terminal-only."""
    routes = {(m, p) for m, p in FOUNDER_ACTS}
    reachable = {(m, p) for m, p in routes
                 if api_auth._match(api_auth.FOUNDER_SCOPE, m, p) or api_auth._match(api_auth.DESK, m, p)}
    assert reachable == routes, sorted(routes - reachable)


def test_c9_the_desk_sees_the_delivery_and_the_close(j):
    _to_delivery(j)
    commit = j.delivery_commit()
    assert j.publish(commit)["verdict"] == "PR_OPEN"
    assert j.ci_and_merge(commit)["merged"] == {"outcome": "MERGED"}
    task = j.close(j.keys[0], "DONE")
    assert task.status == enums.TaskStatus.DONE and task.result == f"merged as PR {PR}"
    with j.w.on("prod"):
        row = next(x for x in j.w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"] if x["key"] == j.keys[0])
    assert row["status"] == "DONE" and row["handoff"]["close_state"] == "CLOSED" and row["handoff"]["remote_task_key"]
    # subtask 2 is now releasable: the earlier one is DONE
    r = j.handoff(j.keys[1])
    assert r.status_code == 201, r.text


def test_c9_a_verified_merge_closes_the_production_task_by_itself(j):
    """G3: production DONE stays the founder's act (j.close); Stage C then closes its import by itself, after reconciling, DONE."""
    from app import stage_c_close
    _to_delivery(j)
    commit = j.delivery_commit()
    j.publish(commit)
    assert j.ci_and_merge(commit)["merged"] == {"outcome": "MERGED"}
    j.close(j.keys[0], "DONE")
    with j.w.on("sc"), Session(j.w.sc) as s:
        out = stage_c_close.tick(s, now=datetime.now(timezone.utc))
        assert [(o["outcome"], o.get("status")) for o in out] == [(stage_c_close.CLOSED, "DONE")]
        assert s.scalar(select(models.Task).where(models.Task.key == j.imp.key)).status == enums.TaskStatus.DONE


def test_c9_merge_is_a_desk_route():
    assert api_auth._match(api_auth.FOUNDER_SCOPE, "POST", "/tasks/TASK-0001/merge")
    assert api_auth._match(api_auth.ENFORCE_ALWAYS, "POST", "/tasks/TASK-0001/merge")


# ------------------------------------------------------------------------------------------------ rest of the final scope
def test_scope_b_founder_desk_actions_that_exist(j):
    """C9 (what exists): publication grant, grants (one-task and standing, issue and revoke), cancel/close and host
    acceptance are founder routes the Desk reaches; the publication grant takes `publish_commit`."""
    from app import schemas
    assert "publish_commit" in schemas.StageCAuthorize.model_fields
    needed = [("POST", "/stage-c/authorization"), ("POST", "/stage-c/authorization/revoke"), ("POST", "/stage-c/standing"),
              ("POST", "/stage-c/standing/revoke"), ("POST", "/tasks/TASK-0001/status"), ("POST", "/stage-c/acceptance")]
    assert all(api_auth._match(api_auth.FOUNDER_SCOPE, m, p) for m, p in needed)


def test_scope_b_desk_dispatch_is_server_side():
    """C9: a founder-only server-side dispatch exists (POST /tasks/{key}/dispatch asks the worker's own gate; no herdr next_command)."""
    assert api_auth._match(api_auth.FOUNDER_SCOPE, "POST", "/tasks/TASK-0001/dispatch")
    assert api_auth._match(api_auth.ENFORCE_ALWAYS, "POST", "/tasks/TASK-0001/dispatch")
    assert any(getattr(r, "path", "") == "/tasks/{key}/dispatch" and "POST" in r.methods for r in main.app.routes)


def test_scope_a_task_scoped_write_scope_replaces_the_fixed_list(j, monkeypatch, tmp_path):
    """SAFE_FILES replacement: with a repository profile that lists directories, a task-scoped path the old fixed list never
    contained is released and imported; authority-bearing files stay refused by the hard-deny set whatever the profile says."""
    from app import project_profiles
    profile = tmp_path / "profiles.yaml"
    profile.write_text("version: 1\nprojects:\n  company-os:\n    business_unit: null\n    repositories:\n      seerxo/acthelm:\n"
                       "        target_branch: main\n        write_authorized: true\n        allowed_paths:\n          - app/\n"
                       "          - tests/\n        execution_profile: sez-company\n")
    monkeypatch.setattr(project_profiles, "PROFILE_PATH", profile)
    j.desk_objective()
    view = j.plan({"subtasks": [{**PLAN["subtasks"][0], "write_paths": ["app/notebook.py"]}]}, ["app/notebook.py"])
    assert j.handoff(view["subtasks"][0]["key"]).status_code == 201          # inside the profile and the founder's scope
    packet = j.ptask(view["subtasks"][0]["key"]).context["remote_stage_c"]["packet"]
    assert packet["task"]["paths"] == ["app/notebook.py"]
def test_scope_a_the_hard_deny_set_holds_under_a_directory_profile(j, monkeypatch, tmp_path):
    from app import project_profiles
    profile = tmp_path / "profiles.yaml"
    profile.write_text("version: 1\nprojects:\n  company-os:\n    business_unit: null\n    repositories:\n      seerxo/acthelm:\n"
                       "        target_branch: main\n        write_authorized: true\n        allowed_paths:\n          - app/\n"
                       "          - tests/\n        execution_profile: sez-company\n")
    monkeypatch.setattr(project_profiles, "PROFILE_PATH", profile)
    j.desk_objective()
    view = j.plan({"subtasks": [{**PLAN["subtasks"][0], "write_paths": ["app/api_auth.py"]}]}, ["app/api_auth.py"])
    r = j.handoff(view["subtasks"][0]["key"])
    assert r.status_code == 422 and r.json()["detail"] == "SCOPE_REFUSED" and not j.w.calls      # nothing is sent


def test_scope_a_out_of_scope_stays_refused_today(j):
    j.desk_objective()
    view = j.plan({"subtasks": [{**PLAN["subtasks"][0], "write_paths": ["app/main.py"]}]}, ["app/main.py"])
    assert j.handoff(view["subtasks"][0]["key"]).json()["detail"] == "SCOPE_REFUSED"   # the fixed list still protects


def test_scope_c_machine_routes_use_their_own_access_aud():
    import inspect
    from app import api_auth as a, cloudflare_access as c
    assert "STAGE_C_HANDOFF_ACCESS_AUD" in inspect.getsource(c) + inspect.getsource(a)
