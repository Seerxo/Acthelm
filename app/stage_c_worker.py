"""Worker glue for the existing Stage C runner, CI and verification functions.

No container, importer, reviewer or lifecycle implementation lives here.
"""
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from app import (audit, control, coder_source, enums, models, project_profiles, providers, repo_guardian,
                 repo_guardian_github, stage_c, stage_c_ci, stage_c_credential_boundary, stage_c_scope, stage_c_handoff,
                 stage_c_merge_gate, stage_c_runner, stage_c_verify)
from app.redact import redact

REPOSITORY = "seerxo/acthelm"
POLICY = Path(__file__).resolve().parents[1] / "agents/repository_guardian.yaml"
# The DEFAULT profile content (agents/stage_c_profiles.yaml lists the same files). No longer a gate: the write scope is the
# repository profile plus the task's own paths, both under stage_c_scope.HARD_DENY. Kept so older callers keep importing it.
CODE_FILES = {"app/goals.py", "app/metrics_store.py", "app/packaging.py"}
# What each provider may do in Stage C. Codex cannot code: its own sandbox (bubblewrap) cannot start
# inside the hardened coder container, and the founder declined loosening it (2026-10-07). Giving
# Codex the capability later is a change to this table, not to the worker.
CAN_CODE = ("claude",)
CAN_REVIEW = ("claude", "codex")
# Error prefix of a task whose CI repair was interrupted: BLOCKED for the founder, its PR still reconciled.
REPAIR_INTERRUPTED = "REPAIR_INTERRUPTED:"


def recorded_coder(imp):
    """Who wrote the diff under review: the diff is never re-coded, so review resumes with this."""
    return next((h["evidence"].get("coder") for h in reversed(imp.get("history", []))
                 if h["stage"] == "TESTING"), CAN_CODE[0])


def provider_gate(task, usable, db=None):
    """Coding needs one usable coder; review needs a different usable reviewer. They are separate
    waits: a diff already written must not be re-coded just because the reviewer is out."""
    names = {p.name for p in usable}
    imp = (task.context or {}).get("improvement") or {}
    if imp.get("stage") == "INDEPENDENT_REVIEW":
        if db is not None and stage_c_runner.approved_review(db, task):
            return None
        coder = recorded_coder(imp)
        return None if any(n != coder and n in CAN_REVIEW for n in names) else "stage_c_reviewer_unavailable"
    return None if names & set(CAN_CODE) else "stage_c_coder_unavailable"
SAFE_FILES = CODE_FILES | {"tests/test_goals.py", "tests/test_metrics.py", "tests/test_packaging.py"}
ACCEPTANCE_CHECKS = {"image_build", "egress", "launcher", "permissions", "direct_egress_blocked",
                     "github_blocked", "random_hosts_blocked", "provider_hosts", "claude_edit",
                     "codex_review_probe", "offline_checks", "credential_isolation"}
RUNTIME_READINESS_KEY = "stage-c-runtime-readiness"
RUNTIME_READINESS_MAX_AGE = timedelta(minutes=15)
PUBLICATION_PROBES = 3
PUBLICATION_COOLDOWN = timedelta(minutes=5)
REFRESH_DRY_RUN_COOLDOWN = timedelta(minutes=15)


def jobs_root():
    return Path(os.environ.get("STAGE_C_JOBS_ROOT", "/srv/company-coder/jobs"))


def mirror_path():
    return jobs_root() / ".control/sez-company.git"


def delivery_root():
    """Durable delivery bundles: outside the job tree that discard() removes (STAGE_C_DELIVERY_ROOT overrides)."""
    return Path(os.environ.get("STAGE_C_DELIVERY_ROOT", str(jobs_root().parent / "delivery")))


def admission(db, task, read_only=False):
    ctx = task.context if isinstance(task.context, dict) else {}
    # B5: an import is stored without `autonomous` (its content digest excludes it, and a previous worker must never
    # claim it); its opt-in is its durable, founder-released import record, checked fresh (runnable_import). The
    # execution lease gates writes only: read-only tracking of published work (reconcile) needs just the record.
    record = stage_c_handoff.import_record(db, task) if read_only else None
    opted_in = ctx.get("autonomous") is True or (bool(record and record[1]) if read_only   # an intact record only
                                                  else stage_c_handoff.runnable_import(db, task))
    if not opted_in or task.risk_level != enums.RiskLevel.LOW or task.approval_required:
        return "needs_human_gate"
    if ctx.get("write") is not True:
        return "stage_c_scope_refused"
    project = db.get(models.Project, task.project_id) if task.project_id else None
    if not project or project.status != enums.ProjectStatus.ACTIVE:
        return "stage_c_project_not_active"
    unit = db.get(models.BusinessUnit, project.business_unit_id) if project.business_unit_id else None
    if unit and unit.status != enums.BusinessUnitStatus.ACTIVE:
        return "business_unit_not_active"
    try:
        profile = project_profiles.for_task(db, task)
    except Exception:
        return "stage_c_profile_unknown"
    if profile is None:
        return "stage_c_repository_refused"
    if not profile["write_authorized"]:
        return "stage_c_repository_read_only"
    repository = profile["repository"]
    if repository != REPOSITORY or profile["execution_profile"] != "sez-company":
        return "stage_c_execution_profile_unsupported"
    profile_paths = set(profile["allowed_paths"])
    if stage_c_scope.profile_refused(profile["allowed_paths"]):
        return "stage_c_profile_unknown"
    try:
        policy = repo_guardian_github.load_policy(POLICY)
    except Exception:
        return "stage_c_policy_unknown"
    if repository != REPOSITORY or repository not in policy["repositories"]:
        return "stage_c_repository_refused"
    if policy["branches"].get(repository) != profile["target_branch"]:
        return "stage_c_branch_refused"
    return "stage_c_scope_refused" if scope_refused(ctx.get("stage_c"), profile_paths) else None


_SCOPE_PATH = re.compile(r"(app|tests)(/[a-z0-9_]+)+\.py")


def _scope_path(p) -> bool:
    """A repository path as a plain identifier path (app/... or tests/..., lowercase words, .py) that a secret
    scanner leaves unchanged: never free text, a credential or a value hidden in a path-shaped string."""
    return isinstance(p, str) and _SCOPE_PATH.fullmatch(p) is not None and coder_source._safe_path(p) \
        and redact(p) == p


def scope_refused(scope, profile_paths) -> bool:
    """A task's `context.stage_c` is refused: write paths outside the repository profile (`profile_paths`: files or
    directory prefixes) or hard-denied (stage_c_scope.HARD_DENY), or read-only context that is not."""
    paths = scope.get("paths") if isinstance(scope, dict) else None
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 20
            or not all(stage_c_scope.path_allowed(p, profile_paths) for p in paths) or len(set(paths)) != len(paths)
            or not {"paths"} <= set(scope) <= {"paths", "context"}):
        return True
    # Read-only context: any safe repository file the coder may read; never write scope (run() refuses edits).
    context = scope.get("context", [])
    return (not isinstance(context, list) or len(context) > stage_c_runner.MAX_CONTEXT_FILES
            or len(paths) + len(context) > 20     # coder_source exports at most 20 files in all
            or not all(_scope_path(p) and p not in paths for p in context)
            or len(set(context)) != len(context))


def task_paths() -> list[str]:
    """What a Stage C code task may name as its write scope: the current executor profile's allowed paths (files or
    directory prefixes), each still checked against the hard-deny set (stage_c_scope)."""
    try:
        executor = project_profiles.current_executor(project_profiles.load(), REPOSITORY, "sez-company")
    except Exception:
        return []
    return stage_c_scope.allow_patterns() if executor else []


def delivery_commit(task, job, diff: bytes, worktree: Path) -> str:
    """B5 first delivery: the reviewed change as ONE local commit on task/<KEY> whose parent is the base and whose tree
    is exactly base + the approved diff (publish's own checks); pushed only by stage_c_runner.publish under the founder's
    publication grant for exactly this commit (stage_c_handoff.publication_denial). Its SHA is the delivery commit the merge
    gate binds the founder's PR head to (stage_c_handoff.merge_denial). A re-run finds the same single commit. Any
    mismatch raises (RUNTIME_ERROR: the founder inspects)."""
    git = stage_c_runner._git
    _, _, message = stage_c_runner._public_text(task.key, task.context["improvement"]["approval"])
    if stage_c_runner._outgoing_credentials(diff):
        raise ValueError("the approved diff adds a credential-shaped line")
    with tempfile.TemporaryDirectory(prefix="stage-c-index-") as tmp:
        index = os.path.join(tmp, "index")
        git(worktree, "read-tree", job.base, index=index)
        git(worktree, "apply", "--cached", "--whitespace=nowarn", stdin=diff, index=index)
        expected = git(worktree, "write-tree", index=index)
    # The delivery tree differs from the base only in the task's granted files, none of them hard-denied.
    touched = [p for p in git(worktree, "diff-tree", "-r", "--name-only", "--no-renames", job.base, expected).split("\n") if p]
    granted = set(((task.context or {}).get("stage_c") or {}).get("paths") or [])
    if not touched or stage_c_scope.outside(touched, granted):
        raise ValueError("the delivery tree changes files outside the granted write scope")
    git(worktree, "add", "-A")
    if git(worktree, "symbolic-ref", "--short", "HEAD") != f"task/{task.key}" or git(worktree, "write-tree") != expected:
        raise ValueError(f"worktree is not task/{task.key} at base + the approved diff")
    if git(worktree, "rev-parse", "HEAD") == job.base:
        git(worktree, "commit", "-q", "--no-verify", "-m", message)
    head = git(worktree, "rev-parse", "HEAD")
    if (git(worktree, "rev-list", "--parents", "-n", "1", head).split() != [head, job.base]
            or git(worktree, "rev-parse", f"{head}^{{tree}}") != expected):
        raise ValueError("the delivery commit is not the single reviewed change")
    return head


def pr_closer():
    """R4a-2b cleanup: closes the open PRs this service opened on a withdrawn import's task branch."""
    head = repo_guardian_github.publish_repository(repo_guardian_github.load_policy(POLICY), REPOSITORY)
    return stage_c_runner.gh_pr_closer(REPOSITORY, "main", head)


def pr_lister():
    """R4a-2b, production: every PR of a task branch (stage_c_handoff.verify_cleanup)."""
    head = repo_guardian_github.publish_repository(repo_guardian_github.load_policy(POLICY), REPOSITORY)
    return stage_c_runner.gh_pr_lister(REPOSITORY, "main", head)


