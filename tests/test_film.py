"""A film made outside the worker reports its progress into one task; it never closes, reviews or revives one."""
import itertools
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import audit, desk, enums, film, main, models, task_closing, worker

T0 = datetime.now(timezone.utc) - timedelta(hours=40)
TOKENS = {"ADMIN": "a" * 40, "DESK": "d" * 40, "YOUTUBE": "y" * 40}
S = enums.TaskStatus


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(models.BusinessUnit(key="youtube", name="YT", status=enums.BusinessUnitStatus.ACTIVE,
                                        priority=enums.Priority.P0))
        session.commit()
        yield session


def _say(db, minute, stage, state, detail="", name="pn9"):
    return film.report(db, film=name, title="The PN-9 That Sailed to Hawaii", stage=stage, state=state, detail=detail,
                       at=T0 + timedelta(minutes=minute))


def _task(db):
    return db.scalars(select(models.Task)).one()


def _runs(db):
    return list(db.scalars(select(models.AgentRun).order_by(models.AgentRun.id)))


def test_a_whole_film_is_one_open_task_and_one_run(db):
    assert _say(db, 0, "narration", "started")["notice"] == "started"
    assert _say(db, 1, "narration", "waiting", "183/393")["notice"] is None
    assert "183/393" in _runs(db)[0].supervisor_notes
    _say(db, 2, "drawing", "error", "ciz.sh 1")
    _say(db, 3, "drawing", "started", "attempt 2")
    assert _task(db).status == S.IN_PROGRESS and _runs(db)[0].status == enums.AgentRunStatus.STARTED
    assert _say(db, 4, "film", "ready")["notice"] == "ready"
    task, (run,) = _task(db), _runs(db)
    # Finished is not approved: it still has to be watched and published, and only the founder closes it.
    assert task.status == S.IN_PROGRESS and run.status == enums.AgentRunStatus.SUCCEEDED and run.ended_at
    assert desk._context_view(task) == {"film_state": "ready"}
    assert task_closing.check(db, task) == task_closing.Check()
    assert _say(db, 5, "film", "ready")["ignored"] is None and len(_runs(db)) == 1


def test_a_stop_blocks_the_task_and_a_later_report_resumes_it(db):
    _say(db, 0, "drawing", "started")
    assert _say(db, 1, "drawing", "stopped", "three attempts")["notice"] == "stopped"
    task = _task(db)
    assert task.status == S.BLOCKED and "three attempts" in task.error and _runs(db)[0].error
    _say(db, 2, "drawing", "started")
    assert (task.status, task.error) == (S.IN_PROGRESS, None)
    assert [r.status.value for r in _runs(db)] == ["FAILED", "STARTED"]
    audited = db.scalars(select(models.AuditLog.action).where(models.AuditLog.task_id == task.id)).all()
    assert audited == ["task.create", "task.film-report", "task.film-report"]


def test_a_task_somebody_else_moved_stays_where_they_put_it(db):
    _say(db, 0, "drawing", "started")
    task = _task(db)
    for status in (S.BLOCKED, S.REVIEW):
        task.status = status
        db.commit()
        _say(db, 1 + len(status.value), "drawing", "finished")
        _say(db, 20 + len(status.value), "edit", "stopped")
        assert task.status == status
        db.execute(models.AgentRun.__table__.update().values(status=enums.AgentRunStatus.STARTED))
        db.commit()


def _person_sets(db, status):
    """What POST /tasks/{key}/status does: its READY guard, the status and an audit row, also when the status was the same."""
    task = _task(db)
    if status == S.READY:
        assert worker.ready_refusal(db, task) is None
    before, task.status = audit.snapshot(task), status
    audit.record(db, actor="founder:someone", action="task.status", entity_type="task", entity_key=task.key,
                 before=before, after=audit.snapshot(task), task_id=task.id)
    db.commit()


