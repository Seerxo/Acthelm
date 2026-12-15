"""One founder objective -> ordered, dependency-linked Stage C code subtasks (C3), by deterministic policy.

A founder task carries `context.plan_request = {"paths": [...]}` (the allowed exact files, or directories ending in "/").
The reasoner (any callable; production passes a providers.Provider through `provider_reasoner`) only PROPOSES; this
module decides. Nothing a model returns is trusted:

- the proposal is validated whole (`validate_plan`): 1..MAX_SUBTASKS, ordered, acyclic, `depends_on` only to EARLIER
  subtasks, no duplicates, bounded text, write paths inside the allowed scope, never a secret path, an infra path only
  when the scope lists that exact file, no absolute/parent/glob/backslash path. Any violation refuses the WHOLE plan
  with a visible reason on the parent (`context.planning`); nothing is repaired or dropped silently;
- a valid plan creates every subtask in one transaction as BACKLOG, autonomous False, LOW risk, approval_required False (the founder's release is the gate;
  a handoff-eligible task, stage_c_handoff._eligible_text refuses approval_required),
  depth 1, owned by the developer, linked with task_dependencies. Planning never creates a grant, a run, a PR, a
  release or a merge. The founder releases each subtask (POST /tasks/{key}/status READY); worker.ready_refusal refuses
  a planner subtask while an earlier one is not DONE, and Stage C admission still applies;
- the pause fence stops planning (unreadable = paused); a model/provider error or an invalid plan is a counted,
  backed-off failure that ends in a terminal FAILED state after MAX_FAILURES (the founder decides), never a loop;
- every model call counts against MAX_CALLS_PER_DAY (audit rows), failed or not;
- one planner per parent: the commit that counts the call also records a claim (`context.planning.claim`, CLAIM_TTL). A
  second request meanwhile is `in_progress`, without a model call. Whoever no longer holds the claim when its model
  answers writes nothing (`superseded`). A crashed planner's claim expires, then the parent can be planned again;
- `run_pending` (the unattended sweep) also needs RECONCILER_AUTONOMOUS_PLANNING=true; `plan` itself is the
  founder-invoked entry point and honors pause, budget, idempotency and backoff either way.
"""
import json
import logging
import re
import tempfile
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from pydantic import BaseModel, ConfigDict, StrictStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, business_reconciler, coder_source, control, enums, keys, models
from app.redact import redact

log = logging.getLogger("company.planner")

ACTOR = "task-planner"
MAX_SUBTASKS = 8
MAX_PATHS = 20            # Stage C's own per-task write bound
MAX_SCOPE = 50
MAX_TITLE, MAX_OBJECTIVE, MAX_CRITERIA, MAX_PATH = 200, 2000, 1000, 200
MAX_PLAN_BYTES = 60_000
MAX_FAILURES = 3
BACKOFF = (timedelta(minutes=15), timedelta(hours=1))   # after failure 1, 2; the 3rd is terminal
MAX_CALLS_PER_DAY = 10
MAX_PLANS_PER_SWEEP = 1
CALL_ACTION = "planner.call"
CLAIM_TTL = timedelta(minutes=10)   # longer than one call: provider_reasoner's 300 s plus 60 s for the remote reasoner's HTTP
BUDGET_LOCK = 0x706C616E            # pg_advisory_xact_lock key ("plan"): the daily count and the call it allows are one step

Reasoner = Callable[[str, dict], dict]   # (prompt, json schema) -> proposal dict; raises on any provider failure


class PlanRefused(Exception):
    """The proposal (or the request) breaks a rule. `str(exc)` is the visible reason."""


class PlannerInfraError(Exception):
    """The model/provider could not answer (quota, auth, rate limit, timeout, no output)."""


class Subtask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ref: StrictStr
    title: StrictStr
    objective: StrictStr
    success_criteria: StrictStr
    write_paths: list[StrictStr]
    depends_on: list[StrictStr]


class PlanProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    subtasks: list[Subtask]


# ---------------------------------------------------------------- paths

_GLOB = set("*?[]{}!$`<>|;&\"'")
_SECRET_PARTS = {".git", ".ssh", ".aws", ".gnupg", ".codex", ".claude", "auth.json", "credentials.json", ".netrc",
                 ".npmrc", ".pypirc", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "authorized_keys"}
_SECRET_WORDS = ("secret", "credential", "password", "passwd", "private_key", "privatekey", "token")
_SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx", ".crt", ".kdbx")