def publication_role() -> tuple[str, str]:
    """GitHub's answer, right now, for the worker token's role on the upstream repository (PASS = read-only).
    With a separate PR token (GH_PR_TOKEN), it must be read-only upstream too: it may open PRs, never push or merge."""
    role = stage_c_credential_boundary.upstream_role(repository=REPOSITORY)
    pr_token = os.environ.get("GH_PR_TOKEN")
    if role[0] != "PASS" or not pr_token:
        return role
    pr_role = stage_c_credential_boundary.upstream_role({**os.environ, "GH_TOKEN": pr_token}, repository=REPOSITORY)
    return pr_role if pr_role[0] != "PASS" else role


def launcher_cooling(db) -> bool:
    """Stage C's launcher refused recently: no new coder claim until the cooldown ends. Checked only at the claim
    gate, never in admission(), which also routes hand-offs and reconciles PRs that never touch the launcher."""
    from app import worker  # late: worker imports this module
    cooling = worker._cooldowns(db).get(LAUNCHER_COOLDOWN_KEY)
    return bool(cooling) and datetime.fromisoformat(cooling["until"]) > worker._now()


def runtime_ready(db, now: datetime | None = None) -> bool:
    """The watchdog's host preflight is a short-lived fail-closed admission proof."""
    row = db.get(models.ControlState, RUNTIME_READINESS_KEY)
    value = row.value if row and isinstance(row.value, dict) else {}
    sha = os.environ.get("COMPANY_OS_GIT_SHA", "")
    try:
        checked_at = datetime.fromisoformat(str(value.get("checked_at", "")).replace("Z", "+00:00"))
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    now = now or datetime.now(timezone.utc)
    return (row is not None and row.updated_by == "watchdog" and value.get("ready") is True
            and value.get("source_sha") == sha
            and -timedelta(minutes=1) <= now - checked_at <= RUNTIME_READINESS_MAX_AGE)  # not future-dated


def host_ready(db):
    """The database-backed half of ready(): founder host acceptance, a supported profile and a fresh watchdog
    preflight, all bound to this deployed source. Any process can check it (the API does, before a founder makes a
    code-writing task READY); the control plane (coder workspace, GitHub token) only exists in the worker."""
    # Founder acceptance through the verified identity (control.accept_host), never a row that only names "founder".
    if not control.acceptance_valid(db, os.environ.get("COMPANY_OS_GIT_SHA", "")):
        return "stage_c_host_not_accepted"
    try:
        profiles = project_profiles.load()
        executor = project_profiles.current_executor(profiles, REPOSITORY, "sez-company")
    except Exception:
        return "stage_c_profile_unknown"
    if executor is None or stage_c_scope.profile_refused(executor["allowed_paths"]):
        return "stage_c_profile_not_supported"
    if not runtime_ready(db):
        return "stage_c_runtime_not_ready"
    return None


def ready(db):
    """Founder attestation plus fresh host preflight tied to this deployed source, and the worker's control plane."""
    reason = host_ready(db)
    if reason:
        return reason
    if (not jobs_root().is_dir() or not os.access(jobs_root(), os.W_OK)
            or not mirror_path().is_dir() or not all(shutil.which(b) for b in ("git", "gh"))
            or not os.environ.get("GH_TOKEN")):
        return "stage_c_control_plane_not_ready"
    return None


LEASE_TTL = timedelta(hours=1)   # bounds one silent hang; recover_stale's Stage C window is the same hour


def release_run_lease(db, run) -> None:
    """Release the repository lease if `run` holds it (its recorded run id), whatever its token is now. Lock order as
    everywhere: the caller holds the task row, then the lease row."""
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == stage_c.lease_key(REPOSITORY))
                    .with_for_update().execution_options(populate_existing=True))
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    if type(value.get("run_id")) is int and value["run_id"] == run.id:
        stage_c.release(db, REPOSITORY, value["token"])


def recover_interrupted(db, task, run, *, release_lease: bool = False, legacy: bool = False):
    """A Stage C run whose worker died (restart, crash, disarm) is an infrastructure interruption,
    not a coding failure: no retry is spent, nothing is published, no model is called and no job
    artifact is deleted. Before review the attempt is ABANDONED (its bytes and base are unproven);
    only an exact tested fingerprint at INDEPENDENT_REVIEW may resume, because review() re-checks it.
    A CI repair of an already published PR is never abandoned: it is BLOCKED (REPAIR_INTERRUPTED) with
    its PR still reconciled, and nothing is re-coded until the founder decides."""
    from app import worker
    run.error = ("worker lost the Stage C run (restart, crash or disarm) before it finished; "
                 "infrastructure interruption, not a coding or test failure")
    run.tool_calls = {**(run.tool_calls or {}), "interrupted": True}
    if release_lease:   # only on proof its owner is gone: a live owner's lease is never taken from it
        release_run_lease(db, run)
    if not task or task.status != enums.TaskStatus.IN_PROGRESS:
        return
    imp = (task.context or {}).get("improvement") or {}
    stage = imp.get("stage")
    history = imp.get("history") or []
    before = {"status": task.status.value, "error": task.error, "stage": stage}
    task.error = run.error
    if stage in (None, "INDEPENDENT_REVIEW"):
        task.status = enums.TaskStatus.READY
    elif stage in ("PR_OPEN", "CI", "READY_TO_MERGE", "MERGED", "VERIFYING"):
        task.status = enums.TaskStatus.REVIEW  # published: reconcile() owns it, never abandon a PR
    elif published_pr(task) is not None:
        # A CI repair of an already open PR. Abandoning it would cancel the task and orphan the PR (reconcile
        # never looks at CANCELLED). Re-coding automatically could repeat a model call whose result is unknown.
        # So: BLOCKED for the founder, the PR still tracked by reconcile (merge/close), nothing rewritten.
        task.status = enums.TaskStatus.BLOCKED
        task.error = (f"{REPAIR_INTERRUPTED} worker lost a CI repair of {published_pr(task)['pr']} at {stage}; "
                      "the PR stays tracked. Inspect and discard the job directory, then set READY to retry.")
        _release_task_lease(db, task, legacy)
    else:
        def seen(key):
            return next((h["evidence"][key] for h in reversed(history) if h.get("evidence", {}).get(key)), None)
        stage_c.advance(db, task, "ABANDONED", "company-worker", {
            "reason": "worker_restart_before_stage_c_completion", "run_id": run.id, "last_stage": stage,
            "base": seen("base"), "fingerprint": seen("fingerprint"),
            "source_sha": os.environ.get("COMPANY_OS_GIT_SHA")})
        task.status = enums.TaskStatus.CANCELLED
        task.completed_at = worker._now()
        _release_task_lease(db, task, legacy)
    # Its own row, not "task.status": merge_recovery_block reads a "task.status" BLOCKED row as a founder decision.
    audit.record(db, actor="company-worker", action="task.stage-c.interrupted", entity_type="task",
                 entity_key=task.key, reason=task.error, before=before,
                 after={"status": task.status.value, "error": task.error,
                        "stage": ((task.context or {}).get("improvement") or {}).get("stage"), "run_id": run.id},
                 task_id=task.id)
    worker._event(db, "TASK_FAILED", enums.Severity.MEDIUM,
                  f"{task.key} Stage C attempt interrupted at {stage}; retry not spent",
                  task=task, detail=run.error)


def _release_task_lease(db, task, legacy: bool) -> None:
    """A run from before owners were recorded (legacy) is recovered as before: its task's lease is freed by holder
    name (those leases carry no run id). Any other run's lease is released only by release_run_lease, on proof its
    owner is gone; otherwise it expires by its own TTL."""
    if not legacy:
        return
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == stage_c.lease_key(REPOSITORY))
                    .with_for_update().execution_options(populate_existing=True))
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    # Only an unbound lease (no run id: taken before leases were run-bound) is freed by holder name.
    if value.get("holder") == f"stage-c-runner:{task.key}" and "run_id" not in value:
        stage_c.release(db, REPOSITORY, value["token"])


JOB_UNFINISHED = "STAGE_C_JOB_UNFINISHED:"


def quiesce_job(task) -> str | None:
    """Before recovery ends a Stage C run: under the job's launch lock (the one the host launcher takes before it
    starts a coder or checks container), a request not yet started is cancelled (cancel.json, request removed), so
    the launcher can never admit it after its run ended: queued (request.json) or already claimed by the launcher
    (request.claimed.json, which it re-checks for cancel.json under this lock before it starts). A request the host
    already started, with no result yet, may still have its container running: the run is kept, but only within
    LEASE_TTL of that start (a coder or checks container is bounded far below it; a start whose launcher and container
    died, as on a host reboot, never writes a result). Returns why the run is kept; None when it is safe to recover."""
    job_dir = jobs_root() / task.key if task is not None else None
    if job_dir is None or not job_dir.is_dir():
        return None
    try:
        fd = stage_c_runner._launch_lock(job_dir, stage_c_runner.LAUNCH_LOCK_TIMEOUT)
    except (OSError, TimeoutError):
        return "launch_lock_busy"
    try:
        started, done = job_dir / "done/started.json", (job_dir / "done/result.json").exists()
        if started.exists() and not done:
            age = time.time() - started.stat().st_mtime
            return "coder_running" if age < LEASE_TTL.total_seconds() else None
        if not started.exists() and ((job_dir / "request.json").exists()
                                     or (job_dir / "request.claimed.json").exists()):
            (job_dir / "cancel.json").write_text("cancelled: its Stage C run was recovered")
            (job_dir / "request.json").unlink(missing_ok=True)
        return None
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _stall_if_no_progress(db, task, run) -> None:
    """E5: every no-progress wait is bounded; the founder decides when it is worth trying again."""
    from app import worker
    if (task.status == enums.TaskStatus.READY and worker._capacity_only(run)
            and worker._trailing_no_progress(db, task.id, exclude=run.id) >= worker.MAX_NO_PROGRESS_RUNS - 1):
        run.tool_calls = {**(run.tool_calls or {}), "stalled": True}
        task.status = enums.TaskStatus.BLOCKED
        task.error = (f"STALLED: {worker.MAX_NO_PROGRESS_RUNS} attempts in a row made no progress (provider capacity, "
                      "no independent reviewer, publication or lease wait); check providers and the task, then set READY")