@pytest.mark.parametrize("person_first", [True, False])
def test_a_block_somebody_else_imposed_outlives_our_own_stop(db, person_first):
    # Break caught: a failed last run alone made the next report lift any block, also a person's.
    _say(db, 0, "drawing", "started")
    steps = [lambda: _person_sets(db, S.BLOCKED), lambda: _say(db, 1, "drawing", "stopped", "three attempts")]
    for step in steps if person_first else reversed(steps):
        step()
    _say(db, 2, "drawing", "started")
    _say(db, 3, "drawing", "finished")
    assert _task(db).status == S.BLOCKED
    _person_sets(db, S.IN_PROGRESS)       # the person gives it back; our next stop is ours again
    _say(db, 4, "edit", "stopped")
    assert _task(db).status == S.BLOCKED
    _say(db, 5, "edit", "started")
    assert _task(db).status == S.IN_PROGRESS


def test_a_stopped_film_marked_ready_goes_on_and_can_be_accepted(db):
    # Break caught: it stayed READY to the end, and the Desk offers to accept a film only while it is IN_PROGRESS.
    _say(db, 0, "drawing", "started")
    _say(db, 1, "drawing", "stopped")
    _person_sets(db, S.READY)
    _say(db, 2, "drawing", "stopped", "again")
    assert _task(db).status == S.BLOCKED
    _say(db, 3, "drawing", "started")           # our own stop again
    assert _task(db).status == S.IN_PROGRESS
    _say(db, 4, "film", "ready")
    assert (_task(db).status, _task(db).context["film_state"]) == (S.IN_PROGRESS, "ready")


def test_a_held_film_is_given_back_only_once_its_run_has_ended(db):
    _say(db, 0, "drawing", "started")
    _person_sets(db, S.BLOCKED)
    assert "still open" in worker.ready_refusal(db, _task(db))      # as the documentation says
    _say(db, 1, "drawing", "stopped")
    _person_sets(db, S.READY)
    _say(db, 2, "drawing", "started")
    assert _task(db).status == S.IN_PROGRESS
    last = db.scalars(select(models.AuditLog).order_by(models.AuditLog.id.desc())).first()
    assert (last.action, last.before["status"], last.after["status"]) == (film.REPORTED, "READY", "IN_PROGRESS")


@pytest.mark.parametrize("end, status", [("ready", S.IN_PROGRESS), ("stopped", S.BLOCKED)])
def test_the_end_counts_when_two_lines_carry_the_same_time(db, end, status):
    # Break caught: "finished" of another stage, sent after it with the same millisecond, took the end back for good.
    _say(db, 0, "edit", "started")
    _say(db, 1, "film", end)
    assert _say(db, 1, "edit", "finished")["ignored"] == "stale"
    assert (_task(db).status, _task(db).context["film_state"]) == (status, end) and len(_runs(db)) == 1


@pytest.mark.parametrize("states", sorted(set(itertools.permutations(["started", "finished", "ready", "stopped", "stopped"], 3))))
def test_reports_of_one_moment_end_the_same_in_every_order(db, states):
    # Break caught: of "ready" and "stopped" with the same millisecond the first one stood, so a stopped film could be accepted.
    _say(db, 0, "edit", "started")
    for i, state in enumerate(states):
        _say(db, 1, f"stage{i}", state)
    task, run = _task(db), _runs(db)[-1]
    end = next((e for e in ("stopped", "ready") if e in states), None)
    assert task.status == (S.BLOCKED if end == "stopped" else S.IN_PROGRESS)
    assert task.context["film_state"] == (end or states[-1])
    assert run.status == {"stopped": enums.AgentRunStatus.FAILED, "ready": enums.AgentRunStatus.SUCCEEDED,
                          None: enums.AgentRunStatus.STARTED}[end]
    # Nothing of that moment changes it any more, and the next report goes on.
    if end:
        assert all(_say(db, 1, f"stage{i}", s)["ignored"] for i, s in enumerate(states))
    assert _say(db, 2, "film", "ready")["ignored"] is None
    assert (_task(db).status, _task(db).context["film_state"]) == (S.IN_PROGRESS, "ready")