def _structural(path: str, *, directory: bool = False) -> str:
    """Why `path` is not a plain relative repo path, or '' when it is."""
    if not isinstance(path, str) or not path:
        return "empty path"
    if len(path) > MAX_PATH:
        return "path too long"
    if "\\" in path:
        return "backslash in path"
    if any(ord(c) < 32 or ord(c) == 127 for c in path) or unicodedata.normalize("NFC", path) != path:
        return "control or non-normalized characters in path"
    if path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", path):
        return "absolute path"
    if any(c in _GLOB for c in path) or " " in path:
        return "glob or shell characters in path"
    parts = path.rstrip("/").split("/") if directory else path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "parent, empty or dot segment in path"
    return ""


def is_secret_path(path: str) -> bool:
    lowered = [p.lower() for p in path.split("/") if p]
    return any(p in _SECRET_PARTS or p.startswith(".env") or p.endswith(_SECRET_SUFFIXES)
               or any(w in p for w in _SECRET_WORDS) for p in lowered)


def is_infra_path(path: str) -> bool:
    """CI, deploy, container and policy paths: what Stage C's exporter itself refuses (coder_source._safe_path)."""
    return not coder_source._safe_path(path.rstrip("/")) or any(
        p.lower() in ("deploy", "infra", "terraform", "k8s", "helm") for p in path.split("/"))