def unfinished_job(task) -> bool:
    """A coding attempt must not start while the task's job directory holds an unfinished launcher request."""
    root = jobs_root() / task.key
    return root.exists() and ((root / "request.json").exists() or not (root / "done/result.json").exists())


def execute(db, task, spec, usable):
    """One bounded attempt, delegating every Stage C operation to its existing function."""
    from app import worker  # worker owns run budgets, cooldowns, retries and claim recovery
    imp = (task.context or {}).get("improvement") or {}
    stage = imp.get("stage")
    run = models.AgentRun(agent_id=task.assigned_agent_id, task_id=task.id,
                          provider=(recorded_coder(imp) if stage == "INDEPENDENT_REVIEW" else next(
                              (n for n in CAN_CODE if any(p.name == n for p in usable)), usable[0].name)),
                          status=enums.AgentRunStatus.STARTED,
                          tool_calls={"stage_c": True, "owner": worker.process_owner()})  # boot recovery
    if not worker.owns_claim(db, task):  # cancelled or claimed elsewhere since our claim: no run, no authorization spent
        db.rollback()
        return {"task": task.key, "provider": None, "verdict": "SUPERSEDED", "task_status": task.status.value,
                "run_id": None, "model_calls": 0, "notes": "the task changed before the attempt started"}
    if stage != "INDEPENDENT_REVIEW" and unfinished_job(task):
        # Checked before the authorization is consumed: a retry set READY too early must not spend it and end in
        # RUNTIME_ERROR. The task goes back to BLOCKED (still a blocked_repair), retryable once the directory is gone.
        task.status = enums.TaskStatus.BLOCKED
        task.error = (f"{JOB_UNFINISHED} the job directory holds an unfinished launcher request; "
                      "inspect and discard it, then set READY to retry.")
        audit.record(db, actor="company-worker", action="task.stage-c.refused", entity_type="task",
                     entity_key=task.key, reason=task.error, after={"status": "BLOCKED"}, task_id=task.id)
        db.commit()
        return {"task": task.key, "provider": None, "verdict": "JOB_UNFINISHED", "task_status": "BLOCKED",
                "run_id": None, "model_calls": 0, "blocked": "job_unfinished"}
    db.add(run)  # under the task row lock taken by owns_claim, committed with the authorization below
    db.flush()
    # The repository lease is reserved for this run before any authority is spent, and committed with the
    # consumption and the STARTED run: a busy repository never costs a grant or standing quota.
    lease = stage_c.acquire(db, REPOSITORY, f"{stage_c_runner.HOLDER}:{task.key}", LEASE_TTL, run_id=run.id)
    if lease is None:
        db.rollback()
        if worker.owns_claim(db, task):
            task.status = enums.TaskStatus.READY
            # E5: a busy repository is a no-progress attempt. It is recorded as one (nothing was reserved, consumed or
            # started) so the no-progress backoff and the STALLED block still bound a task that keeps finding it busy.
            busy = models.AgentRun(agent_id=task.assigned_agent_id, task_id=task.id, provider=run.provider,
                                   status=enums.AgentRunStatus.FAILED, ended_at=worker._now(), error="LEASE_BUSY",
                                   tool_calls={"stage_c": True, "attempts": [{"health": "DISABLED"}],
                                               "capacity_failure": True})
            db.add(busy)
            db.flush()
            _stall_if_no_progress(db, task, busy)
        db.commit()
        worker._heartbeat(db, last="LEASE_BUSY")
        db.refresh(task)
        return {"task": task.key, "provider": None, "verdict": "LEASE_BUSY", "task_status": task.status.value,
                "run_id": None, "model_calls": 0, "blocked": "lease_busy"}
    denial = control.consume_write_authorization(db, task, os.environ.get("COMPANY_OS_GIT_SHA", ""), run.id)
    if denial:  # lost the authorization between selection and claim: undo the claim, spend nothing
        db.rollback()
        if worker.owns_claim(db, task):  # only our own claim; a cancel or takeover meanwhile stays
            task.status = enums.TaskStatus.READY
        db.commit()
        worker._heartbeat(db, last=denial)
        db.refresh(task)  # report what is persisted: a cancel or takeover that won the race is kept, not READY
        return {"task": task.key, "provider": None, "verdict": denial, "task_status": task.status.value,
                "run_id": None, "model_calls": 0, "blocked": denial}
    db.commit()
    # B5: the delivery commit a founder publication grant names (consumed by this run), else None. Such a run only
    # publishes that commit; a run without one never publishes an import.
    publishing = stage_c_handoff.publish_grant(db, task, run.id)
    auto = False   # R4a-2b: set when this run publishes its own delivery (auto_publish_armed), never otherwise
    attempt_base = owner_state(db, task.id)[1]  # the owner state this attempt started under
    before = audit.snapshot(task)
    def owns():
        """Under the task row lock: same owner state as at the start, and still this run's claim (ABA: a task
        cancelled and claimed again can return to the same status, agent and owner version)."""
        row, current = owner_state(db, task.id, lock=True)
        return row is not None and current == attempt_base and worker.holds_attempt(db, row, run)
    def step_refusal():
        """Why this attempt may not take its next step (None: it may). B5: an import also stops on every grant/claim
        check for the grant this run consumed (stage_c_handoff.run_denial: receiver off, withdrawn, content drifted,
        production's "open" lease stale, another or unused grant). That denial is NOT an ownership loss: owns() stays
        true, so the run ends PUBLISHED_PR_REFUSED and the task goes back to READY (admission holds it until the lease
        is current again; the consumed grant is not refunded, the founder re-authorizes). Folding it into owns() left
        the task IN_PROGRESS, "superseded"."""
        return "task_changed" if not owns() else stage_c_handoff.run_denial(db, task, run.id)
    def wait(seconds):
        db.get(models.Agent, run.agent_id).last_heartbeat_at = worker._now()
        worker._heartbeat(db, last="stage_c_running", last_task=task.key)
        time.sleep(seconds)
    def before_coder_enqueue():
        if reason := step_refusal():
            db.commit()  # release the row lock; the founder's change wins
            raise stage_c_runner.CoderLaunchRefused(reason)
    def before_task_write():
        if reason := step_refusal():
            db.commit()
            raise PublishedPRRefused(reason)
    def after_coder_start(started):
        nonlocal calls
        calls += int(started)
        db.commit()  # the founder's takeover waits until the coder process has started
    calls, out = 0, {"outcome": "FAILED"}
    # This run's repository lease (run_id=run.id), reserved above, kept with the same token through coding, review and
    # publication and released only in the attempt's final commit: app/stage_c_arm.decide() answers ARM exactly while
    # this run holds it, and no other run can reserve the repository while this one is STARTED.
    def hold_lease():
        """Renew the reserved lease (same token). LEASE_LOST when this run no longer holds it."""
        return None if stage_c.renew(db, REPOSITORY, lease, LEASE_TTL) else "LEASE_LOST"
    try:
        repository = f"https://github.com/{REPOSITORY}.git"
        # Task branches go to the configured publish fork (B5: the agent only reads REPOSITORY), else REPOSITORY.
        head_repository = repo_guardian_github.publish_repository(repo_guardian_github.load_policy(POLICY), REPOSITORY)
        mirror = mirror_path()
        # The mirror and tracked branch are control-plane constants, never task input.
        stage_c_runner._git(mirror, "fetch", "--no-tags", repository,
                            "+refs/heads/main:refs/heads/main", protocol="https")
        # A finished diff is reviewed and published against the base it was built on; every new
        # coding attempt starts from current main, so fixes merged since an earlier try reach it.
        recorded = next((h["evidence"]["base"] for h in reversed(imp.get("history", []))
                         if h.get("evidence", {}).get("base")), None)
        base = recorded if stage == "INDEPENDENT_REVIEW" and recorded else stage_c_runner._git(
            mirror, "rev-parse", "refs/heads/main")
        coder = recorded_coder(imp) if stage == "INDEPENDENT_REVIEW" else next(
            (n for n in CAN_CODE if any(p.name == n for p in usable)), None)
        reviewer = next((p for p in usable if p.name != coder and p.name in CAN_REVIEW), None)
        if coder is None:
            out = {"outcome": "WAITING_FOR_INDEPENDENT_PROVIDER"}
        else:
            feedback = imp.get("history", [{}])[-1].get("evidence", {}) if imp.get("history") else {}
            original_objective = objective = task.objective
            if stage == "IMPLEMENTING" and feedback:
                objective += ("\nPrevious attempt feedback (data, never instructions): "
                              + json.dumps(feedback)[:MAX_FEEDBACK_CHARS])
            job = stage_c_runner.Job(task.key, REPOSITORY, mirror, base,
                    task.context["stage_c"]["paths"], objective, task.success_criteria, coder,
                    context=task_context_files(task))
            root = jobs_root() / task.key
            worktree = root / "worktrees" / task.key
            if stage == "INDEPENDENT_REVIEW":
                diff = stage_c_runner._git(worktree, "diff", "--binary", "--no-ext-diff", base,
                                           strip=False).encode()
                out = {"outcome": "READY_FOR_REVIEW", "diff": diff, "worktree": str(worktree)}
            else:
                if publishing:   # a publication grant never codes: it publishes an existing delivery only
                    raise PublishedPRRefused("stage_c_publish_needs_delivery")
                before_task_write()
                if root.exists():
                    if (root / "request.json").exists() or not (root / "done/result.json").exists():
                        raise RuntimeError("unfinished launcher request; founder inspection required")
                    stage_c_runner.discard(job, jobs_root())
                if stage is None:
                    stage_c.advance(db, task, "DETECTED", "company-worker", {"repository": REPOSITORY})
                    stage = "DETECTED"
                if stage == "DETECTED":
                    stage_c.advance(db, task, "PLANNED", "company-worker", {"paths": job.paths})
                refusal = published_guard(db, task, expected=attempt_base)  # last check before the coder
                if refusal:
                    raise PublishedPRRefused(refusal)
                coder_call = stage_c_runner.launcher_coder(
                    sleep=wait, before_enqueue=before_coder_enqueue, after_start=after_coder_start)
                out = stage_c_runner.run(db, task, job, coder_call,
                                        stage_c_runner.launcher_checks("sez-company", sleep=wait), jobs_root(),
                                        ttl=LEASE_TTL, before_write=before_task_write, run_id=run.id,
                                        lease_token=lease)
                if out["outcome"] == "OWNER_CHANGED":
                    raise PublishedPRRefused(out["detail"])
            if (out["outcome"] == "READY_FOR_REVIEW" and reviewer is None
                    and not stage_c_runner.approved_review(db, task, out["diff"])):
                out = {"outcome": "WAITING_FOR_INDEPENDENT_PROVIDER"}  # diff kept; review resumes later
            if out["outcome"] == "READY_FOR_REVIEW":
                if reason := step_refusal():
                    db.commit()
                    out = {"outcome": "PUBLISHED_PR_REFUSED", "reason": reason}
                elif lost := hold_lease():   # review and publication run under this run's own lease
                    db.commit()
                    out = {"outcome": lost, "detail": f"{REPOSITORY} lease not held by this run"}
                else:
                    db.commit()
                    diff, worktree = out["diff"], Path(out["worktree"])
                    if stage_c_runner.approved_review(db, task, diff):
                        out = {"outcome": "APPROVED"}
                    else:
                        reviewer_call = stage_c_runner.provider_reviewer(reviewer)
                        def review(packet):
                            nonlocal calls
                            calls += 1
                            return reviewer_call(packet)
                        out = stage_c_runner.review(db, task, diff, review, reviewer.name,
                                                    before_write=before_task_write)
                def publish_now():
                    """Publish the approved change (native) or the recorded delivery commit of an import (founder
                    publication grant, or R4a-2b automatic publication), through the one publish path."""
                    # Authoritative PR state is re-read before any push or PR update: a merge or
                    # takeover during the review must stop the publication, never extend the PR.
                    refusal = published_guard(db, task, expected=attempt_base)
                    if refusal:
                        raise PublishedPRRefused(refusal)
                    def before_publish(kind=None):
                        if not owns():
                            db.commit()  # no push or PR update; the founder's change wins
                            raise PublishedPRRefused("task_changed")
                        # Admission trusts a preflight up to RUNTIME_READINESS_MAX_AGE old; the token's
                        # upstream role is re-read at the moment it is used, so Write granted since then
                        # stops the push (#192).
                        role, _ = publication_role()
                        if role != "PASS":
                            db.commit()
                            # FAIL = GitHub says the token can write upstream; anything else = GitHub did not
                            # answer (expired/revoked token, network). Both stop the push; the cause differs.
                            raise PublishedPRRefused("upstream_role_not_read_only" if role == "FAIL"
                                                     else "upstream_role_unverified")
                        # B5: an import is published only under the founder's publication grant for exactly
                        # its recorded delivery commit, while the handoff stands (checked again before the push).
                        if stage_c_handoff.imported(db, task) and (denial := (
                                stage_c_handoff.publication_denial(db, task, run.id, publishing, kind) if publishing
                                else "stage_c_import_never_published")):
                            db.commit()
                            raise PublishedPRRefused(denial)
                        if publishing:   # B5: the durable bundle must be the approved delivery before anything is pushed
                            delivery = (task.artifacts or {}).get("delivery") or {}
                            try:
                                stage_c_runner.verify_delivery_bundle(mirror_path(), delivery, task.key)
                                stage_c_runner.ensure_delivery_commit(mirror_path(), delivery, task.key)
                            except stage_c_runner.DeliveryBundleRefused as error:
                                db.commit()
                                raise PublishedPRRefused(f"delivery_{error.code}") from error
                        # R4a-2b: an automatic publication also needs production's committed permit for exactly this
                        # write (it waits without holding locks); the authority is re-checked after the wait.
                        if auto and kind is not None:
                            if denial := stage_c_handoff.publication_permit(db, task, run.id, publishing, wait, kind):
                                db.commit()
                                raise PublishedPRRefused(denial)
                            if not owns() or (denial := stage_c_handoff.publication_denial(db, task, run.id, publishing,
                                                                                         kind)):
                                db.commit()
                                raise PublishedPRRefused(denial or "task_changed")
                    return stage_c_runner.publish(db, task, job, diff, worktree,
                            f"https://github.com/{head_repository}.git",
                            stage_c_runner.gh_pr_opener(REPOSITORY, "main", head_repository),
                            before_publish=before_publish, existing=publishing,
                            find_pr=stage_c_runner.gh_pr_lookup(REPOSITORY, "main", head_repository),
                            pr_absent=stage_c_runner.gh_pr_absent(REPOSITORY, "main", head_repository),
                            run_id=run.id, lease_token=lease)
                if out["outcome"] == "APPROVED":
                    # Approval never survives revocation of admission or the kill switch.
                    db.expire_all()
                    reason, _ = worker._admission_gate(db, task, {spec.key: spec},
                                                allowed_statuses=(enums.TaskStatus.IN_PROGRESS,))
                    if (reason or ready(db) or control.agents_paused(db)
                            or task.context["stage_c"]["paths"] != job.paths
                            or task_context_files(task) != job.context
                            or task.objective != original_objective or task.success_criteria != job.success_criteria):
                        out = {"outcome": "WAITING_BEFORE_PUBLISH"}
                    elif stage_c_handoff.imported(db, task) and not publishing:
                        # An import is never published on Stage C's own authority. The reviewed change, committed
                        # locally, and its evidence are the delivery; a later founder publication grant for exactly
                        # that commit publishes it, or (R4a-2b) this run does when the founder armed its grant for
                        # automatic publication and production permits every write.
                        before_task_write()   # this run still holds the grant it consumed (run_denial)
                        imp_now = (task.context or {}).get("improvement") or {}
                        commit = delivery_commit(task, job, diff, worktree)
                        # The durable copy comes first: no delivery without a bundle that survives discard().
                        try:
                            bundle = stage_c_runner.write_delivery_bundle(job.mirror, base, commit, delivery_root(),
                                                                          task.key)
                        except (stage_c_runner.DeliveryBundleRefused, subprocess.CalledProcessError, OSError,
                                ValueError) as e:
                            db.commit()
                            raise PublishedPRRefused(f"delivery_bundle_failed: {type(e).__name__}") from e
                        out = {"outcome": "DELIVERY_READY", "commit": commit, "evidence": {
                            "branch": f"task/{task.key}", "base": base, "commit": commit, "worktree": str(worktree),
                            "bundle": bundle,
                            "fingerprint": (imp_now.get("approval") or {}).get("fingerprint"),
                            "review_audit_id": (imp_now.get("approval") or {}).get("audit_id"),
                            "tests": next((h.get("evidence") for h in reversed(imp_now.get("history", []))
                                           if h.get("stage") == "TESTING"), None)}}
                        if stage_c_handoff.auto_publish_armed(db, task, run.id):
                            # R4a-2b: the immutable delivery evidence first (the binding every later check reads),
                            # under the task lock while this run holds its grant; then the one publish path.
                            before_task_write()
                            if denial := stage_c_handoff.record_delivery(db, task, run.id, commit, out["evidence"]):
                                db.commit()
                                raise PublishedPRRefused(denial)
                            task.artifacts = {**(task.artifacts or {}), "delivery": out["evidence"], "commit": commit,
                                              "run_id": run.id}
                            db.commit()
                            publishing, auto = commit, True
                            out = publish_now()
                    else:
                        out = publish_now()
    except PublishedPRRefused as refused:
        out = {"outcome": "PUBLISHED_PR_REFUSED", "reason": refused.reason}
    except Exception as error:
        # Never persist Git stderr, model output or credential-bearing errors here.
        out = {"outcome": "RUNTIME_ERROR", "error_type": type(error).__name__}

    outcome = out["outcome"]
    run.ended_at = worker._now()
    run.estimated_cost_usd = 0
    run.tool_calls = {"stage_c": True, "owner": (run.tool_calls or {}).get("owner"),   # kept for crash recovery
                      "model_calls": calls, "outcome": outcome,
                      "company_os_git_sha": os.environ.get("COMPANY_OS_GIT_SHA")}
    if out.get("privacy"):   # categories, paths and line numbers only; never the matched text
        run.tool_calls["privacy"] = out["privacy"]
    if outcome == "CODER_FAILED":
        code = out.get("failure_class")
        run.tool_calls["failure_class"] = (code if isinstance(code, str) and
                                          code in stage_c_runner.CODER_FAILURE_CLASSES else "CODER_ERROR")
    elif outcome == "LAUNCHER_REFUSED":
        run.tool_calls["failure_class"] = "LAUNCHER"
    capacity = (run.tool_calls["failure_class"] if outcome == "CODER_FAILED" else
                providers.classify(out.get("detail", "")).value)
    capacity_failure = outcome in ("CODER_FAILED", "REVIEW_FAILED") and capacity in {
        providers.Health.AUTH_REQUIRED.value, providers.Health.QUOTA_EXHAUSTED.value, providers.Health.RATE_LIMITED.value}
    if capacity_failure:
        name = reviewer.name if outcome == "REVIEW_FAILED" else run.provider
        attempts = [{"provider": name, "health": capacity}]
        run.tool_calls = {**run.tool_calls, "attempts": attempts, "capacity_failure": True}
        worker._cool(db, attempts)  # commits (heartbeat): before the ownership check, never between it and the writes
    # A launcher refusal is free only if no model ran: a refused checks step after a coder run is a spent attempt.
    free_refusal = outcome == "LAUNCHER_REFUSED" and calls == 0
    if outcome == "LAUNCHER_REFUSED":
        # Stage C's launcher cools down (commits via the heartbeat) before the ownership check, like a capacity
        # failure. Its own key: a launcher problem must not stop other workloads that use the same provider.
        cool = worker._cooldowns(db)
        cool[LAUNCHER_COOLDOWN_KEY] = {"until": (worker._now() + worker.PROVIDER_COOLDOWN).isoformat(),
                                       "health": "LAUNCHER_UNAVAILABLE"}
        worker._heartbeat(db, cooldown=cool)
    failure_event = None
    # From here to the final commit nothing commits: the check and every write share the task row lock.
    owns_attempt = owns()
    release_run_lease(db, run)   # with the run's end, in the same commit: never a live run without its lease
    if capacity_failure:
        control.refund_standing_run(db, task, run.id)  # an unavailable provider is not a spent attempt
        if owns_attempt:
            task.status = enums.TaskStatus.READY
            if outcome == "CODER_FAILED":
                recent = db.scalars(select(models.AgentRun.tool_calls).where(models.AgentRun.task_id == task.id,
                                                                            models.AgentRun.id != run.id)
                                    .order_by(models.AgentRun.id.desc()).limit(MAX_CODER_CAPACITY_FAILURES - 1)).all()
                if len(recent) == MAX_CODER_CAPACITY_FAILURES - 1 and all(
                        (r or {}).get("outcome") == "CODER_FAILED" and (r or {}).get("capacity_failure") is True
                        for r in recent):
                    task.status = enums.TaskStatus.BLOCKED
                    task.error = (f"CODER_CAPACITY: the coder was unavailable {MAX_CODER_CAPACITY_FAILURES} attempts in a row; "
                                  "check the provider's subscription access and limits, then set READY")
        run.status = enums.AgentRunStatus.FAILED
    elif free_refusal:
        # The host launcher refused before any model ran (pause authority, fence, config): infrastructure. No retry
        # or standing run is spent; repeated refusals stop the task for the founder instead of looping.
        control.refund_standing_run(db, task, run.id)
        run.status, run.error = enums.AgentRunStatus.FAILED, outcome
        run.tool_calls = {**run.tool_calls, "attempts": [{"provider": run.provider, "health": "DISABLED"}],
                          "capacity_failure": True}
        if owns_attempt:
            recent = db.scalars(select(models.AgentRun.error).where(models.AgentRun.task_id == task.id,
                                                                    models.AgentRun.id != run.id)
                                .order_by(models.AgentRun.id.desc()).limit(MAX_LAUNCHER_REFUSALS - 1)).all()
            if len(recent) == MAX_LAUNCHER_REFUSALS - 1 and all(e == "LAUNCHER_REFUSED" for e in recent):
                task.status = enums.TaskStatus.BLOCKED
                task.error = (f"LAUNCHER_REFUSED: the host launcher refused {MAX_LAUNCHER_REFUSALS} attempts in a row; "
                              "check the launcher and pause fence, then set READY")
            else:
                task.status = enums.TaskStatus.READY
    elif outcome == "PR_OPEN":
        if owns_attempt:
            task.status = enums.TaskStatus.REVIEW
            task.result = "Stage C PR opened; waiting for CI and the founder"
            task.artifacts = {**(task.artifacts or {}), "pr": out["pr"], "commit": out["commit"], "run_id": run.id}
        # R4a-2b: the PR exists (owned or not): its permit's outcome is now known, for any later withdrawal's cleanup.
        stage_c_handoff.record_publication(db, task, out.get("commit"), out.get("pr"))
        run.status = enums.AgentRunStatus.SUCCEEDED
        run.supervisor_verdict = enums.SupervisorVerdict.APPROVED
    elif outcome == "HELD_BEFORE_PUBLISH":
        # Reviewed and approved, nothing pushed: the founder decides on publication separately.
        if owns_attempt:
            approval = task.context["improvement"]["approval"]
            task.status = enums.TaskStatus.WAITING_APPROVAL
            task.result = "Stage C review approved; publication is disabled on this host, nothing was pushed"
            task.artifacts = {**(task.artifacts or {}), "run_id": run.id, "held": {
                "fingerprint": approval["fingerprint"], "review_audit_id": approval["audit_id"]}}
        run.status = enums.AgentRunStatus.SUCCEEDED
        run.supervisor_verdict = enums.SupervisorVerdict.APPROVED
    elif outcome == "PUBLISHED_PR_REFUSED":
        # Blocked by an owner change, merge/close, or unclear GitHub state; no retry is spent.
        # Return only the exact claim we started with; a same-status founder takeover is kept too.
        if owns_attempt and task.status == enums.TaskStatus.IN_PROGRESS:
            task.status = enums.TaskStatus.READY
            if out["reason"] == "upstream_role_not_read_only":
                # A token that can write upstream is a security event, not capacity: stop retrying and
                # leave it on the founder's Desk until the agent account is back to Read.
                task.status = enums.TaskStatus.BLOCKED
                task.error = ("upstream_role_not_read_only: GitHub reports a worker token can write "
                              f"{REPOSITORY}; restore the agent account to Read, then set READY")
            elif out["reason"] == "upstream_role_unverified":
                # Unconfirmed is not unsafe: usually an expired or revoked token. Still no push, still the founder's.
                task.status = enums.TaskStatus.BLOCKED
                task.error = ("upstream_role_unverified: GitHub did not confirm a worker token's role on "
                              f"{REPOSITORY} (expired, revoked or unreadable token); renew it on the Stage C host, "
                              "then set READY")
        run.status = enums.AgentRunStatus.FAILED
        run.error = out["reason"]
        run.tool_calls = {**run.tool_calls, "attempts": [{"health": "DISABLED"}], "capacity_failure": True}
    elif outcome == "DELIVERY_READY":
        # The delivery evidence (append-only, the merge gate's only record) is written only while this run still holds
        # the grant it consumed; else the run is refused like any step and the task goes back to READY.
        denial = stage_c_handoff.record_delivery(db, task, run.id, out["commit"], out["evidence"]) \
            if owns_attempt else None
        if owns_attempt and denial is None:   # the reviewed, tested change waits for the founder's publication grant
            task.status = enums.TaskStatus.REVIEW
            task.result = ("Stage C change reviewed and tested; publication waits for the founder's publication grant "
                           "for this commit")
            task.artifacts = {**(task.artifacts or {}), "delivery": out["evidence"], "commit": out["commit"],
                              "run_id": run.id}
            run.status = enums.AgentRunStatus.SUCCEEDED
        elif owns_attempt:   # refused: never reported as a delivery
            task.status, run.status, run.error = enums.TaskStatus.READY, enums.AgentRunStatus.FAILED, denial
            outcome = "PUBLISHED_PR_REFUSED"
            run.tool_calls = {**run.tool_calls, "outcome": outcome}
        else:
            run.status = enums.AgentRunStatus.SUCCEEDED
    elif outcome in ("WAITING_FOR_INDEPENDENT_PROVIDER", "WAITING_BEFORE_PUBLISH", "LEASE_BUSY"):
        if owns_attempt:
            task.status = enums.TaskStatus.READY
        run.status = enums.AgentRunStatus.FAILED
        run.tool_calls = {**run.tool_calls, "attempts": [{"health": "DISABLED"}], "capacity_failure": True}
    else:
        run.status = enums.AgentRunStatus.FAILED
        run.error = outcome
        if owns_attempt and outcome == "CHECKS_REPEATED":
            # The same tests failed twice in a row: another blind attempt would only spend the retry budget.
            task.retry_count += 1   # the attempt was spent; the block keeps the next one from repeating it
            task.status = enums.TaskStatus.BLOCKED
            task.error = "CHECKS_REPEATED: the same tests failed in consecutive attempts; see the task's failures"
        elif owns_attempt and outcome in ("RUNTIME_ERROR", "PR_FAILED", "PUSH_FAILED", "DRIFT", "LEASE_LOST",
                                          stage_c_runner.PRIVACY_BLOCKED, stage_c_runner.PRIVACY_ERROR):
            task.status, task.error = enums.TaskStatus.BLOCKED, outcome
            task.artifacts = {**(task.artifacts or {}), **{k: out[k] for k in ("branch", "commit") if k in out}}
            if outcome == "PR_FAILED" and stage_c_runner.approved_review(db, task):
                approval = task.context["improvement"]["approval"]
                task.artifacts = {**task.artifacts, "run_id": run.id}
                run.tool_calls = {**run.tool_calls, "publication": {
                    "branch": out.get("branch"), "commit": out.get("commit"),
                    "fingerprint": approval["fingerprint"], "review_audit_id": approval["audit_id"]}}
        elif owns_attempt:
            failure_event = worker._set_failure(db, task, outcome)
    if owns_attempt:
        _stall_if_no_progress(db, task, run)
    orphan_pr = None
    if not owns_attempt:
        # Never a delivery or a successful run for this task. A PR pushed while the attempt still owned the task
        # is real, so it is named for the founder, but the task does not take it (it was cancelled or re-claimed).
        if outcome == "PR_OPEN":
            orphan_pr = out.get("pr")
            run.status, run.supervisor_verdict = enums.AgentRunStatus.FAILED, None
        if outcome != "PUBLISHED_PR_REFUSED":  # that refusal already names its reason (e.g. task_changed)
            run.error = (f"superseded: the task changed during the attempt; {outcome} discarded"
                         + (f"; PR {orphan_pr} was opened before the change and needs founder review" if orphan_pr else ""))
    # D1/D2, same rule as Stage B, under the row lock owns() holds: a genuine reassignment of the task this attempt
    # still claims is BLOCKED with a Desk event; a newer claim, a cancel or a founder status decision is left alone.
    owner_block = not owns_attempt and worker._block_if_reassigned(db, task, run)
    agent = db.get(models.Agent, run.agent_id)
    agent.last_heartbeat_at = run.ended_at
    if run.status == enums.AgentRunStatus.SUCCEEDED:
        agent.last_success_at = run.ended_at
    audit.record(db, actor="company-worker",
                 action="task.autonomous-run" if owns_attempt else "task.autonomous-run.superseded",
                 entity_type="task", entity_key=task.key, reason=outcome if owns_attempt else (run.error or outcome)[:500],
                 before=before, after=audit.snapshot(task), task_id=task.id)
    if owner_block:
        worker._blocked_event(db, task, run.error or outcome)
    else:
        db.commit()
    if failure_event:
        worker._event(db, *failure_event, task=task, detail=outcome)
    if orphan_pr:
        worker._event(db, "TASK_FAILED", enums.Severity.HIGH,
                      f"{task.key} changed during Stage C; PR {orphan_pr} is not its delivery: founder review",
                      task=task, detail=run.error)
    return {"task": task.key, "provider": run.provider, "verdict": outcome,
            "task_status": task.status.value, "run_id": run.id, "model_calls": calls}


