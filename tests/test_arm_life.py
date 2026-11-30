"""The arming decision (stage_c_arm.decide) over one real Stage C attempt: armed for the run's whole life (claim,
coding, checks, independent review, PR creation) on that run's own lease, disarmed the moment it ends, and disarmed
right after a restarted worker recovers a run that died mid-review.
Break caught: the lease was released after the checks, so a review starting more than CONSUME_GAP after the claim
disarmed the worker mid-run; a crashed run kept a restarted worker armed for up to an hour."""
from datetime import datetime, timedelta, timezone
import json
import os
import time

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
    """The decision's clock well past the consume gap: only the run's own live lease can keep it armed."""
    return datetime.now(timezone.utc) + stage_c_arm.CONSUME_GAP + timedelta(seconds=60)


class Probe(Reviewer):
    """A reviewer that asks the decision during the review; kill=True dies there like an OOM-killed worker."""
    def __init__(self, name, look, kill=False):
        super().__init__(name)
        self.look, self.kill = look, kill

    def _run(self, prompt, schema, **kw):
        if schema == stage_c_runner.REVIEW_SCHEMA:
            self.look("review")
            if self.kill:
                raise Killed()
        return super()._run(prompt, schema, **kw)


def gone(owner_fd):
    """The owner process ends (exit, crash, SIGKILL, its container stopped or recreated, the host rebooted): the
    kernel drops its flock. In-process: close the descriptor that holds it."""
    os.close(owner_fd)


class Killed(BaseException):
    """Not an Exception: nothing in the attempt catches it, as nothing runs after a SIGKILL."""


@pytest.fixture
def life(monkeypatch, tmp_path):
    """The real pipeline and real one-task grant on a file database; the decision reads it on its own connection, so it
    sees only what the worker committed."""
    hooks, seen = {}, []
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
        with Session(engine) as reader:
            return stage_c_arm.decide(reader, SHA_A, now)

    def look(phase, now=None):
        seen.append((phase, decide(now or _late())))
    hooks["during_coder_start"] = lambda: look("code")
    hooks["during_open_pr"] = lambda db, task: look("pr")
    run = stage_c_runner.run
    def claimed(*a, **kw):   # consumed, with the run's lease reserved in the same commit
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


def test_crash(life):
    db, engine, task, look, decide, seen = life
    with pytest.raises(Killed):
        worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look, kill=True)}, SPECS)
    db.rollback()
    db.close()                                             # the attempt died; its run is still STARTED
    assert seen[-1] == ("review", ARM) and decide(_late()) == ARM
    owner = db.query(models.AgentRun).one().tool_calls["owner"]
    assert owner["token"] == worker._held[1] and owner["ino"] == worker._held[2] and owner["pid"] == os.getpid()
    with Session(engine) as fresh:   # the same worker's next tick: the exception escaped, nothing executes the run
        assert worker.recover_stale(fresh) == ["TASK-0100"]
        run = fresh.query(models.AgentRun).one()
        assert run.status == enums.AgentRunStatus.FAILED and run.tool_calls["interrupted"] is True
        assert run.tool_calls["recovered_by"] == {"proof": "own_process_idle", "token": owner["token"],
                                                  "ino": owner["ino"]}
        assert "holder" not in fresh.get(models.ControlState, LEASE).value
    gone(worker._held[4])                                  # the worker exits: its own owner file is free
    worker._held = None
    with Session(engine) as fresh:
        assert worker.recover_stale(fresh, boot=True) == []
        assert not os.listdir(stage_c_worker.jobs_root() / ".control/worker-owner/owners")   # collected after commit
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


def _owned():
    """An owner lock taken as a separate owner process would (its own open file description), plus the record that
    process wrote on its run."""
    slot, token, ino, ctime, fd = worker._take_owner_lock()
    return {"slot": slot, "token": token, "ino": ino, "ctime": ctime, "pid": os.getpid()}, fd


KEEP = "live child slot miss swap link sym mode old none".split()


@pytest.mark.parametrize("group", ["gone", "kid", "keep"])
def test_owner(monkeypatch, tmp_path, group):
    for case in KEEP if group == "keep" else ["gone", "self"] if group == "gone" else [group]:   # one id for the kept cases (the PASSED-line byte budget)
        try:
            _owner_case(monkeypatch, tmp_path / case, case)
        except AssertionError as exc:
            raise AssertionError(f"case {case}: {exc}") from exc
        finally:
            if worker._held is not None:   # each case is its own recovering worker process
                os.close(worker._held[4])
                worker._held = None