def parse_scope(raw) -> list[str]:
    """The founder's allowed scope. Entries are exact files or directories ending in '/'. Secrets are never allowed,
    not even listed; an infra path is allowed only as itself (an exact entry)."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SCOPE or not all(isinstance(p, str) for p in raw):
        raise PlanRefused(f"scope_invalid: plan_request.paths must be 1..{MAX_SCOPE} strings")
    for p in raw:
        why = _structural(p, directory=p.endswith("/"))
        if why:
            raise PlanRefused(f"scope_invalid: {p!r}: {why}")
        if is_secret_path(p):
            raise PlanRefused(f"scope_invalid: {p!r} is a secret path and can never be in scope")
        if p.endswith("/") and is_infra_path(p):
            raise PlanRefused(f"scope_invalid: {p!r} is an infra directory; list exact files instead")
    if len({p.casefold() for p in raw}) != len(raw):
        raise PlanRefused("scope_invalid: duplicate scope entries")
    return list(raw)


def check_write_path(path: str, scope: list[str]) -> str:
    """'' when allowed, else the reason."""
    why = _structural(path)
    if why:
        return why
    if is_secret_path(path):
        return "secret path"
    if path in scope:
        return ""                                   # explicitly listed: even an infra file
    if is_infra_path(path):
        return "infra path not explicitly listed in scope"
    if any(s.endswith("/") and path.startswith(s) for s in scope):
        return ""
    return "outside the allowed scope"


# ---------------------------------------------------------------- validation

def validate_plan(raw, scope: list[str]) -> list[Subtask]:
    """The proposal, or PlanRefused with the first violated rule. Never edits the proposal."""
    try:
        if len(json.dumps(raw, ensure_ascii=False)) > MAX_PLAN_BYTES:
            raise PlanRefused("oversize: plan exceeds the byte bound")
        plan = PlanProposal.model_validate(raw)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PlanRefused(f"malformed_plan: {type(exc).__name__}") from None
    subs = plan.subtasks
    if not 1 <= len(subs) <= MAX_SUBTASKS:
        raise PlanRefused(f"oversize: {len(subs)} subtasks (allowed 1..{MAX_SUBTASKS})")
    refs = [s.ref for s in subs]
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", r) for r in refs):
        raise PlanRefused("malformed_plan: ref must be 1..40 of [A-Za-z0-9_-]")
    if len(set(refs)) != len(refs):
        raise PlanRefused("duplicate: repeated subtask ref")
    titles = [" ".join(s.title.split()).casefold() for s in subs]
    if len(set(titles)) != len(titles):
        raise PlanRefused("duplicate: repeated subtask title")
    # Cycle check on the declared graph first, so a cycle is reported as one (a back edge is also a forward dependency).
    edges = {s.ref: s.depends_on for s in subs}
    state: dict[str, int] = {}

    def visit(node: str) -> None:
        state[node] = 1
        for dep in edges.get(node, ()):
            if state.get(dep) == 1:
                raise PlanRefused(f"cycle: {node} -> {dep}")
            if dep in edges and state.get(dep) is None:
                visit(dep)
        state[node] = 2
    for r in refs:
        if state.get(r) is None:
            visit(r)
    seen: set[str] = set()
    for s in subs:
        if not 3 <= len(s.title.strip()) <= MAX_TITLE:
            raise PlanRefused(f"oversize: {s.ref} title must be 3..{MAX_TITLE} characters")
        if not 1 <= len(s.objective.strip()) <= MAX_OBJECTIVE:
            raise PlanRefused(f"oversize: {s.ref} objective must be 1..{MAX_OBJECTIVE} characters")
        if not 10 <= len(s.success_criteria.strip()) <= MAX_CRITERIA:
            raise PlanRefused(f"oversize: {s.ref} success_criteria must be 10..{MAX_CRITERIA} characters")
        for text in (s.title, s.objective, s.success_criteria):
            if redact(text) != text:
                raise PlanRefused(f"secret_like_text: {s.ref} contains credential-shaped or unscannable text")
        if len(set(s.depends_on)) != len(s.depends_on) or len(s.depends_on) > MAX_SUBTASKS - 1:
            raise PlanRefused(f"duplicate: {s.ref} repeats a dependency")
        for dep in s.depends_on:
            if dep not in seen:
                raise PlanRefused(f"forward_dependency: {s.ref} depends on {dep}, which is not an earlier subtask")
        if not 1 <= len(s.write_paths) <= MAX_PATHS:
            raise PlanRefused(f"oversize: {s.ref} needs 1..{MAX_PATHS} write paths")
        if len({p.casefold() for p in s.write_paths}) != len(s.write_paths):
            raise PlanRefused(f"duplicate: {s.ref} repeats a write path")
        for p in s.write_paths:
            if why := check_write_path(p, scope):
                raise PlanRefused(f"path_refused: {s.ref} {p!r}: {why}")
        seen.add(s.ref)
    return subs


# ---------------------------------------------------------------- reasoner

def _schema() -> dict:
    from app import worker  # late: the worker imports the materializer and, through it, this package's siblings
    return worker._strict(worker._inline(PlanProposal.model_json_schema()))


def build_prompt(parent: models.Task, scope: list[str]) -> str:
    return ("Split ONE founder objective for a code change into ordered subtasks. Return JSON only.\n"
            f"Rules: at most {MAX_SUBTASKS} subtasks; each has a unique ref, title, objective, success_criteria, "
            "write_paths (exact repository-relative files, only from the allowed scope) and depends_on (refs of "
            "EARLIER subtasks only). No secrets, no workflow or infra files, no globs.\n"
            f"Allowed scope: {json.dumps(scope)}\n"
            f"Objective: {redact(parent.objective or parent.title or '')}")


def provider_reasoner(provider) -> Reasoner:
    """Adapt a providers.Provider (or RemoteProvider) to the Reasoner shape: one bounded turn, no repository."""
    def call(prompt: str, schema: dict) -> dict:
        with tempfile.TemporaryDirectory(prefix="planner-") as scratch:
            result = provider.run(prompt, schema, cwd=scratch, timeout_s=300, max_turns=1)
        if not result.ok:
            raise PlannerInfraError(result.health.value)
        return result.output
    return call


# ---------------------------------------------------------------- state

def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _state(parent: models.Task) -> dict:
    ctx = parent.context if isinstance(parent.context, dict) else {}
    return ctx.get("planning") if isinstance(ctx.get("planning"), dict) else {}


def _set_state(parent: models.Task, state: dict) -> None:
    parent.context = {**(parent.context if isinstance(parent.context, dict) else {}), "planning": state}


def _calls_today(db: Session, now: datetime) -> int:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count()).select_from(models.AuditLog).where(
        models.AuditLog.action == CALL_ACTION, models.AuditLog.occurred_at >= day.replace(tzinfo=None))) or 0


def _lost_claim(db: Session, parent: models.Task, claim: str | None) -> bool:
    """Re-read the parent under its row lock (held until the caller commits): is `claim` no longer the recorded one?"""
    db.refresh(parent, with_for_update=True)
    return _state(parent).get("claim") != claim


def _superseded(db: Session) -> dict:
    db.rollback()    # another planner took the expired claim over: its outcome stands, this one writes nothing
    return {"state": "superseded", "created": []}


def _public_plan_reason(exc: PlanRefused) -> str:
    """Expose only fixed validation categories, never exception text."""
    for code in (
        "malformed_plan", "oversize", "duplicate", "cycle",
        "secret_like_text", "forward_dependency", "path_refused",
    ):
        if str(exc).startswith(code + ":"):
            return code
    return "invalid_plan"


def _public_provider_reason(exc: PlannerInfraError) -> str:
    """Allowlisted provider health codes; no raw provider diagnostics."""
    for code in (
        "AVAILABLE", "CREDENTIALS_CONFIGURED", "AUTH_REQUIRED",
        "RATE_LIMITED", "QUOTA_EXHAUSTED", "BROKEN",
        "DISABLED", "METERED_BLOCKED",
    ):
        if str(exc) == code:
            return "PlannerInfraError: " + code
    return "provider unavailable"


def _fail(db: Session, parent: models.Task, state: dict, kind: str, why: str, now: datetime, final: bool = False) -> dict:
    if _lost_claim(db, parent, state.get("claim")):
        return _superseded(db)
    failures = int(state.get("failures", 0)) + 1
    terminal = final or failures >= MAX_FAILURES
    reason = redact(f"{kind}: {why}")[:500]
    new = {"state": "FAILED" if terminal else "RETRY", "failures": failures, "kind": kind, "reason": reason,
           **({} if terminal else {"next_attempt_at": (now + BACKOFF[min(failures - 1, len(BACKOFF) - 1)]).isoformat()})}
    _set_state(parent, new)
    audit.record(db, actor=ACTOR, action="planner.failed" if terminal else "planner.refused", entity_type="task",
                 entity_key=parent.key, task_id=parent.id, reason=reason, after={"failures": failures})
    db.commit()
    return {"state": new["state"], "reason": reason, "failures": failures, "created": []}


def plan(db: Session, parent: models.Task, reasoner: Reasoner, now: datetime | None = None) -> dict:
    """Plan `parent`'s objective once. Returns {"state", "created", ...}; commits. Never raises for a model/plan fault."""
    now = _now(now)
    if control.paused_or_unreadable(db):
        return {"state": "paused", "created": []}
    db.refresh(parent, with_for_update=True)
    ctx = parent.context if isinstance(parent.context, dict) else {}
    request, state = ctx.get("plan_request"), _state(parent)
    if not isinstance(request, dict):
        return {"state": "no_request", "created": []}
    if state.get("state") in ("PLANNED", "FAILED"):
        return {"state": state["state"], "created": []}     # idempotent / bounded: the founder decides after FAILED
    if parent.status in business_reconciler.CLOSED:
        return {"state": "parent_closed", "created": []}
    if state.get("next_attempt_at") and datetime.fromisoformat(state["next_attempt_at"]) > now:
        return {"state": "backoff", "until": state["next_attempt_at"], "created": []}
    if state.get("claim_until") and datetime.fromisoformat(state["claim_until"]) > now:
        return {"state": "in_progress", "created": []}
    # BACKLOG is outside the open-dedupe index (enums.OPEN_TASK_STATES), so check explicitly: a parent that already has
    # planned subtasks (a reset state) is never planned twice. Only the claim holder creates them, so this cannot race.
    if db.scalar(select(models.Task.id).where(models.Task.dedupe_key.like(f"plan:{parent.key}:%")).limit(1)):
        return {"state": "duplicate", "created": []}
    if int(ctx.get("depth") or 0) >= 1:
        return _fail(db, parent, state, "planning_refused", "only a founder task (depth 0) can be planned", now, final=True)
    if db.get_bind().dialect.name == "postgresql":   # planners of DIFFERENT parents share the budget; released by the commit
        db.execute(select(func.pg_advisory_xact_lock(BUDGET_LOCK)))
    try:
        scope = parse_scope(request.get("paths"))
    except PlanRefused:
        return _fail(db, parent, state, "planning_refused", "scope_invalid", now, final=True)   # retrying cannot fix the input
    if _calls_today(db, now) >= MAX_CALLS_PER_DAY:
        return {"state": "daily_budget", "created": []}
    audit.record(db, actor=ACTOR, action=CALL_ACTION, entity_type="task", entity_key=parent.key, task_id=parent.id,
                 reason="planning model call")
    state = {**state, "claim": uuid.uuid4().hex, "claim_until": (now + CLAIM_TTL).isoformat()}
    _set_state(parent, state)
    db.commit()    # the call is counted even if the process dies mid-call; the claim outlives the row lock this releases
    try:
        raw = reasoner(build_prompt(parent, scope), _schema())
    except PlannerInfraError as exc:
        return _fail(db, parent, state, "provider_error", _public_provider_reason(exc), now)
    except Exception:  # noqa: BLE001 - provider faults remain counted and backed off
        return _fail(db, parent, state, "provider_error", "provider unavailable", now)
    try:
        subs = validate_plan(raw, scope)
    except PlanRefused as exc:
        return _fail(db, parent, state, "plan_refused", _public_plan_reason(exc), now)
    return _create(db, parent, subs, state["claim"], now)