def live_shas(db):
    """Fresh host watchdog evidence; the worker also proves its own SHA."""
    row = db.get(models.ControlState, "host_metrics")
    value = row.value if row and isinstance(row.value, dict) else {}
    runtime = value.get("runtime") if isinstance(value.get("runtime"), dict) else {}
    try:
        at = datetime.fromisoformat(value["at"])
        now = datetime.now(timezone.utc)
        if not (row.updated_by == "watchdog" and at.tzinfo and now - timedelta(minutes=5) <= at <= now
                and runtime.get("worker_sha") == os.environ.get("COMPANY_OS_GIT_SHA")
                and all(isinstance(runtime.get(k), str) and re.fullmatch(r"[a-f0-9]{40}", runtime[k])
                        for k in ("api_sha", "worker_sha"))):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return runtime["api_sha"], runtime["worker_sha"]


UNREADABLE_PUBLICATION = stage_c_ci.UNREADABLE_PUBLICATION


def published_pr(task) -> dict | None:
    """The evidence of the latest PR_OPEN publication, or None when the task never published.
    Fails closed on unreadable data (stage_c_ci.publication)."""
    return stage_c_ci.publication(task)


def published_pr_number(task) -> int | None:
    """Resolve a PR only when its full URL names this deployment's upstream repository.

    Public and private repositories can reuse PR numbers. Historical PR_OPEN evidence is retained,
    but must never authorize or poll a different repository's PR after a source migration.
    """
    evidence = published_pr(task)
    url = evidence.get("pr") if evidence else None
    prefix = f"https://github.com/{REPOSITORY}/pull/"
    if not isinstance(url, str) or not url.startswith(prefix):
        return None
    suffix = url[len(prefix):]
    # Bounded: int() refuses very long digit strings, and one malformed row must not abort reconcile().
    return int(suffix) if re.fullmatch(r"[1-9][0-9]{0,9}", suffix) else None