def test_the_shown_error_is_the_newest_stop_and_goes_with_it(db):
    _say(db, 0, "drawing", "stopped", "first")
    _say(db, 1, "drawing", "stopped", "second")
    assert "second" in _task(db).error
    _person_sets(db, S.IN_PROGRESS)
    _say(db, 2, "film", "ready")
    assert _task(db).error is None


def test_a_name_that_looks_like_a_key_and_an_impossible_time_are_refused(db):
    key = "sk-ant-api03-" + "ab1" * 20
    for bad in ({"film": key}, {"stage": key}, {"at": datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5)))}):
        with pytest.raises(film.BadReport):
            film.report(db, **{"film": "x", "stage": "edit", "state": "started", "at": T0, **bad})
    assert db.scalar(select(func.count()).select_from(models.Task)) == 0


@pytest.mark.parametrize("status", [S.IN_PROGRESS, S.READY, S.REVIEW, S.BLOCKED])
def test_a_film_that_is_not_ready_is_closed_only_by_naming_that(db, status):
    # Break caught: the founder read "ready", then the stop arrived, and the prepared acceptance still closed the film.
    _say(db, 0, "film", "ready")
    _person_sets(db, status)
    read = task_closing.check(db, _task(db))
    assert read == task_closing.Check() and task_closing.refusal(read, [], "watched") is None
    for minute, state, said in ((1, "stopped", "stopped, and the film is not ready"), (2, "finished", "is not finished")):
        _say(db, minute, "edit", state)
        found = task_closing.check(db, _task(db))
        assert found.hold is None and any(said in c for c in found.confirm)
        assert task_closing.refusal(found, [], "watched") and task_closing.refusal(found, found.confirm, " ")
        assert task_closing.refusal(found, found.confirm, "given up") is None


@pytest.mark.parametrize("state, kinds", [("ready", ["RESULTS"]), ("finished", ["OTHER"]), ("stopped", ["OTHER"])])
def test_needs_you_asks_to_accept_only_a_film_that_is_ready(db, state, kinds):
    # Break caught: a stopped film in REVIEW was listed as a finished task that waits for its acceptance.
    _say(db, 0, "film", "ready")
    _person_sets(db, S.REVIEW)
    _say(db, 1, "film", state)
    listed = desk.needs_you([], [], [_task(db)], {}, None, False)
    assert [n["kind"] for n in listed if n["affected"] == _task(db).key] == kinds


def test_a_finished_film_stays_on_hold_until_the_person_lifts_it(db):
    _say(db, 0, "drawing", "started")
    _person_sets(db, S.BLOCKED)
    _say(db, 1, "film", "ready")
    assert _task(db).status == S.BLOCKED      # the Desk offers to accept it only after "Mark READY" (close-task.test.ts)
    _person_sets(db, S.READY)
    assert _say(db, 1, "film", "ready")["ignored"] == "duplicate"
    assert (_task(db).status, _task(db).context["film_state"]) == (S.READY, "ready")


def test_an_ignored_report_changes_nothing_at_all(db):
    _say(db, 5, "drawing", "stopped")
    _person_sets(db, S.READY)
    rows = lambda: [db.scalar(select(func.count()).select_from(m)) for m in (models.AuditLog, models.Event, models.AgentRun)]  # noqa: E731
    before = rows()
    for minute, state in ((4, "started"), (5, "stopped")):
        assert _say(db, minute, "drawing", state)["ignored"] in ("stale", "duplicate")
    assert _task(db).status == S.READY and rows() == before