def _create(db: Session, parent: models.Task, subs: list[Subtask], claim: str, now: datetime) -> dict:
    if _lost_claim(db, parent, claim):
        return _superseded(db)
    developer = db.scalar(select(models.Agent).where(models.Agent.key == "developer"))
    pctx = parent.context if isinstance(parent.context, dict) else {}
    made: dict[str, models.Task] = {}
    try:
        for i, s in enumerate(subs, 1):
            task = models.Task(
                title=" ".join(s.title.split()), description=f"Planned from {parent.key} ({i}/{len(subs)}); BACKLOG until the founder releases it.",
                objective=s.objective.strip(), success_criteria=s.success_criteria.strip(),
                status=enums.TaskStatus.BACKLOG, priority=parent.priority, risk_level=enums.RiskLevel.LOW,
                approval_required=False, assigned_agent_id=developer.id if developer else None,
                goal_id=parent.goal_id, project_id=parent.project_id, business_unit_id=parent.business_unit_id,
                created_by=ACTOR, dedupe_key=f"plan:{parent.key}:{s.ref}"[:200],
                context={"parent": parent.key, "depth": 1, "kind": "code_change", "policy": "PLANNER",
                         "autonomous": False, "write": True, "stage_c": {"paths": list(s.write_paths)},
                         "scope": pctx.get("scope") or f"plan:{parent.key}",
                         "planner": {"parent": parent.key, "ref": s.ref, "index": i, "of": len(subs),
                                     "depends_on": list(s.depends_on)}})
            keys.add_with_key(db, task, "TASK")
            made[s.ref] = task
            for dep in s.depends_on:
                db.add(models.TaskDependency(task_id=task.id, depends_on_id=made[dep].id))
            audit.record(db, actor=ACTOR, action="task.create", entity_type="task", entity_key=task.key, task_id=task.id,
                         reason=f"planned subtask {i}/{len(subs)} of {parent.key}: BACKLOG, founder release required")
        _set_state(parent, {"state": "PLANNED", "failures": int(_state(parent).get("failures", 0)),
                            "tasks": [t.key for t in made.values()], "planned_at": now.isoformat()})
        audit.record(db, actor=ACTOR, action="planner.planned", entity_type="task", entity_key=parent.key,
                     task_id=parent.id, reason=f"{len(made)} BACKLOG subtasks")
        db.commit()
    except keys.DuplicateOpenWork:
        db.rollback()    # a concurrent planner won: its plan stands, this one writes nothing
        return {"state": "duplicate", "created": []}
    return {"state": "PLANNED", "created": [t.key for t in made.values()]}


