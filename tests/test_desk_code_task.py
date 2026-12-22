"""The founder creates a code task in the Desk. It is what Stage C admission accepts, and it runs nothing by itself."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import approval_identity, desk, enums, main, models, registry, schemas, stage_c_worker, worker

FOUNDER = SimpleNamespace(state=SimpleNamespace(principal=approval_identity.founder("founder@example.invalid")))
BODY = {"text": "Cover a goal without a target", "agent": "developer", "project": "company-os",
        "success_criteria": "a new test covers it and passes", "code_paths": ["tests/test_goals.py"]}


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([models.Agent(key="developer", role="Software", enabled=True),
                         models.Agent(key="ceo", role="Coordination", enabled=True),
                         models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE,
                                        priority=enums.Priority.P1, repository="Seerxo/Acthelm")])
        session.commit()
        yield session


def _tasks(db):
    return list(db.scalars(select(models.Task)))


def test_a_code_task_is_admissible_and_waits(db, monkeypatch):
    out = main.founder_desk_command(schemas.DeskCommand(**BODY), db, FOUNDER)
    task, = _tasks(db)
    assert out["status"] == "BACKLOG" and task.status == enums.TaskStatus.BACKLOG
    assert stage_c_worker.admission(db, task) is None
    scope = task.context["stage_c"]
    assert scope["paths"] == ["tests/test_goals.py"] and "app/goals.py" in scope["context"]
    assert worker._admission_gate(db, task, registry.load())[0] == "code_write_disabled"
    # A scope the Desk cannot show as it is (redacted) or that is malformed is not shown at all.
    for paths in (["app/x.py", "app/" + "ghp_" + "a" * 36], ["a", "a"], "app/x.py"):
        assert desk._context_view(SimpleNamespace(context={"stage_c": {"paths": paths}})) is None
    assert desk._code_files() == {"company-os": sorted(stage_c_worker.SAFE_FILES)}


@pytest.mark.parametrize("change", [
    {"code_paths": ["app/main.py"]}, {"code_paths": ["tests/test_goals.py"] * 2}, {"risk_level": "MEDIUM"},
    {"project": None}, {"agent": "ceo"}, {"success_criteria": "done"}, {"success_criteria": None},
], ids=["file", "twice", "risk", "project", "agent", "short", "none"])
def test_what_admission_refuses_is_not_stored(db, change):
    with pytest.raises(HTTPException) as e:
        main.founder_desk_command(schemas.DeskCommand(**{**BODY, **change}), db, FOUNDER)
    assert e.value.status_code == 422 and _tasks(db) == []


@pytest.mark.parametrize("request_", [None, SimpleNamespace(state=SimpleNamespace(principal=approval_identity.from_caller("local")))],
                         ids=["nobody", "operator"])
def test_only_the_founder_creates_one(db, request_):
    with pytest.raises(HTTPException) as e:
        main.founder_desk_command(schemas.DeskCommand(**BODY), db, request_)
    assert e.value.status_code in (401, 403) and _tasks(db) == []


def test_an_ordinary_request_is_unchanged(db):
    main.founder_desk_command(schemas.DeskCommand(text="Look at the goals", agent="developer"), db, FOUNDER)
    task, = _tasks(db)
    assert task.status == enums.TaskStatus.READY and "write" not in task.context and task.context["autonomous"] is False