def test_a_film_whose_first_report_is_a_stop_can_resume(db):
    _say(db, 0, "narration", "stopped")
    assert _task(db).status == S.BLOCKED
    assert db.scalars(select(models.Event.event_type).order_by(models.Event.id)).all() == ["TASK_STARTED", "TASK_BLOCKED"]
    _say(db, 1, "narration", "started")
    assert _task(db).status == S.IN_PROGRESS


def test_a_report_and_its_notice_are_saved_together_or_not_at_all(db, monkeypatch):
    # Break caught: the report was committed first, so a repeat was a duplicate and the lost notice never came back.
    _say(db, 0, "drawing", "started")
    real = models.Event
    monkeypatch.setattr(models, "Event", lambda **kw: (_ for _ in ()).throw(RuntimeError("no event")))
    with pytest.raises(RuntimeError):
        _say(db, 1, "drawing", "stopped")
    db.rollback()
    monkeypatch.setattr(models, "Event", real)
    assert _task(db).status == S.IN_PROGRESS
    assert _say(db, 1, "drawing", "stopped")["ignored"] is None
    assert _say(db, 1, "drawing", "stopped")["ignored"] == "duplicate"
    assert db.scalars(select(models.Event.event_type).order_by(models.Event.id)).all() == ["TASK_STARTED", "TASK_BLOCKED"]
    assert all(e.task_id == _task(db).id for e in db.scalars(select(models.Event)))


@pytest.mark.parametrize("status", film.CLOSED)
def test_a_closed_film_is_never_reopened_or_duplicated(db, status):
    _say(db, 0, "drawing", "started")
    _task(db).status = status
    db.commit()
    assert _say(db, 1, "drawing", "finished") == {"task": _task(db).key, "ignored": "closed"}
    assert _task(db).status == status and len(_runs(db)) == 1


def test_replayed_and_late_reports_change_nothing(db):
    _say(db, 5, "edit", "finished", "227 shots")
    assert _say(db, 5, "edit", "finished", "227 shots")["ignored"] == "duplicate"
    assert _say(db, 4, "edit", "stopped")["ignored"] == "stale"
    # Two lines of one journal can carry the same millisecond: both count, and neither counts twice.
    assert _say(db, 5, "film", "ready")["ignored"] is None
    assert _say(db, 5, "edit", "finished", "227 shots")["ignored"] == "duplicate"
    assert _task(db).status == S.IN_PROGRESS and _runs(db)[0].status == enums.AgentRunStatus.SUCCEEDED


def test_a_wrong_clock_is_refused_before_it_can_block_later_reports(db):
    for at in (datetime.now(timezone.utc) + timedelta(hours=1), datetime.now()):
        with pytest.raises(film.BadReport):
            film.report(db, film="pn9", stage="edit", state="started", at=at)
    assert db.scalar(select(func.count()).select_from(models.Task)) == 0


def test_a_film_that_draws_for_days_is_not_requeued_or_claimed(db):
    _say(db, 0, "drawing", "started")
    task = _task(db)
    db.execute(models.Task.__table__.update().values(updated_at=T0))
    db.commit()
    # Break caught: recover_stale would hand a film that is still drawing to the worker as READY.
    assert worker.recover_stale(db, {}) == []
    db.refresh(task)
    assert task.status == S.IN_PROGRESS and _runs(db)[0].status == enums.AgentRunStatus.STARTED
    assert task.assigned_agent_id is None and "autonomous" not in task.context


def test_a_credential_in_a_detail_is_not_stored(db):
    secret = "sk-ant-" + "x1" * 20
    _say(db, 0, "drawing", "stopped", f"failed with {secret}")
    kept = " ".join(str(v) for row in (_task(db), *_runs(db)) for v in vars(row).values())
    assert secret not in kept