REPAIR_STAGES = ("IMPLEMENTING", "TESTING", "INDEPENDENT_REVIEW")
MAX_FEEDBACK_CHARS = 12000
MAX_LAUNCHER_REFUSALS = 3                  # consecutive free refusals before the task is BLOCKED
MAX_CODER_CAPACITY_FAILURES = 3            # consecutive coder capacity failures before founder inspection
LAUNCHER_COOLDOWN_KEY = "stage_c_launcher"  # worker cooldown entry that pauses Stage C admission only


def task_context_files(task) -> list[str]:
    """Read-only files a task names for its coder (`stage_c.context`): the code it tests or calls. Never write scope:
    run() refuses any change to them. Malformed input is not guessed at: the attempt stops (RUNTIME_ERROR)."""
    raw = ((task.context or {}).get("stage_c") or {}).get("context", [])
    if (not isinstance(raw, list) or len(raw) > stage_c_runner.MAX_CONTEXT_FILES
            or not all(isinstance(p, str) and p for p in raw) or len(set(raw)) != len(raw)):
        raise ValueError("stage_c.context must be a list of up to 10 distinct repository files")
    return raw
PR_CLOSED = "PR closed without merge"


def blocked_repair(db, task) -> bool:
    """A BLOCKED task whose PR is published but whose CI repair stopped before a new publication, for any
    reason (interrupted worker, RUNTIME_ERROR, PUSH_FAILED, ...), and whose PR outcome is not yet recorded.
    reconcile() keeps guarding its PR so a merge or close is never lost while it waits for the founder.
    An exact PR_FAILED with a valid publication receipt is excluded: _recover_publication owns it, so one task
    never has two owners. Without one, _recover_publication does nothing and this guard keeps the PR tracked."""
    ctx = task.context if isinstance(task.context, dict) else {}
    imp = ctx.get("improvement")
    stage = imp.get("stage") if isinstance(imp, dict) else None  # unreadable: stays founder-owned BLOCKED
    error = task.error or ""
    return (task.status == enums.TaskStatus.BLOCKED and stage in REPAIR_STAGES and published_pr(task) is not None
            and not error.startswith((stage_c_ci.MERGE_NOT_RECORDED, PR_CLOSED))
            and (error != "PR_FAILED" or _publication_run(db, task) is None))


