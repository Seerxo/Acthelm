"""C3 planner on the disposable PostgreSQL: real row locks, FK dependencies and the open-dedupe index.
Requires EXTERNAL_RELEASE_TEST_DATABASE_URL pointing at the disposable database company_external_release_test."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import enums, models, planner, planner_api, worker
from tests.test_planner import Fake, plan3

URL = os.environ.get("EXTERNAL_RELEASE_TEST_DATABASE_URL")
T = enums.TaskStatus
SCOPE = ["app/", "tests/", "docs/notes.md"]


@pytest.fixture
def engine():
    if not URL:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI requires the disposable PostgreSQL URL; skipping is forbidden")
        pytest.skip("disposable PostgreSQL URL not supplied")
    if make_url(URL).database != "company_external_release_test":
        pytest.fail("Only the disposable external-release test database is allowed")
    schema = f"plan_{uuid.uuid4().hex[:12]}"
    admin = create_engine(URL)
    with admin.begin() as c:
        c.exec_driver_sql(f"CREATE SCHEMA {schema}")
    eng = create_engine(make_url(URL).update_query_dict({"options": f"-csearch_path={schema}"}))
    models.Base.metadata.create_all(eng)
    with Session(eng) as db:
        db.add(models.Agent(key="developer", role="developer", enabled=True))
        db.add(models.Task(key="TASK-0500", title="objective", objective="Split", success_criteria="plan exists",
                           status=T.BACKLOG, risk_level=enums.RiskLevel.LOW,
                           context={"plan_request": {"paths": SCOPE}}))
        db.commit()
    try:
        yield eng
    finally:
        eng.dispose()
        with admin.begin() as c:
            c.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        admin.dispose()


def test_plan_creates_ordered_backlog_subtasks_and_is_idempotent(engine):
    fake = Fake(plan3())
    with Session(engine) as db:
        parent = db.scalar(select(models.Task).where(models.Task.key == "TASK-0500"))
        assert planner.plan(db, parent, fake)["state"] == "PLANNED"
        assert planner.plan(db, parent, fake)["state"] == "PLANNED" and fake.calls == 1
        v = planner_api.view(db, parent)
        assert [s["status"] for s in v["subtasks"]] == ["BACKLOG"] * 3
        assert [s["releasable"] for s in v["subtasks"]] == [True, False, False]
        a, b, c = (db.scalar(select(models.Task).where(models.Task.key == s["key"])) for s in v["subtasks"])
        assert "not DONE: " + a.key in worker.ready_refusal(db, b)
        assert worker.release_dependency_waits(db) == []
        a.status = T.DONE
        db.commit()
        assert "earlier planned subtasks" not in (worker.ready_refusal(db, b) or "")
        assert b.key in worker.ready_refusal(db, c)
        assert db.scalar(select(func.count()).select_from(models.TaskDependency)) == 3

