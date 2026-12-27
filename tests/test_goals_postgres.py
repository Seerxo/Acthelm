"""PATCH /goals/{id} reads the goal under its row lock, on real PostgreSQL (SQLite has no row locks)."""
import threading

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import enums, main, models, schemas
from tests.test_goals import FOUNDER, SEL
from tests.test_worker_ownership_postgres import engine  # noqa: F401


def test_activation_waits_for_an_edit_that_takes_the_measure_away(engine):  # noqa: F811
    with Session(engine) as db:
        db.add(models.Goal(title="Grow reach", metric="views", target="10", baseline="0", metric_selector=SEL))
        db.commit()
    answer = []

    def activate():
        with Session(engine) as other:
            other.get(models.Goal, 1)                       # already read: the lock must read it again
            started.set()
            try:
                answer.append(main.update_goal(1, schemas.GoalUpdate(status=enums.GoalStatus.ACTIVE), other, FOUNDER))
            except HTTPException as e:
                answer.append(e.status_code)
    started, thread = threading.Event(), threading.Thread(target=activate)
    with Session(engine) as db:
        db.scalar(select(models.Goal).with_for_update()).metric_selector = None
        db.flush()
        thread.start()
        assert started.wait(10)
        thread.join(1)
        assert thread.is_alive() and not answer             # it waits for this edit
        db.commit()
    thread.join(10)
    assert answer == [422]
    with Session(engine) as db:
        assert db.get(models.Goal, 1).status == enums.GoalStatus.PROPOSED
