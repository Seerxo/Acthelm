"""The arm timer's view (stage_c_arm.decide) over one real Stage C attempt: armed for the run's whole life (claim,
coding, checks, independent review, PR creation) on that run's own lease, disarmed the moment it ends, and disarmed
right after a restarted worker recovers a run that died mid-review.
Break caught: the lease was released after the checks, so a review starting more than CONSUME_GAP after the claim
disarmed the worker mid-run; a crashed run kept a restarted worker armed for up to an hour."""
from datetime import datetime, timedelta, timezone
import json
import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import control, enums, models, providers, stage_c, stage_c_arm, stage_c_runner, stage_c_worker, worker
from tests.test_stage_c_worker import (FOUNDER_ID, SHA_A, Reviewer, _same_repository_publishing,  # noqa: F401
                                       accept_host, pipeline, runtime_report, write_task)
from tests.test_worker import SPECS

LEASE = stage_c.lease_key(stage_c_worker.REPOSITORY)
ARM = ("ARM", "TASK-0100")
SPENT = ("DISARM", "stage_c_authorization_consumed")


def _late():
    """The timer's clock well past the consume gap: only the run's own live lease can keep it armed."""
    return datetime.now(timezone.utc) + stage_c_arm.CONSUME_GAP + timedelta(seconds=60)


class Probe(Reviewer):
    """A reviewer that asks the timer during the review; kill=True dies there like an OOM-killed worker."""
    def __init__(self, name, look, kill=False):
        super().__init__(name)
        self.look, self.kill = look, kill

    def _run(self, prompt, schema, **kw):
        if schema == stage_c_runner.REVIEW_SCHEMA:
            self.look("review")
            if self.kill:
                raise Killed()
        return super()._run(prompt, schema, **kw)


C1, C2 = "1" * 64, "2" * 64   # docker container ids


def fake_proc(monkeypatch, root, procs, boot="boot-1", ns="pid:[1]", container=C1):
    """A /proc with this host boot id, PID namespace, container and these {pid: start ticks}; comm holds spaces and ')'
    like a real one can."""
    (root / "sys/kernel/random").mkdir(parents=True, exist_ok=True)
    (root / "sys/kernel/random/boot_id").write_text(boot + "\n")
    (root / "self/ns").mkdir(parents=True, exist_ok=True)
    (root / "self/ns/pid").unlink(missing_ok=True)
    os.symlink(ns, root / "self/ns/pid")
    (root / "self/mountinfo").write_text(f"1 2 0:1 /var/lib/docker/containers/{container}/hostname /etc/hostname rw - "
                                         "ext4 /dev/x rw\n" if container else "1 2 0:1 / / rw - ext4 /dev/x rw\n")
    for pid in [p.name for p in root.iterdir() if p.name.isdigit()]:
        (root / pid / "stat").unlink()
    for pid, start in procs.items():
        (root / str(pid)).mkdir(exist_ok=True)
        (root / str(pid) / "stat").write_text(f"{pid} (py ) x) S " + " ".join(["0"] * 18) + f" {start} 0 0\n")
    monkeypatch.setattr(worker, "PROC", root, raising=False)


class Killed(BaseException):
    """Not an Exception: nothing in the attempt catches it, as nothing runs after a SIGKILL."""


@pytest.fixture
def life(monkeypatch, tmp_path):
    """The real pipeline and real one-task grant on a file database; the timer reads it on its own connection, so it
    sees only what the worker committed."""
    hooks, seen = {}, []
    fake_proc(monkeypatch, tmp_path / "proc", {os.getpid(): 100})   # the worker process that runs the attempt
    pipeline(monkeypatch, tmp_path, hooks, mock_authorization=False)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", SHA_A)
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    models.Base.metadata.create_all(engine)
    db = Session(engine)
    for key in ("ceo", "developer", "supervisor", "research"):
        db.add(models.Agent(key=key, role=key, enabled=True))
    db.commit()
    accept_host(db, SHA_A)
    runtime_report(db, SHA_A)
    task = write_task(db)
    db.commit()
    control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)

    def decide(now=None):
        with Session(engine) as timer:
            return stage_c_arm.decide(timer, SHA_A, now)

    def look(phase, now=None):
        seen.append((phase, decide(now or _late())))
    hooks["during_coder_start"] = lambda: look("code")
    hooks["during_open_pr"] = lambda db, task: look("pr")
    run = stage_c_runner.run
    def claimed(*a, **kw):   # consumed, before the run takes its lease: the only window the consume gap covers
        seen.append(("claim", decide()))
        return run(*a, **kw)
    monkeypatch.setattr(stage_c_runner, "run", claimed)
    checks = stage_c_runner.launcher_checks
    monkeypatch.setattr(stage_c_runner, "launcher_checks",
                        lambda repo, **kw: lambda d: (look("checks"), checks(repo, **kw)(d))[1])
    return db, engine, task, look, decide, seen