def _owner_case(monkeypatch, tmp_path, case):
    """A 5-minute-old STARTED run with its live lease keeps the decision ARM. The daemon's boot pass recovers it at once
    only on proof its owner is gone: that owner's own lock file (same inode and ctime) can be flock'ed now. Proven:
    gone (crash, compose force-recreate, arm/disarm replacement, restart and reboot all end the owner process and
    drop its lock; pid reuse is irrelevant, the record's pid is this live process), self (this worker's own token
    between attempts: an exception escaped its attempt) and kid (a separate process, as in
    another container on this host, killed). Kept, with the age rule: a live owner in another open file description
    (live: a concurrent `--once`) or process (child), another host's or an older slot
    (slot), a missing (miss), replaced while the owner lives (swap) or hard-linked (link) lock file, a symlinked (sym) or group-writable
    (mode) owner directory, an old-format (old) or unrecorded (none) owner."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    root = stage_c_worker.jobs_root()
    os.chmod(root, 0o755)
    owners = root / ".control/worker-owner/owners"
    child = None
    if case in ("old", "none"):
        owner = None if case == "none" else {"boot": "boot-1", "ns": "pid:[1]", "container": "1" * 64, "pid": 7,
                                             "start": 5}
    elif case in ("child", "kid"):
        import subprocess
        import sys
        worker.process_owner()   # the daemon's own lock creates the slot first
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); from app import worker; "
                "o = worker.process_owner(); print(json.dumps(o), flush=True); sys.stdin.read()")
        child = subprocess.Popen([sys.executable, "-c", code, os.getcwd()], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True, env={**os.environ, "STAGE_C_JOBS_ROOT": str(root)})
        owner = json.loads(child.stdout.readline())   # barrier: printed only after its flock
        assert owner.get("token"), owner
        if case == "kid":
            child.kill()
            child.wait()                                  # its descriptors are closed once wait returns
    elif case == "self":
        owner = worker.process_owner()
    else:
        owner, fd = _owned()
        lock = owners / f"{owner['token']}.lock"
        if case not in ("live", "swap"):   # swap: replaced while its owner lives (a freed inode may be reused)
            gone(fd)
        if case == "slot":
            owner["slot"] = "f" * 32
        elif case == "miss":
            lock.unlink()
        elif case == "swap":
            lock.unlink()
            lock.write_text("")
        elif case == "link":
            os.link(lock, owners / "extra")
        elif case == "sym":
            (root / ".control/worker-owner").rename(root / ".control/real")
            (root / ".control/worker-owner").symlink_to(root / ".control/real")
        elif case == "mode":
            os.chmod(owners, 0o770)
    recovered = case in ("gone", "kid", "self")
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
    try:
        assert stage_c_arm.decide(db, SHA_A, _late()) == ARM
        assert worker.recover_stale(db) == ([task.key] if recovered else [])   # decided by the owner on every pass
        assert worker.recover_stale(db, boot=True) == []
    finally:
        if child and child.poll() is None:
            child.kill()
            child.wait()
    if recovered:
        assert run.status == enums.AgentRunStatus.FAILED and "holder" not in db.get(models.ControlState, LEASE).value
        assert run.tool_calls["recovered_by"]["proof"] == ("own_process_idle" if case == "self" else "owner_lock_free")
        assert stage_c_arm.decide(db, SHA_A) == SPENT
    else:
        assert run.status == enums.AgentRunStatus.STARTED and db.get(models.ControlState, LEASE).value["run_id"] == run.id
        assert stage_c_arm.decide(db, SHA_A, _late()) == ARM


def test_retry(monkeypatch, tmp_path):
    """A boot recovery whose transaction fails is retried on the next tick with the same proof: the owner's lock file
    is removed only after its run's recovery committed."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    os.chmod(stage_c_worker.jobs_root(), 0o755)
    owner, fd = _owned()
    gone(fd)
    task = write_task(db, status=enums.TaskStatus.IN_PROGRESS)
    db.add(models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude",
                           status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True, "owner": owner},
                           started_at=worker._now() - timedelta(minutes=5)))
    db.commit()
    real = stage_c_worker.recover_interrupted
    def fail(*a, **kw):
        raise RuntimeError("database went away")
    monkeypatch.setattr(stage_c_worker, "recover_interrupted", fail)
    with pytest.raises(RuntimeError):
        worker.recover_stale(db, boot=True)
    db.rollback()
    monkeypatch.setattr(stage_c_worker, "recover_interrupted", real)
    assert worker.recover_stale(db, boot=True) == [task.key]