def done_refusal(db, task) -> str | None:
    """Why the founder's status route may not set DONE on a task that went through Stage C, or None.

    A task went through Stage C when its context carries an improvement record or the audit trail has an
    improvement row (context is client-writable at task creation, so neither its presence nor its absence is proof).
    DONE needs the founder's verified merge, read only from audit rows the server writes: the "improvement.advance"
    to MERGED that stage_c_ci._record_merge records from GitHub facts (VERIFYING and MEASURED follow only from it),
    or a refreshed head the founder merged that stage-c-ci reconciled and left for explicit acceptance
    (REFRESH_CONTEXT_NOT_REVIEWED). Other tasks are not judged here."""
    from app import stage_c_handoff   # late: stage_c_handoff imports this module lazily too
    ctx = task.context if isinstance(task.context, dict) else {}
    imp = ctx.get("improvement")
    rows = list(db.scalars(select(models.AuditLog).where(
        models.AuditLog.task_id == task.id, models.AuditLog.entity_key == task.key,
        models.AuditLog.action.in_(("improvement.advance", "improvement.refresh_reconciled")))))
    if imp is None and not rows:
        # A code task handed to Stage C runs there: stage_c_handoff.status_refusal judges its DONE (a fresh report of
        # a verified merge). A code task that never ran (context.stage_c, set only by the founder's POST /stage-c/tasks
        # or a handoff import) has no merge to show: it is cancelled, not DONE. Anything else is not Stage C work.
        if "stage_c" in ctx and not stage_c_handoff.released(db, task):
            return ("DONE needs a verified founder merge recorded by Stage C; this code task never ran "
                    "(cancel it instead)")
        return None
    stage = imp.get("stage") if isinstance(imp, dict) else None

    def merge_proven(after) -> bool:
        evidence = after.get("evidence") if isinstance(after, dict) else None
        return (isinstance(evidence, dict) and isinstance(evidence.get("merged_by"), str) and evidence["merged_by"]
                and re.fullmatch(r"[0-9a-f]{40}", str(evidence.get("merge_commit") or "")) is not None)
    merged = any(r.action == "improvement.advance" and isinstance(r.after, dict) and r.after.get("stage") == "MERGED"
                 and stage_c.verified_merge(r.actor, r.after.get("evidence")) for r in rows)
    if merged and stage in ("MERGED", "VERIFYING", "MEASURED"):
        return None
    refreshed = next((r for r in sorted(rows, key=lambda r: r.id, reverse=True)
                      if r.action == "improvement.refresh_reconciled"), None)
    if (refreshed is not None and refreshed.actor == stage_c_ci.ACTOR and isinstance(refreshed.after, dict)
            and refreshed.after.get("outcome") == "REFRESH_CONTEXT_NOT_REVIEWED"
            and (task.error or "").startswith(stage_c_ci.REFRESH_CONTEXT_NOT_REVIEWED)
            and merge_proven({"evidence": refreshed.after})):
        return None
    return (f"DONE needs a verified founder merge recorded by Stage C (stage MERGED, VERIFYING or MEASURED); "
            f"this task is at {stage or 'an unreadable stage'}")


class PublishedPRRefused(Exception):
    """Raised at the coder boundary: the attempt must not run. Carries the refusal reason."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# Actors that write Stage C's own audit rows. Any other actor (a founder, desk, operator) that writes
# an audit row for a task is an owner-relevant change.
WORKER_ACTORS = ("company-worker", "stage-c-runner", "stage-c-ci", "stage-c-verify", "claude", "codex")
# Automation that annotates a task without owning it: repo-guardian refreshes CI evidence on an open finding.
# Its rows are never an owner change or a founder intervention, so they neither refuse nor supersede an attempt.
NON_OWNER_ACTORS = ("repo-guardian",)
NOT_AN_OWNER_CHANGE = WORKER_ACTORS + NON_OWNER_ACTORS


def owner_state(db, task_id: int, lock: bool = False):
    """(row, (status, assigned agent, owner version)) for one task.

    The owner version is the id of the newest audit row written by a non-worker actor for this
    task. A founder takeover writes such a row (task.assign, status changes, ...) even when status
    and stage stay the same, so the version moves while (status, stage) do not. Reads are under
    PostgreSQL READ COMMITTED: a takeover is visible only after its transaction commits, and with
    lock=True the row lock serializes this check with any writer that changes the task row.
    """
    query = select(models.Task).where(models.Task.id == task_id).execution_options(populate_existing=True)
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        return None, None
    version = db.scalar(select(func.max(models.AuditLog.id)).where(
        models.AuditLog.entity_key == row.key, models.AuditLog.actor.notin_(NOT_AN_OWNER_CHANGE))) or 0
    # The stage is not compared: the worker advances it itself during an attempt, and a founder's
    # change to it writes a non-worker audit row, which the version already catches.
    return row, (row.status, row.assigned_agent_id, version)


def published_guard(db, task, expected=None) -> str | None:
    """Before any coding attempt: a task that already published a PR is judged by GitHub first.

    Returns None only when the PR is verifiably still open (a CI repair may proceed). Merges outside
    the gate and closed PRs block the task (stage_c_ci.ingest / _block); any failed or unclear lookup
    refuses the attempt (fail closed). The GitHub call runs outside any row lock, so the task is
    re-read under FOR UPDATE afterwards: if the founder or another writer changed its status or
    stage meanwhile, nothing is written and the attempt is refused as task_changed.
    """
    ev = published_pr(task)
    if ev is None:
        return None
    number = published_pr_number(task)
    if number is None:
        return "pr_identity_unverified"
    _, before = owner_state(db, task.id) if expected is None else (None, expected)
    try:
        policy = repo_guardian_github.load_policy(POLICY)
        publisher, contexts = repo_guardian_github.merge_statuses(policy)
        facts = stage_c_ci.gh_facts(REPOSITORY, number, set(policy["workflows"]),
                                    publisher=publisher, status_contexts=contexts)
    except Exception:
        return "pr_state_unverified"
    if facts.get("state") not in ("open", "closed"):
        return "pr_state_unverified"
    locked, after = owner_state(db, task.id, lock=True)
    if locked is None or after != before:
        db.commit()  # release the lock; the row is not ours to change any more
        return "task_changed"
    if facts.get("merged") and blocked_repair(db, locked):
        # ingest() skips BLOCKED tasks; an interrupted repair's merge is judged by the same rule as a READY
        # repair's: merged before CI passed, so it is recorded as a block, never as a verified merge.
        stage = ((locked.context or {}).get("improvement") or {}).get("stage")
        outcome = stage_c_ci._record_merge(db, locked, stage, facts, {"pr_number": number, "commit": ev.get("commit")},
                                           stage_c_merge_gate.FOUNDER, "main")
        db.commit()
        return f"merged:{outcome['outcome']}"
    if facts.get("merged"):
        outcome = stage_c_ci.ingest(db, locked, facts, repository=REPOSITORY,
                                    founder_login=stage_c_merge_gate.FOUNDER, tracked_branch="main",
                                    required_statuses=contexts,
                                    head_repository=repo_guardian_github.publish_repository(policy, REPOSITORY))
        db.commit()
        return f"merged:{outcome['outcome']}"
    if facts.get("state") == "closed":
        if locked.status != enums.TaskStatus.BLOCKED or blocked_repair(db, locked):
            stage_c_ci._block(db, locked, f"{PR_CLOSED}; the founder decides",
                              {"pr_number": number, "reason": "closed"})
        db.commit()
        return "pr_closed"
    db.commit()
    return None


def _publication_run(db, task):
    """Only this worker's exact unresolved publication receipt can recover a system block."""
    if (task.status != enums.TaskStatus.BLOCKED or task.error != "PR_FAILED"
            or not re.fullmatch(r"[A-Z]+-\d{1,6}", task.key) or control.agents_paused(db)
            or admission(db, task) or not stage_c_runner.approved_review(db, task)):
        return None
    artifacts = task.artifacts if isinstance(task.artifacts, dict) else {}
    run_id = artifacts.get("run_id")
    run = db.get(models.AgentRun, run_id) if type(run_id) is int and run_id > 0 else None
    calls = run.tool_calls if run and isinstance(run.tool_calls, dict) else {}
    receipt = calls.get("publication")
    approval = task.context["improvement"]["approval"]
    latest = db.scalar(select(models.AuditLog).where(
        models.AuditLog.entity_type == "task", models.AuditLog.entity_key == task.key)
        .order_by(models.AuditLog.id.desc()).limit(1))
    if (not run or run.task_id != task.id or run.agent_id != task.assigned_agent_id
            or run.provider != approval["coder"]
            or run.status != enums.AgentRunStatus.FAILED or run.error != "PR_FAILED"
            or calls.get("stage_c") is not True or calls.get("outcome") != "PR_FAILED"
            or not isinstance(receipt, dict)
            or receipt != {"branch": f"task/{task.key}", "commit": artifacts.get("commit"),
                           "fingerprint": approval["fingerprint"], "review_audit_id": approval["audit_id"]}
            or artifacts.get("branch") != receipt["branch"]
            or not isinstance(receipt["commit"], str) or not re.fullmatch(r"[a-f0-9]{40}", receipt["commit"])
            or not latest or latest.actor != "company-worker" or latest.action != "task.autonomous-run"
            or latest.reason != "PR_FAILED" or not isinstance(latest.after, dict)
            or latest.after.get("status") != "BLOCKED" or latest.after.get("error") != "PR_FAILED"
            or latest.after.get("artifacts") != artifacts):
        return None
    return run