def test_life(life):
    db, _, task, look, decide, seen = life
    out = worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look)}, SPECS)
    assert out["verdict"] == "PR_OPEN", out
    assert seen == [("claim", ARM), ("code", ARM), ("checks", ARM), ("review", ARM), ("pr", ARM)]
    assert decide() == SPENT and decide(_late()) == SPENT   # the run ended: disarmed at once
    assert "holder" not in db.get(models.ControlState, LEASE).value


def test_crash(life, monkeypatch, tmp_path):
    db, engine, task, look, decide, seen = life
    with pytest.raises(Killed):
        worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look, kill=True)}, SPECS)
    db.rollback()
    db.close()                                             # the process is gone; its run is still STARTED
    assert seen[-1] == ("review", ARM) and decide(_late()) == ARM
    fake_proc(monkeypatch, tmp_path / "proc", {os.getpid(): 200})   # restarted: the same pid, another process
    with Session(engine) as fresh:                         # the restarted worker
        assert fresh.query(models.AgentRun).one().tool_calls["owner"] == {
            "boot": "boot-1", "ns": "pid:[1]", "container": C1, "pid": os.getpid(), "start": 100}
        assert worker.recover_stale(fresh) == []           # the hourly pass alone would leave it armed
        assert worker.recover_stale(fresh, boot=True) == ["TASK-0100"]
        run = fresh.query(models.AgentRun).one()
        assert run.status == enums.AgentRunStatus.FAILED and run.tool_calls["interrupted"] is True
        assert "holder" not in fresh.get(models.ControlState, LEASE).value
    assert decide() == SPENT and decide(_late()) == SPENT


def test_resume(life):
    """A diff left at INDEPENDENT_REVIEW (reviewer was out) resumes its review under the new run's own lease."""
    db, _, task, look, decide, seen = life
    out = worker.run_once(db, {"claude": Reviewer("claude")}, SPECS)
    assert out["verdict"] == "WAITING_FOR_INDEPENDENT_PROVIDER" and decide() == SPENT
    assert "holder" not in db.get(models.ControlState, LEASE).value
    task.status = enums.TaskStatus.READY
    for run in db.query(models.AgentRun).filter_by(task_id=task.id):   # later: past the E5 no-progress backoff
        run.ended_at = run.ended_at and run.ended_at - timedelta(hours=1)
    db.commit()
    control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
    del seen[:]
    out = worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look)}, SPECS)
    assert out["verdict"] == "PR_OPEN", out
    assert seen == [("review", ARM), ("pr", ARM)]
    lease = db.get(models.ControlState, LEASE).value
    assert "holder" not in lease and decide() == SPENT


class Verdict(Reviewer):
    def __init__(self, name, verdict):
        super().__init__(name)
        self.verdict = verdict

    def _run(self, prompt, schema, **kw):
        if schema != stage_c_runner.REVIEW_SCHEMA:
            return super()._run(prompt, schema, **kw)
        if self.verdict == "down":
            return providers.ProviderResult(self.name, providers.Health.RATE_LIMITED, error="rate limited")
        packet = json.loads(prompt[len(stage_c_runner.REVIEW_PROMPT):])
        return providers.ProviderResult(self.name, providers.Health.AVAILABLE, output={
            "verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": ["no"]})


@pytest.mark.parametrize("verdict,want", [("rej", "REJECTED"), ("down", "REVIEW_FAILED")])
def test_end(life, verdict, want):
    """Every way the attempt ends after review frees the repository and disarms with the run's end."""
    db, _, task, look, decide, seen = life
    out = worker.run_once(db, {"claude": Reviewer("claude"), "codex": Verdict("codex", verdict)}, SPECS)
    assert out["verdict"] == want, out
    assert "holder" not in db.get(models.ControlState, LEASE).value and decide(_late()) == SPENT