@pytest.fixture
def client(monkeypatch, tmp_path):
    for name, value in TOKENS.items():
        monkeypatch.setenv(f"COMPANY_API_TOKEN_{name}", value)
    engine = create_engine(f"sqlite:///{tmp_path / 'film.db'}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)

    def override():
        with Session(engine) as session:
            yield session

    monkeypatch.setitem(main.app.dependency_overrides, main.get_db, override)
    client = TestClient(main.app, client=("203.0.113.7", 50000))
    client.engine = engine
    return client


def _post(client, token=None, **over):
    body = {"film": "pn9", "stage": "drawing", "state": "started", "at": T0.isoformat(), **over}
    # Escaped, as the relay's JSON.stringify sends half an emoji.
    return client.post("/webhooks/youtube-film", content=json.dumps(body),
                       headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})


@pytest.mark.parametrize("mode", ["log", "enforce"])
def test_only_the_youtube_token_reports_a_film(client, monkeypatch, mode):
    monkeypatch.setenv("API_AUTH_MODE", mode)
    assert _post(client).status_code == 401
    assert _post(client, TOKENS["DESK"]).status_code == 403
    assert _post(client, TOKENS["YOUTUBE"]).json() == {"task": "TASK-0001", "status": "IN_PROGRESS", "ignored": None}


def test_the_route_refuses_what_it_does_not_know_and_reports_only_what_matters(client, monkeypatch):
    monkeypatch.setenv("API_AUTH_MODE", "enforce")
    token = TOKENS["YOUTUBE"]
    for bad in ({"state": "DONE"}, {"film": "../x"}, {"stage": "a b"}, {"at": "2026-12-28T00:00:00"}, {"at": "2999-01-01T00:00:00Z"}):
        assert _post(client, token, **bad).status_code == 422, bad
    for minute, state in enumerate(["started", "finished", "waiting", "error", "stopped", "started", "ready"]):
        assert _post(client, token, state=state, at=(T0 + timedelta(minutes=minute)).isoformat()).status_code == 200
    with Session(client.engine) as db:
        assert db.scalars(select(models.Event.event_type).order_by(models.Event.id)).all() == [
            "TASK_STARTED", "TASK_BLOCKED", "TASK_COMPLETED"]
        assert db.scalar(select(func.count()).select_from(models.Incident)) == 0


def test_half_an_emoji_or_a_nul_in_a_text_is_replaced_and_the_report_counts(client, monkeypatch):
    # Break caught: the 422 quoted the text, could not be encoded and became a 500, which a relay repeats for ever.
    monkeypatch.setenv("API_AUTH_MODE", "enforce")
    answer = _post(client, TOKENS["YOUTUBE"], state="stopped", detail="a\x00b\ud83cc", title="T\ud83c")
    assert answer.status_code == 200, answer.text
    with Session(client.engine) as db:
        assert _task(db).title == "YouTube film: T?" and "ab?c" in _task(db).error
    assert _post(client, TOKENS["YOUTUBE"], detail=5).status_code == 422


def test_concurrent_first_reports_open_one_task():
    url = os.environ.get("EXTERNAL_RELEASE_TEST_DATABASE_URL")
    if not url:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI requires the disposable PostgreSQL URL; skipping is forbidden")
        pytest.skip("disposable PostgreSQL URL not supplied")
    if make_url(url).database != "company_external_release_test":
        pytest.fail("Only the disposable external-release test database is allowed")
    engine = create_engine(url)
    models.Base.metadata.create_all(engine)
    name, gate = f"race-{datetime.now().timestamp():.0f}", Barrier(4)

    def one(n):
        with Session(engine) as db:
            gate.wait()
            return film.report(db, film=name, stage="drawing", state="started", detail=str(n), at=T0)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(one, range(4)))
    with Session(engine) as db:
        tasks = db.scalars(select(models.Task).where(models.Task.dedupe_key == f"film:{name}")).all()
        runs = db.scalars(select(models.AgentRun).where(models.AgentRun.task_id == tasks[0].id)).all()
    engine.dispose()
    assert len(tasks) == 1 and len(runs) == 1 and {r["task"] for r in results} == {tasks[0].key}
    assert sum(r["notice"] == "started" for r in results) == 1