def run_pending(db: Session, reasoner: Reasoner, now: datetime | None = None) -> list[dict]:
    """Unattended sweep: needs RECONCILER_AUTONOMOUS_PLANNING=true and no pause; at most MAX_PLANS_PER_SWEEP plans."""
    if not business_reconciler.autonomous_planning() or control.paused_or_unreadable(db):
        return []
    out, attempts = [], 0
    for parent in db.scalars(select(models.Task).where(
            models.Task.status.notin_(business_reconciler.CLOSED)).order_by(models.Task.id)).all():
        ctx = parent.context if isinstance(parent.context, dict) else {}
        if not isinstance(ctx.get("plan_request"), dict) or _state(parent).get("state") in ("PLANNED", "FAILED"):
            continue
        result = plan(db, parent, reasoner, now)
        out.append({"task": parent.key, **result})
        if result["state"] not in ("backoff", "in_progress", "duplicate", "paused", "daily_budget"):   # no model call
            attempts += 1
        if attempts >= MAX_PLANS_PER_SWEEP or result["state"] in ("paused", "daily_budget"):
            break
    return out


# ---------------------------------------------------------------- tick, founder-only gate

def founder_only_refusal(task: models.Task, who) -> str | None:
    """Planned subtasks are released by the verified founder only: not a host operator, not the admin credential."""
    ctx = task.context if isinstance(task.context, dict) else {}
    if isinstance(ctx.get("planner"), dict) and not getattr(who, "is_founder", False):
        return "a planned subtask is released by the verified founder only"
    return None


def tick(db: Session, providers: dict, now: datetime | None = None) -> dict | None:
    """The worker tick's planning step. None (nothing done, no model call) unless RECONCILER_AUTONOMOUS_PLANNING=true.
    At most MAX_PLANS_PER_SWEEP plans; the first runnable provider answers. Returns a small heartbeat record."""
    from app.providers import RUNNABLE_HEALTH
    if not business_reconciler.autonomous_planning():
        return None
    provider = providers.get("claude")
    if provider is None or provider.health_check()[0] not in RUNNABLE_HEALTH:
        return {"ran": False, "why": "no_provider"}
    results = run_pending(db, provider_reasoner(provider), now)
    return {"ran": True, "plans": [{"task": r["task"], "state": r["state"]} for r in results]}
