"""C3 Desk surface: request a plan, read it, release one planned subtask. Founder identity comes from the verified
principal (approval_identity.require_founder), never from the body. Nothing here runs a coder: planning creates
BACKLOG tasks. A subtask is RELEASED through the existing founder-only production -> Stage C handoff
(POST /tasks/{key}/handoff: DEPENDENCIES_OPEN refuses it while an earlier subtask is not DONE); the Stage C per-task
founder grant is the execution gate. There is deliberately no second release route.

    POST /tasks/{key}/plan                     {"paths": [...]}  -> plan view (founder)
    GET  /tasks/{key}/plan                                       -> plan view

Plan view (schema "plan.v1", stable): see docs/AUTONOMOUS_AGENT_ARCHITECTURE.md, "Objective planner (C3)".
"""
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import approval_identity, audit, business_reconciler, enums, models, planner
from app.db import get_db

router = APIRouter()


class PlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str]


def _task(db: Session, key: str, lock: bool = False) -> models.Task:
    q = select(models.Task).where(models.Task.key == key)
    task = db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)
    if task is None:
        raise HTTPException(404, f"{key} not found")
    return task


def _ctx(task: models.Task) -> dict:
    return task.context if isinstance(task.context, dict) else {}


def _reasoner():
    """The model path from the API process: only when a reasoner is reachable (REASONER_URL, as the worker's
    providers.default_providers). Otherwise None: the request is recorded and the worker's tick plans it."""
    if not os.environ.get("REASONER_URL"):
        return None
    from app import providers
    return planner.provider_reasoner(providers.default_providers()["claude"])


def view(db: Session, task: models.Task, outcome: str | None = None) -> dict:
    ctx, state = _ctx(task), planner._state(task)
    request = ctx.get("plan_request") if isinstance(ctx.get("plan_request"), dict) else None
    subs = list(db.scalars(select(models.Task).where(
        models.Task.created_by == planner.ACTOR, models.Task.dedupe_key.like(f"plan:{task.key}:%")).order_by(models.Task.id)))
    by_id = {t.id: t for t in subs}
    deps: dict[int, list[models.Task]] = {t.id: [] for t in subs}
    for d in db.scalars(select(models.TaskDependency).where(models.TaskDependency.task_id.in_(list(by_id)))) if subs else ():
        dep = db.get(models.Task, d.depends_on_id)
        if dep is not None:
            deps[d.task_id].append(dep)
    out = []
    for t in subs:
        c = _ctx(t)
        meta = c.get("planner") if isinstance(c.get("planner"), dict) else {}
        blocked = [d.key for d in deps[t.id] if d.status != enums.TaskStatus.DONE]
        out.append({"key": t.key, "ref": meta.get("ref"), "index": meta.get("index"), "title": t.title,
                    "objective": t.objective, "success_criteria": t.success_criteria, "status": t.status.value,
                    "paths": list((c.get("stage_c") or {}).get("paths") or []),
                    "depends_on": [d.key for d in deps[t.id]], "blocked_by": blocked,
                    "releasable": t.status == enums.TaskStatus.BACKLOG and not blocked,
                    "released": t.status != enums.TaskStatus.BACKLOG})
    return {"schema": "plan.v1", "task": task.key,
            "state": state.get("state") or ("REQUESTED" if request else "NONE"),
            "outcome": outcome, "scope": list(request.get("paths") or []) if request else None,
            "failures": int(state.get("failures", 0)), "reason": state.get("reason"),
            "next_attempt_at": state.get("next_attempt_at"),
            "autonomous_planning": business_reconciler.autonomous_planning(),
            "max_subtasks": planner.MAX_SUBTASKS, "subtasks": out}


@router.get("/tasks/{key}/plan")
def get_plan(key: str, db: Session = Depends(get_db)) -> dict:
    return view(db, _task(db, key))


@router.post("/tasks/{key}/plan")
def request_plan(key: str, body: PlanBody, request: Request, db: Session = Depends(get_db)) -> dict:
    who = approval_identity.require_founder(request)
    try:
        scope = planner.parse_scope(body.paths)
    except planner.PlanRefused:
        raise HTTPException(422, "scope_invalid: invalid planning paths") from None
    task = _task(db, key, lock=True)
    ctx = _ctx(task)
    if task.status in business_reconciler.CLOSED or int(ctx.get("depth") or 0) >= 1 or isinstance(ctx.get("planner"), dict):
        db.rollback()
        raise HTTPException(409, f"{key} is closed or is itself a proposed task and cannot be planned")
    existing = ctx.get("plan_request")
    if isinstance(existing, dict):
        if existing.get("paths") != scope:
            db.rollback()
            raise HTTPException(409, "a plan was already requested for this task with a different scope")
    else:
        task.context = {**ctx, "plan_request": {"paths": scope}}
        audit.record(db, actor=who.id, action="planner.request", entity_type="task", entity_key=task.key,
                     task_id=task.id, reason="founder requested a plan", after={"paths": scope})
        db.commit()
    reasoner = _reasoner()
    outcome = "no_reasoner" if reasoner is None else planner.plan(db, task, reasoner)["state"]
    db.refresh(task)
    return view(db, task, outcome)