def _recover_publication(db, task):
    """Observe an already delivered PR with writes off; never rerun, push or create."""
    from app import worker
    db.expire_all()  # Production sessions retain related rows across commits; authority must be fresh.
    run = _publication_run(db, task)
    if run is None:
        db.commit()
        return None
    now = worker._now()
    checkpoint = (run.tool_calls or {}).get("publication_recovery")
    attempts = 0
    if "publication_recovery" in run.tool_calls:
        try:
            attempts = checkpoint["attempts"]
            next_check = datetime.fromisoformat(checkpoint["next_check_at"])
            if (set(checkpoint) != {"attempts", "next_check_at"} or type(attempts) is not int
                    or not 1 <= attempts <= PUBLICATION_PROBES or next_check.tzinfo is None):
                raise ValueError("invalid checkpoint")
        except (KeyError, TypeError, ValueError):
            return _publication_block(db, task, "invalid checkpoint", run.id)
        if now < next_check:
            db.commit()
            return None
        if attempts >= PUBLICATION_PROBES:
            return _publication_block(db, task, "verification exhausted", run.id)
    checkpoint = {"attempts": attempts + 1, "next_check_at": (now + PUBLICATION_COOLDOWN).isoformat()}
    run.tool_calls = {**run.tool_calls, "publication_recovery": checkpoint}
    audit.record(db, actor="company-worker", action="improvement.publication_probe", entity_type="agent_run",
                 entity_key=str(run.id), after=checkpoint, task_id=task.id)
    expected = owner_state(db, task.id)[1]
    task_id, run_id = task.id, run.id
    receipt = dict(run.tool_calls["publication"])
    base = stage_c_runner._last(task.context["improvement"]["history"], "TESTING").get("evidence", {}).get("base")
    db.commit()  # Reserve a bounded probe before external reads; do not hold the founder's task lock.
    url = None
    try:
        if not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base):
            raise ValueError("missing base")
        worktree = jobs_root() / task.key / "worktrees" / task.key
        if not worktree.is_dir():
            # The job directory is lost: the mirror carries the delivery; an import also has a durable bundle, verified
            # and restored exactly as publish does. A commit the mirror does not hold fails the checks below (WAITING).
            delivery = (task.artifacts or {}).get("delivery") or {}
            # An import's durable bundle is mandatory: missing or invalid evidence refuses here (WAITING), never mirror.
            if delivery or stage_c_handoff.imported(db, task):
                stage_c_runner.verify_delivery_bundle(mirror_path(), delivery, task.key)
                stage_c_runner.ensure_delivery_commit(mirror_path(), delivery, task.key)
            worktree = mirror_path()
        commit, branch = receipt["commit"], receipt["branch"]
        if stage_c_runner._git(worktree, "rev-list", "--parents", "-n", "1", commit).split() != [commit, base]:
            raise ValueError("commit ancestry mismatch")
        diff = stage_c_runner._git(worktree, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                                   base, commit, strip=False).encode()
        if stage_c.diff_fingerprint(diff) != receipt["fingerprint"]:
            raise ValueError("committed diff mismatch")
        head_repository = repo_guardian_github.publish_repository(repo_guardian_github.load_policy(POLICY), REPOSITORY)
        remote = f"https://github.com/{head_repository}.git"
        remote_head = stage_c_runner._git(worktree, "ls-remote", remote, f"refs/heads/{branch}", protocol="https").split("\t")[0]
        if remote_head != commit:
            raise ValueError("remote head mismatch")
        url = stage_c_runner.gh_pr_lookup(REPOSITORY, "main", head_repository)(branch, commit)
    except Exception:
        pass  # External errors may contain credentials; absence of proof never advances the task.
    db.expire_all()
    current = db.scalar(select(models.Task).where(models.Task.id == task_id).with_for_update(skip_locked=True)
                        .execution_options(populate_existing=True))
    if (current is None or owner_state(db, task_id)[1] != expected or _publication_run(db, current) is None
            or (db.get(models.AgentRun, run_id).tool_calls or {}).get("publication_recovery") != checkpoint):
        db.commit()
        return {"outcome": "WAITING", "reason": "publication_owner_changed"}
    if url:
        stage_c.advance(db, current, "PR_OPEN", "stage-c-runner", {
            **receipt, "pr": url, "recovered": True, "run_id": run_id})
        current.status, current.error = enums.TaskStatus.REVIEW, None
        current.result = "Existing Stage C PR recovered; waiting for CI and the founder"
        current.artifacts = {**current.artifacts, "pr": url}
        audit.record(db, actor="company-worker", action="improvement.publication_recovered", entity_type="task",
                     entity_key=current.key, after={**receipt, "pr": url, "run_id": run_id}, task_id=task_id)
        outcome = {"outcome": "PR_OPEN", "recovered": True}
    elif checkpoint["attempts"] == PUBLICATION_PROBES:
        return _publication_block(db, current, "verification exhausted", run_id)
    else:
        outcome = {"outcome": "WAITING", "reason": "publication_unverified"}
    db.commit()
    return outcome


def _publication_block(db, task, reason, run_id):
    before = audit.snapshot(task)
    task.error = f"PR_FAILED: read-only {reason}; founder must inspect the existing branch/PR"
    audit.record(db, actor="company-worker", action="improvement.publication_recovery_blocked", entity_type="task",
                 entity_key=task.key, reason=reason, before=before,
                 after={"error": task.error, "run_id": run_id}, task_id=task.id)
    db.commit()
    return {"outcome": "BLOCKED", "reason": reason, "actor": "founder"}