@pytest.mark.parametrize("owner", ["held", "unknown", "beat"])
def test_aged(monkeypatch, tmp_path, owner):
    """A Stage C run older than the hour with its lease. Its owner alive (lock held): never recovered, on any pass,
    and its lease stays with it (a run may outlive the hour; its lease is renewed before review and publication).
    Its owner unknown (an old-format record): the age rule recovers the run, but its lease is not released: it
    expires by its own TTL, as before owners were recorded. beat: an unknown owner whose run still beats (its agent's
    heartbeat after the run began, within RUN_MAX_AGE) is kept: the one fallback for an owner the lock cannot prove."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    os.chmod(stage_c_worker.jobs_root(), 0o755)
    record, fd = _owned() if owner == "held" else ({"boot": "boot-1", "ns": "pid:[1]", "pid": 7}, None)
    try:
        task = write_task(db, status=enums.TaskStatus.IN_PROGRESS)
        run = models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude",
                              status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True, "owner": record},
                              started_at=worker._now() - timedelta(minutes=90 if owner == "beat" else 120))
        if owner == "beat":
            db.get(models.Agent, task.assigned_agent_id).last_heartbeat_at = worker._now()
        db.add(run)
        db.flush()
        stage_c.acquire(db, stage_c_worker.REPOSITORY, f"stage-c-runner:{task.key}", timedelta(hours=1),
                        run_id=run.id)
        db.commit()
        want = [] if owner in ("held", "beat") else [task.key]
        assert worker.recover_stale(db) == want and worker.recover_stale(db, boot=True) == []
        db.refresh(run)
        assert run.status == (enums.AgentRunStatus.FAILED if want else enums.AgentRunStatus.STARTED)
        assert db.get(models.ControlState, LEASE).value["run_id"] == run.id   # the lease is never taken from it
    finally:
        if fd is not None:
            gone(fd)


def _stage_c_run(db, task, owner, *, age=timedelta(minutes=5)):
    run = models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude",
                          status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True, "owner": owner},
                          started_at=worker._now() - age)
    db.add(run)
    db.flush()
    return run


@pytest.mark.parametrize("state", ["queued", "claimed", "running", "stale", "newer"])
def test_quiesce(monkeypatch, tmp_path, state):
    """Recovery of a dead owner's run first fences the host launcher under its launch lock: a request not yet
    started, queued or already claimed by the launcher, is cancelled (cancel.json) so it can never be admitted after
    the run ended; a coder the host already started (started.json, no result) keeps the run until its result is in,
    but not past LEASE_TTL from that start (stale: its launcher died, as on a host reboot, and no result will come),
    with one Desk event per kept run. newer: the job directory belongs to a newer run of the task (Codex v17 #2):
    fenced only under the task lock for the task's newest run, so the newer attempt's request is never cancelled."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    os.chmod(stage_c_worker.jobs_root(), 0o755)
    owner, fd = _owned()
    gone(fd)
    task = write_task(db, status=enums.TaskStatus.IN_PROGRESS)
    run = _stage_c_run(db, task, owner)
    if state == "newer":
        db.add(models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude",
                               status=enums.AgentRunStatus.FAILED, tool_calls={"stage_c": True}))
    db.commit()
    job = stage_c_worker.jobs_root() / task.key
    (job / "done").mkdir(parents=True)
    (job / ("request.claimed.json" if state == "claimed" else "request.json")).write_text("{}")
    if state in ("running", "stale"):
        (job / "done/started.json").write_text("")
    if state == "stale":
        old = time.time() - stage_c_worker.LEASE_TTL.total_seconds() - 60
        os.utime(job / "done/started.json", (old, old))
    assert worker.recover_stale(db) == ([] if state == "running" else [task.key])
    db.refresh(run)
    if state == "newer":
        assert run.status == enums.AgentRunStatus.FAILED and (job / "request.json").exists()
        assert not (job / "cancel.json").exists()
    elif state == "stale":
        assert run.status == enums.AgentRunStatus.FAILED
    elif state != "running":
        assert run.status == enums.AgentRunStatus.FAILED
        assert (job / "cancel.json").exists() and not (job / "request.json").exists()
    else:
        assert run.status == enums.AgentRunStatus.STARTED and not (job / "cancel.json").exists()
        assert worker.recover_stale(db) == []
        assert db.query(models.Event).filter(models.Event.payload["title"].as_string().contains("kept")).count() == 1
        (job / "done/result.json").write_text("{}")   # the admitted coder ended: now it can be recovered
        assert worker.recover_stale(db) == [task.key]