def test_renew():
    from tests.test_worker import _db
    db, now, ttl = _db(), datetime(2026, 11, 1, tzinfo=timezone.utc), timedelta(minutes=10)
    token = stage_c.acquire(db, "r", "h", ttl, now=now, run_id=7)
    assert stage_c.renew(db, "r", token, timedelta(hours=1), now=now)
    value = dict(db.get(models.ControlState, stage_c.lease_key("r")).value)
    assert (value["token"], value["holder"], value["run_id"]) == (token, "h", 7)
    assert value["expires_at"] == (now + timedelta(hours=1)).isoformat()
    assert stage_c.renew(db, "r", token, ttl, now=now)                 # never shortens
    assert db.get(models.ControlState, stage_c.lease_key("r")).value["expires_at"] == value["expires_at"]
    assert not stage_c.renew(db, "r", token + 1, ttl, now=now)         # a stale or foreign token
    assert not stage_c.renew(db, "r", token, ttl, now=now + timedelta(hours=2))   # expired: never re-taken


@pytest.mark.parametrize("once", [False, True], ids=["daemon", "once"])
def test_boot(monkeypatch, once):
    """The long-running worker recovers before its first tick; `--once` (a docker exec beside the live worker) never."""
    import app.db
    calls = []
    monkeypatch.setattr(worker, "recover_stale", lambda db, **kw: calls.append(("boot", kw)) or [])
    def tick(db):
        calls.append("tick")
        raise SystemExit(0)
    monkeypatch.setattr(worker, "run_once", tick)
    monkeypatch.setattr(worker.liveness, "start", lambda *a, **k: None)
    monkeypatch.setattr(app.db, "SessionLocal", lambda: Session(create_engine("sqlite://")))
    monkeypatch.setattr("sys.argv", ["company-worker"] + (["--once"] if once else []))
    with pytest.raises(SystemExit):
        worker.main()
    assert calls == (["tick"] if once else [("boot", {"boot": True}), "tick"])


# case: (the restarted worker's /proc: boot id, PID namespace, container, live {pid: start}), recovered at boot?
OWNERS = {"dead": (("boot-1", "pid:[1]", C1, {}), True),            # same namespace, owner pid gone
          "live": (("boot-1", "pid:[1]", C1, {7: 5}), False),       # a live `--once` beside the daemon
          "restart": (("boot-1", "pid:[2]", C1, {7: 5}), True),     # same container, new namespace: restarted
          "reboot": (("boot-2", "pid:[1]", C1, {}), True),          # same container, host rebooted
          "other": (("boot-1", "pid:[2]", C2, {}), False),          # a live owner in another container
          "host": (("boot-2", "pid:[1]", C2, {}), False),           # a live owner on another host
          "none": (("boot-1", "pid:[1]", C1, {}), False)}           # no recorded owner (before this upgrade)


@pytest.mark.parametrize("case", list(OWNERS))
def test_owner(monkeypatch, tmp_path, case):
    """A 5-minute-old STARTED run with its live lease keeps the timer armed. The daemon's boot pass recovers it at once
    only on proof its owner process is gone (worker.owner_gone); a live owner (a `--once` beside the daemon, a worker in
    another container or on another host) or an unrecorded one keeps the run, its lease and the timer; the hourly pass
    leaves a run that young alone either way."""
    (boot, ns, container, procs), recovered = OWNERS[case]
    worker_pid = 8  # The recovering worker and recorded owner are separate processes.
    monkeypatch.setattr(os, "getpid", lambda: worker_pid)
    fake_proc(monkeypatch, tmp_path / "proc", {**procs, worker_pid: 9}, boot, ns, container)
    owner = None if case == "none" else {"boot": "boot-1", "ns": "pid:[1]", "container": C1, "pid": 7, "start": 5}
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path, SHA_A)
    runtime_report(db, SHA_A)
    task = write_task(db, status=enums.TaskStatus.IN_PROGRESS)
    control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
    run = models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude",
                          status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True, "owner": owner},
                          started_at=worker._now() - timedelta(minutes=5))
    db.add(run)
    db.flush()
    assert control.consume_pilot_authorization(db, task.key, SHA_A, run.id) is None
    stage_c.acquire(db, stage_c_worker.REPOSITORY, f"stage-c-runner:{task.key}", timedelta(hours=1), run_id=run.id)
    db.commit()
    assert stage_c_arm.decide(db, SHA_A, _late()) == ARM
    assert worker.recover_stale(db) == [] and stage_c_arm.decide(db, SHA_A, _late()) == ARM
    assert worker.recover_stale(db, boot=True) == ([task.key] if recovered else [])
    if recovered:
        assert run.status == enums.AgentRunStatus.FAILED and "holder" not in db.get(models.ControlState, LEASE).value
        assert stage_c_arm.decide(db, SHA_A) == SPENT
    else:
        assert run.status == enums.AgentRunStatus.STARTED and db.get(models.ControlState, LEASE).value["run_id"] == run.id
        assert stage_c_arm.decide(db, SHA_A, _late()) == ARM