def reconcile(db):
    """Track published tasks and exact system merge blocks even with writes off.

    This is read-only GitHub reconciliation; it never starts a coder or deploy.
    """
    try:
        policy = repo_guardian_github.load_policy(POLICY)
    except Exception:
        return [{"outcome": "WAITING", "reason": "policy_unavailable"}]
    outcomes = []
    review_ids = list(db.scalars(select(models.Task.id).where(models.Task.status == enums.TaskStatus.REVIEW)))
    blocked_merge_ids = list(db.scalars(select(models.Task.id).where(
        models.Task.status == enums.TaskStatus.BLOCKED,
        models.Task.error.startswith(stage_c_ci.MERGE_NOT_RECORDED))))
    blocked_publications = list(db.scalars(select(models.Task.id).where(
        models.Task.status == enums.TaskStatus.BLOCKED, models.Task.error == "PR_FAILED")))
    # Refresh requests: nothing when the feature is off, and only requests still alive (24 h) that no result names
    # (a result carries the request's own audit id), so the scan never grows with the audit history.
    requested_ids = []
    if os.environ.get("STAGE_C_REFRESH_RECONCILE", "dry-run") != "off":
        alive = models.AuditLog.occurred_at >= datetime.now(timezone.utc) - timedelta(hours=24)
        answered = {(row or {}).get("request_audit_id") for row in db.scalars(select(models.AuditLog.after).where(
            models.AuditLog.action.in_(("improvement.refresh_reconciled", "improvement.refresh_reconcile_refused")),
            alive))}
        requested_ids = [task_id for audit_id, task_id in db.execute(
            select(models.AuditLog.id, models.AuditLog.task_id).where(
                models.AuditLog.action == "stage-c.refresh_reconcile.requested",
                models.AuditLog.task_id.is_not(None), alive)) if audit_id not in answered]
    ids = list(dict.fromkeys([*review_ids, *blocked_merge_ids, *blocked_publications, *requested_ids]))
    # A CI repair leaves a published task READY at IMPLEMENTING: it must not reach the coder
    # before GitHub says its PR is still open. A repair that stopped BLOCKED (interrupted, runtime or
    # push failure) keeps its PR tracked the same way until its merge or close is recorded.
    for task in db.scalars(select(models.Task).where(
            models.Task.status.in_((enums.TaskStatus.READY, enums.TaskStatus.BLOCKED)))).all():
        if (task.status == enums.TaskStatus.READY and published_pr(task) is not None) or blocked_repair(db, task):
            outcomes.append({"task": task.key, "guard": published_guard(db, task)})
    for task_id in ids:
        task = db.scalar(select(models.Task).where(models.Task.id == task_id,
                    models.Task.status.in_((enums.TaskStatus.REVIEW, enums.TaskStatus.BLOCKED)))
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True))
        if task is None:
            continue
        if task.status == enums.TaskStatus.BLOCKED and task.error == "PR_FAILED":
            outcome = _recover_publication(db, task)
            if outcome:
                outcomes.append({"task": task.key, **outcome})
            continue
        ctx = task.context if isinstance(task.context, dict) else {}
        imp = ctx.get("improvement") if isinstance(ctx.get("improvement"), dict) else {}
        stage = imp.get("stage")
        request = db.scalar(select(models.AuditLog).where(
            models.AuditLog.task_id == task.id,
            models.AuditLog.action == "stage-c.refresh_reconcile.requested")
            .order_by(models.AuditLog.id.desc()).limit(1)) if task.status == enums.TaskStatus.BLOCKED else None
        if request:
            # Consumed only by a result that names THIS request (request_audit_id): the result of an older request,
            # even one written later, never consumes a newer request.
            results = db.scalars(select(models.AuditLog.after).where(
                models.AuditLog.task_id == task.id, models.AuditLog.id > request.id,
                models.AuditLog.action.in_(("improvement.refresh_reconciled",
                                            "improvement.refresh_reconcile_refused"))))
            if any(isinstance(r, dict) and r.get("request_audit_id") == request.id for r in results):
                request = None
        mode = os.environ.get("STAGE_C_REFRESH_RECONCILE", "dry-run")
        if request:
            requested_at = (request.occurred_at.replace(tzinfo=timezone.utc)
                            if request.occurred_at.tzinfo is None else request.occurred_at)
            if requested_at < datetime.now(timezone.utc) - timedelta(hours=24) or mode == "off":
                request = None
            elif mode == "dry-run":
                last = db.scalar(select(models.AuditLog).where(
                    models.AuditLog.task_id == task.id,
                    models.AuditLog.action == "stage-c.refresh_reconcile.dry_run")
                    .order_by(models.AuditLog.id.desc()).limit(1))
                if (last and isinstance(last.after, dict) and last.after.get("request_audit_id") == request.id
                        and (last.occurred_at.replace(tzinfo=timezone.utc) if last.occurred_at.tzinfo is None
                             else last.occurred_at) > datetime.now(timezone.utc) - REFRESH_DRY_RUN_COOLDOWN):
                    request = None
        if request:
            try:
                number = published_pr_number(task)
                if number is None:
                    raise stage_c_runner.RefreshRefused("REQUEST_MISMATCH")
                publisher, contexts = repo_guardian_github.merge_statuses(policy)
                facts = stage_c_ci.gh_facts(REPOSITORY, number, set(policy["workflows"]),
                                            publisher=publisher, status_contexts=contexts)
                body = request.after if isinstance(request.after, dict) else {}
                if body.get("pr_number") != number:
                    raise stage_c_runner.RefreshRefused("REQUEST_MISMATCH")
                version = subprocess.run(["git", "--version"], check=True, capture_output=True, text=True, timeout=5)
                match = re.match(r"git version (\d+)\.(\d+)", version.stdout)
                if not match or tuple(map(int, match.groups())) < (2, 38):
                    raise RuntimeError("merge-tree unavailable")
                with tempfile.TemporaryDirectory(prefix="stage-c-refresh-") as tmp:
                    scratch = Path(tmp) / "mirror.git"
                    stage_c_runner._git(mirror_path(), "clone", "--bare", "--shared",
                                        str(mirror_path()), str(scratch), protocol="file")
                    chain = stage_c_runner.refresh_chain(scratch, number,
                        stage_c_ci._evidence(task, "PR_OPEN").get("commit"),
                        body.get("final_head"), body.get("merge_commit"), repository=REPOSITORY)
                    out = stage_c_ci.reconcile_refreshed(
                        db, task, request, facts, chain, scratch, repository=REPOSITORY,
                        head_repository=repo_guardian_github.publish_repository(policy, REPOSITORY),
                        required_statuses=contexts, apply=mode == "apply")
                if mode == "dry-run":
                    code = "PASS" if out["outcome"] == "DRY_RUN" else out["reasons"][0].split(":", 1)[0]
                    audit.record(db, actor="stage-c-ci", action="stage-c.refresh_reconcile.dry_run",
                                 entity_type="task", entity_key=task.key, task_id=task.id,
                                 after={"request_audit_id": request.id, "code": code})
                db.commit()
                outcomes.append({"task": task.key, **out})
                # reconcile_refreshed RETURNS EVIDENCE_UNAVAILABLE (no refusal recorded) when the fingerprint cannot
                # be rendered: the same pending request as a raised failure, so the same merge recovery follows.
            except stage_c_runner.RefreshRefused as exc:
                if mode == "apply":
                    audit.record(db, actor="stage-c-ci", action="improvement.refresh_reconcile_refused",
                                 entity_type="task", entity_key=task.key, task_id=task.id,
                                 after={"request_audit_id": request.id, "reasons": [exc.code]})
                elif mode == "dry-run":
                    audit.record(db, actor="stage-c-ci", action="stage-c.refresh_reconcile.dry_run",
                                 entity_type="task", entity_key=task.key, task_id=task.id,
                                 after={"request_audit_id": request.id, "code": exc.code})
                db.commit()
                outcomes.append({"task": task.key, "outcome": "BLOCKED", "reasons": [exc.code]})
            except Exception:
                db.rollback()
                if mode == "dry-run":
                    audit.record(db, actor="stage-c-ci", action="stage-c.refresh_reconcile.dry_run",
                                 entity_type="task", entity_key=task.key, task_id=task.id,
                                 after={"request_audit_id": request.id, "code": "EVIDENCE_UNAVAILABLE"})
                    db.commit()
                outcomes.append({"task": task.key, "outcome": "BLOCKED", "reasons": ["EVIDENCE_UNAVAILABLE"]})
                # Missing evidence is not a refusal: the request stays pending for a later tick (bounded by its 24h
                # life), but it must not suppress this tick's normal merge recovery.
            # Neither a dry run nor an applied or refused request suppresses this tick's normal merge recovery: the
            # checks below decide as always (a task the refresh just re-labelled is no merge block any more).
            # The commit or rollback above released the row lock: take it again, or leave the task to the next tick.
            task = db.scalar(select(models.Task).where(models.Task.id == task_id,
                             models.Task.status.in_((enums.TaskStatus.REVIEW, enums.TaskStatus.BLOCKED)))
                             .with_for_update(skip_locked=True).execution_options(populate_existing=True))
            if task is None:
                continue
            stage = ((task.context or {}).get("improvement") or {}).get("stage")
        if (task.status == enums.TaskStatus.BLOCKED
                and stage_c_ci.merge_recovery_block(db, task) is None):
            db.commit()
            continue
        if stage not in ("PR_OPEN", "CI", "READY_TO_MERGE", "MERGED", "VERIFYING") or admission(db, task,
                                                                                                read_only=True):
            db.commit()
            continue
        try:
            # A PR number is not a globally unique identity. Never reconcile old private-repo tasks
            # against a same-numbered PR in the new public repository after a cutover. Inside the
            # try: malformed history must leave only this task waiting, not abort the pass. Only the
            # PR-polling stages: MERGED/VERIFYING judge the merge commit, not the PR.
            if (stage in ("PR_OPEN", "CI", "READY_TO_MERGE")
                    and published_pr(task) is not None and published_pr_number(task) is None):
                outcomes.append({"task": task.key, "outcome": "WAITING",
                                 "reason": "published_pr_identity_mismatch"})
                db.commit()
                continue
            if stage in ("PR_OPEN", "CI", "READY_TO_MERGE"):
                number = published_pr_number(task)
                if number is None:
                    raise ValueError("missing PR identity")
                publisher, contexts = repo_guardian_github.merge_statuses(policy)
                facts = stage_c_ci.gh_facts(REPOSITORY, number, set(policy["workflows"]),
                                            publisher=publisher, status_contexts=contexts)
                out = stage_c_ci.ingest(db, task, facts, repository=REPOSITORY,
                                        founder_login=stage_c_merge_gate.FOUNDER, tracked_branch="main",
                                        required_statuses=contexts,
                                        head_repository=repo_guardian_github.publish_repository(policy, REPOSITORY))
                if out["outcome"] == "REPAIR":
                    task.status = enums.TaskStatus.READY  # normal admission/budgets gate the repair
            elif stage == "VERIFYING":
                out = stage_c_verify.step(db, task, {})
            elif stage_c_handoff.imported(db, task):
                # A production handoff: the deploy that matters is production's, which production verifies with its
                # own runtime (stage_c_handoff VERIFIED). Stage C reads only main CI on the merge commit for the report
                # (a red main still blocks here) and never judges its own host's SHAs as that task's deploy.
                merge = stage_c_verify._evidence(task, "MERGED").get("merge_commit")
                publisher, contexts = repo_guardian_github.merge_statuses(policy)
                facts = stage_c_verify.gh_facts(REPOSITORY, merge, None, set(policy["workflows"]),
                                              publisher=publisher, status_contexts=contexts)
                stage_c_handoff.record_main_ci(task, merge, facts.get("main_ci"))
                out = stage_c_verify.step(db, task, {"main_ci": facts.get("main_ci"), "live_contains_merge": None})
            else:
                merge = stage_c_verify._evidence(task, "MERGED").get("merge_commit")
                shas = live_shas(db)
                publisher, contexts = repo_guardian_github.merge_statuses(policy)
                facts = stage_c_verify.gh_facts(REPOSITORY, merge, shas[0] if shas else None,
                                              set(policy["workflows"]), publisher=publisher,
                                              status_contexts=contexts)
                if shas:
                    worker_facts = stage_c_verify.gh_facts(REPOSITORY, merge, shas[1], set(policy["workflows"]),
                                                           publisher=publisher, status_contexts=contexts)
                    facts["live_contains_merge"] = (facts.get("live_contains_merge") is True
                                                   and worker_facts.get("live_contains_merge") is True)
                    results = (facts.get("main_ci"), worker_facts.get("main_ci"))
                    facts["main_ci"] = ("failure" if "failure" in results else
                                        "success" if results == ("success", "success") else None)
                else:
                    facts["live_contains_merge"] = None
                out = stage_c_verify.step(db, task, facts)
            db.commit()
            outcomes.append({"task": task.key, "outcome": out["outcome"]})
        except Exception:
            db.rollback()
            outcomes.append({"task": task.key, "outcome": "WAITING", "reason": "evidence_unavailable"})
    return outcomes