def test_lease_run(monkeypatch, tmp_path):
    """A live lease is never rotated away from its run: another run of the same task gets none; the same run may
    take it again; an expired one is free."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    repo, holder, ttl = stage_c_worker.REPOSITORY, "stage-c-runner:TASK-0100", timedelta(hours=1)
    first = stage_c.acquire(db, repo, holder, ttl, run_id=1)
    assert first is not None and stage_c.acquire(db, repo, holder, ttl, run_id=2) is None
    assert stage_c.acquire(db, repo, holder, ttl, run_id=1) == first + 1
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    assert stage_c.acquire(db, repo, holder, ttl, now=later, run_id=2) is not None
    # Codex v17 #6: never across run-bound and unbound while live; legacy frees only an unbound lease
    assert stage_c.acquire(db, repo, holder, ttl, now=later) is None
    legacy = type("T", (), {"key": "TASK-0100"})()
    stage_c_worker._release_task_lease(db, legacy, True)
    assert db.get(models.ControlState, LEASE).value.get("run_id") == 2          # bound: left to its owner and TTL
    unbound = stage_c.acquire(db, repo, holder, ttl, now=later + timedelta(hours=2))
    assert unbound and stage_c.acquire(db, repo, holder, ttl, now=later + timedelta(hours=2), run_id=3) is None
    stage_c_worker._release_task_lease(db, legacy, True)
    assert "holder" not in db.get(models.ControlState, LEASE).value


def test_busy_spends_nothing(life):
    """A repository busy under another run's live lease: the attempt is refused before any authority is spent; the
    task goes back to READY with its one-task grant still unconsumed. The only row is E5's no-progress record: a
    FAILED capacity-only run with no owner, nothing reserved or started."""
    db, _, task, look, decide, seen = life
    stage_c.acquire(db, stage_c_worker.REPOSITORY, "stage-c-runner:TASK-0999", timedelta(hours=1), run_id=999)
    db.commit()
    out = worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look)}, SPECS)
    db.refresh(task)
    assert out.get("verdict") in (None, "LEASE_BUSY") and task.status == enums.TaskStatus.READY, out
    assert control.consume_pilot_authorization(db, task.key, SHA_A, 4242) is None   # still unspent
    runs = db.query(models.AgentRun).all()
    assert len(runs) == 1 and runs[0].status == enums.AgentRunStatus.FAILED and worker._capacity_only(runs[0])
    assert "owner" not in runs[0].tool_calls and runs[0].ended_at is not None


def test_kept_owner(life, monkeypatch):
    """A run that ends keeps its owner record through its final commit (crash recovery needs it until then)."""
    db, _, task, look, decide, seen = life
    worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look)}, SPECS)
    run = db.query(models.AgentRun).one()
    assert run.tool_calls["owner"]["token"] == worker._held[1]


def test_gc_recheck(monkeypatch, tmp_path):
    """Owner-file GC re-reads STARTED runs after taking the file locks: a run committed after its first read (its owner
    then died) keeps the file its recovery needs."""
    from tests.test_stage_c_worker import fully_accepted
    db = fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    os.chmod(stage_c_worker.jobs_root(), 0o755)
    owner, fd = _owned()
    gone(fd)
    task = write_task(db, status=enums.TaskStatus.IN_PROGRESS)
    real = worker._started_owner_tokens
    calls = []
    def late(db):   # first read: the run is not committed yet; the re-check sees it
        calls.append(1)
        if len(calls) == 1:
            return real(db)
        _stage_c_run(db, task, owner)
        db.commit()
        return real(db)
    monkeypatch.setattr(worker, "_started_owner_tokens", late)
    worker._gc_owner_locks(db)
    assert (stage_c_worker.jobs_root() / ".control/worker-owner/owners" / f"{owner['token']}.lock").exists()
    monkeypatch.setattr(worker, "_started_owner_tokens", real)
    assert worker.recover_stale(db) == [task.key]


@pytest.mark.parametrize("stage", ["IMPLEMENTING", "repair", "pid"])
def test_unknown_lease(stage):
    """A recorded (modern) owner that cannot be verified here: the age rule ends the run and the task, but the lease
    is not freed by holder name, in the abandon branch nor the CI-repair branch: it expires by its own TTL. pid: an
    owner recorded without a lock (process_owner() could not take one) is still not a legacy run."""
    from tests.test_stage_c_worker import _db, interrupted, interrupted_repair
    db = _db()
    task, run = interrupted(db, "IMPLEMENTING") if stage == "IMPLEMENTING" else interrupted_repair(db, "IMPLEMENTING")
    run.tool_calls = {**run.tool_calls, "owner": {"pid": 7} if stage == "pid" else
                      {"slot": "f" * 32, "token": "a" * 32, "ino": 1, "ctime": 1}}
    db.commit()
    before = dict(db.get(models.ControlState, LEASE).value)
    assert worker.recover_stale(db) == [task.key]
    db.refresh(run)
    assert run.status == enums.AgentRunStatus.FAILED and db.get(models.ControlState, LEASE).value == before


def test_token(life, monkeypatch):
    """Codex v17 #7: the run's reserved token goes through the runner: renewed, never rotated, and not released after
    a checks failure; the attempt's final commit releases it."""
    db, _, task, look, decide, seen = life
    leases, real = [], stage_c_runner.run
    def run(*a, **kw):
        leases.append(dict(db.get(models.ControlState, LEASE).value))
        out = real(*a, **kw)
        leases.append(dict(db.get(models.ControlState, LEASE).value))
        return out
    monkeypatch.setattr(stage_c_runner, "run", run)
    monkeypatch.setattr(stage_c_runner, "launcher_checks", lambda repo, **kw: lambda d: {"passed": False,
                                                                                         "summary": "1 failed"})
    out = worker.run_once(db, {"claude": Reviewer("claude"), "codex": Probe("codex", look)}, SPECS)
    assert out["verdict"] == "CHECKS_FAILED", out
    before, after = leases
    assert after["token"] == before["token"] and after["run_id"] == before["run_id"] == out["run_id"]
    assert "holder" not in db.get(models.ControlState, LEASE).value


def test_slot(monkeypatch, tmp_path):
    """Codex v17 #5: a slot left with two links (a creator killed between link and unlink) or a creator's leftover is
    repaired under the init lock, the slot id kept; GC leaves a young unpublished owner file to its creator."""
    from tests.test_stage_c_worker import fully_accepted
    fully_accepted(monkeypatch, tmp_path / "jobs", SHA_A)
    os.chmod(stage_c_worker.jobs_root(), 0o755)
    dev, slot_dir, owners = worker._owner_dirs(create=True)
    try:
        sid = worker._slot(slot_dir, dev, create=True)
        os.link("slot", ".slot-dead", src_dir_fd=slot_dir, dst_dir_fd=slot_dir)
        with pytest.raises(ValueError):
            worker._slot(slot_dir, dev, create=False)
        assert worker._slot(slot_dir, dev, create=True) == sid
        os.close(os.open(".tmp-" + "b" * 32, os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=owners))
    finally:
        os.close(slot_dir)
        os.close(owners)
    from tests.test_stage_c_worker import _db
    worker._gc_owner_locks(_db())
    assert (stage_c_worker.jobs_root() / ".control/worker-owner/owners" / (".tmp-" + "b" * 32)).exists()


def test_main():
    """Codex v17 #4: `python -m app.worker` (the image's CMD) and Stage C's `from app import worker` are one module, so
    the owner lock the loop checks (OWN_IDLE) is the one each run records."""
    import subprocess
    import sys
    code = ("import runpy, sys; sys.argv = ['app.worker', '--help']\n"
            "try:\n    runpy.run_module('app.worker', run_name='__main__', alter_sys=True)\nexcept SystemExit:\n    pass\n"
            "from app import stage_c_worker, worker; print(worker.__name__, worker.process_owner is "
            "sys.modules['app.worker'].process_owner)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=os.getcwd())
    assert out.stdout.strip().splitlines()[-1] == "__main__ True", out.stderr[-2000:]
