"""A review whose answer was lost may have been a rejection: only the founder lets the same change be asked about again.
The first tests go through the real worker.run_once; every test fails without the rule it names."""
from datetime import timedelta
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import enums, main, models, providers, stage_c, stage_c_runner, stage_c_worker, worker
from tests.test_stage_c_hardening import _codex, _final_event
from tests.test_stage_c_worker import (  # noqa: F401 (the autouse fixture)
    Reviewer, _same_repository_publishing, pipeline, write_task)
from tests.test_task_ready_guard import _ready, _stage_c_ready, _state, _task, engine  # noqa: F401 (fixture)
from tests.test_worker import SPECS, _db, _task as _other_task

T = enums.TaskStatus


class Loses(Reviewer):
    """The first review answers with `first(packet)`; every later one approves."""
    def __init__(self, first):
        super().__init__("codex")
        self.first = first

    def _run(self, prompt, schema, **kw):
        if schema == providers.PROBE_SCHEMA:
            return super()._run(prompt, schema, **kw)
        approved = super()._run(prompt, schema, **kw)
        return self.first(self.packets[-1]) if len(self.packets) == 1 else approved


def _result(health, error, **kw):
    return lambda packet: providers.ProviderResult("codex", health, error=error, **kw)


def _wrong_fingerprint(packet):
    return providers.ProviderResult("codex", providers.Health.AVAILABLE, output={
        "verdict": "REJECT", "fingerprint": "0" * 64, "findings": ["wrong"]})


def _beside_a_quota_error(packet):
    return providers.ProviderResult("codex", providers.Health.QUOTA_EXHAUSTED, error="usage limit reached", output={
        "verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": ["wrong"]})


def _findings_not_a_list(packet):
    return providers.ProviderResult("codex", providers.Health.AVAILABLE, output={
        "verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": 7})


def _branches(remote):
    return subprocess.run(["git", "-C", str(remote), "branch", "--list"], check=True, capture_output=True, text=True).stdout


def _clear_cooldowns(db):
    row = db.get(models.ControlState, "worker")
    row.value = {**row.value, "cooldown": {}}
    db.commit()


def _nothing_happens_until_the_founder_acts(db, task, ps, remote):
    for _ in range(2):
        _clear_cooldowns(db)
        assert worker.run_once(db, ps, SPECS)["model_calls"] == 0
    db.refresh(task)
    assert task.status == T.BLOCKED and task.retry_count == 0 and "approval" not in task.context["improvement"]
    assert task.error == stage_c_worker.REVIEW_ANSWER_LOST_TEXT and stage_c_worker.review_answer_lost(db, task)
    assert [len(p.packets) for p in ps.values()] == [0, 1]                # asked once, and no second reviewer
    assert _branches(remote) == "" and not (task.artifacts or {}).get("pr")


@pytest.mark.parametrize("first", [
    _result(providers.Health.QUOTA_EXHAUSTED, "usage limit reached", answer_lost=True),
    _result(providers.Health.AVAILABLE, "timeout after 300s", answer_lost=True),
    _wrong_fingerprint, _beside_a_quota_error, _findings_not_a_list],
    ids=["quota", "ordinary", "wrong-fingerprint", "verdict-beside-an-error", "findings-not-a-list"])
def test_a_lost_review_answer_stops_the_task_until_the_founder_continues(monkeypatch, tmp_path, first):
    remote = pipeline(monkeypatch, tmp_path)
    db = _db()
    task = write_task(db)
    ps = {"claude": Reviewer("claude"), "codex": Loses(first)}
    out = worker.run_once(db, ps, SPECS)
    assert out["verdict"] == "REVIEW_ANSWER_LOST" and out["task_status"] == "BLOCKED"
    run = db.query(models.AgentRun).one()
    assert run.status == enums.AgentRunStatus.FAILED and not run.tool_calls.get("capacity_failure")
    _nothing_happens_until_the_founder_acts(db, task, ps, remote)

    task.status = T.READY                                                 # what the founder's Mark READY writes
    db.commit()
    monkeypatch.setattr(stage_c_runner, "launcher_coder", lambda **kw: pytest.fail("the tested change is not coded again"))
    assert worker.run_once(db, ps, SPECS)["verdict"] == "PR_OPEN"
    assert len(ps["codex"].packets) == 2 and ps["codex"].packets[0] == ps["codex"].packets[1]


@pytest.mark.parametrize("ran, second", [("You've hit your usage limit. Try again later.", True), ("Rate limit reached; add a payment method", False)])
def test_a_refused_short_question_is_no_lost_answer(monkeypatch, tmp_path, ran, second):
    """The CLI's own refusal, through the real provider: the change was shown to nobody, so the second run may review it, and a refusal
    that does not name the usage limit only waits."""
    pipeline(monkeypatch, tmp_path)
    db = _db()
    task = write_task(db)
    codex = _codex(tmp_path, lambda *a: _codex_error(ran))[0]
    monkeypatch.setattr(codex, "health_check", lambda: (providers.Health.AVAILABLE, None))
    asked = codex._run(providers.PROBE, providers.PROBE_SCHEMA, cwd="/", timeout_s=5, max_turns=1)
    assert asked.output is None and not asked.answer_lost
    ps = {"claude": Reviewer("claude"), "codex": codex}
    worker.run_once(db, ps, SPECS)
    db.refresh(task)
    assert not stage_c_worker.review_answer_lost(db, task) and not stage_c_worker.shown_to_codex(db, task)
    assert len(ps["claude"].packets) == int(second) and ("approval" in task.context["improvement"]) is second


def test_a_lost_answer_of_the_second_run_stops_the_task_too(monkeypatch, tmp_path):
    remote = pipeline(monkeypatch, tmp_path)
    db = _db()
    task = write_task(db)

    class Second(Reviewer):
        def _run(self, prompt, schema, **kw):
            out = super()._run(prompt, schema, **kw)
            return out if schema != stage_c_runner.REVIEW_SCHEMA else providers.ProviderResult(
                "claude", providers.Health.AVAILABLE, error="timeout after 300s", answer_lost=True)

    class UsedUp(Reviewer):
        def _run(self, prompt, schema, **kw):
            return providers.ProviderResult("codex", providers.Health.QUOTA_EXHAUSTED, error="usage limit reached")
    ps = {"claude": Second("claude"), "codex": UsedUp("codex")}
    assert worker.run_once(db, ps, SPECS)["verdict"] == "REVIEW_ANSWER_LOST"
    _clear_cooldowns(db)
    assert worker.run_once(db, ps, SPECS)["model_calls"] == 0
    db.refresh(task)
    assert task.status == T.BLOCKED and stage_c_worker.review_answer_lost(db, task)
    assert len(ps["claude"].packets) == 1 and _branches(remote) == ""


def test_a_worker_that_dies_while_the_reviewer_answers_does_not_ask_again(monkeypatch, tmp_path):
    remote = pipeline(monkeypatch, tmp_path)
    db = _db()
    task = write_task(db)

    def die(packet):
        raise SystemExit("worker stopped")
    ps = {"claude": Reviewer("claude"), "codex": Loses(die)}
    with pytest.raises(SystemExit):
        worker.run_once(db, ps, SPECS)
    db.rollback()                                                         # what was not committed is gone
    run = db.query(models.AgentRun).one()
    assert run.status == enums.AgentRunStatus.STARTED
    run.started_at = worker._now() - timedelta(hours=2)
    db.commit()
    assert worker.run_once(db, ps, SPECS)["recovered"] == [task.key]
    _nothing_happens_until_the_founder_acts(db, task, ps, remote)


class Cli(Reviewer):
    """The real provider with the output of its CLI given: `first`, then an approval of the change."""
    def __init__(self, name, tmp_path, first):
        super().__init__(name)
        self.first, self.tmp_path = first, tmp_path

    def _run(self, prompt, schema, **kw):
        if schema == providers.PROBE_SCHEMA:
            return super()._run(prompt, schema, **kw)
        approved = super()._run(prompt, schema, **kw).output
        ran = self.first if len(self.packets) == 1 else (0, _said(self.name, approved), "")
        if self.name == "codex":
            return _codex(self.tmp_path, lambda *a: ran)[0]._run(prompt, schema, **kw)
        return providers.ClaudeCodeProvider(environ={"PATH": "/bin"}, runner=lambda *a: ran)._run(prompt, schema, **kw)


def _said(name, answer):
    """A finished run whose final message is `answer`, as the CLI prints it."""
    text = answer if isinstance(answer, str) else json.dumps(answer)
    if name == "codex":
        return _final_event(text) + "\n" + json.dumps({"type": "turn.completed"})
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text,
                       "structured_output": None if isinstance(answer, str) else answer})


def _cli_pipeline(monkeypatch, tmp_path, reviewer, first):
    remote = pipeline(monkeypatch, tmp_path)
    coder = "claude" if reviewer == "codex" else "codex"
    monkeypatch.setattr(stage_c_worker, "CAN_CODE", (coder,))
    monkeypatch.setattr(stage_c_worker, "CAN_REVIEW", (reviewer,))
    db = _db()
    return remote, db, write_task(db), {coder: Reviewer(coder), reviewer: Cli(reviewer, tmp_path, first)}


@pytest.mark.parametrize("reviewer", ["codex", "claude"])
@pytest.mark.parametrize("answer", ["REJECT. The change is wrong.", ["REJECT", "bad"], "{'verdict': 'REJECT'}"],
                         ids=["prose", "list", "python"])
def test_an_answer_in_any_shape_is_not_asked_for_again(monkeypatch, tmp_path, reviewer, answer):
    remote, db, task, ps = _cli_pipeline(monkeypatch, tmp_path, reviewer, (0, _said(reviewer, answer), ""))
    assert worker.run_once(db, ps, SPECS)["verdict"] == "REVIEW_ANSWER_LOST"
    _nothing_happens_until_the_founder_acts(db, task, ps, remote)


def _claude_error(text, **kw):
    return (1, json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": text, **kw}), "")


def _codex_error(text):
    events = [{"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"}, {"type": "error", "message": text},
              {"type": "turn.failed", "error": {"message": text}}]
    return (1, "\n".join(map(json.dumps, events)), "")


@pytest.mark.parametrize("reviewer,first", [
    ("claude", _claude_error("Claude AI usage limit reached|1798200000")),
    ("claude", _claude_error("A new wording for a day without quota", usage={"output_tokens": 0})),
    ("claude", (1, "Invalid API key · Please run /login", "")), ("claude", (None, "", "")),
    ("codex", _codex_error("You've hit your usage limit")), ("codex", _codex_error("A new wording for a day without quota")),
    ("codex", (0, _codex_error("You've hit your usage limit")[1] + '\n{"type": "turn.completed"}', "")),
    ("codex", (None, json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "Hm"}}), "")),
    ("codex", (None, "", "")), ("codex", (1, "", "stream error"))],
    ids=["claude-quota", "claude-new-wording", "claude-login", "claude-silent", "codex-quota", "codex-new-wording", "codex-turn-ended", "codex-reasoning", "codex-silent",
         "codex-stderr"])
def test_a_reviewer_that_only_refused_is_asked_again_without_the_founder(monkeypatch, tmp_path, reviewer, first):
    """A day without quota must not block every task."""
    _, db, task, ps = _cli_pipeline(monkeypatch, tmp_path, reviewer, first)
    assert worker.run_once(db, ps, SPECS)["verdict"] == "REVIEW_FAILED"
    db.refresh(task)
    assert not stage_c_worker.review_answer_lost(db, task) and task.status != T.BLOCKED
    _clear_cooldowns(db)
    monkeypatch.setattr(worker, "BACKOFF", (timedelta(0),))
    assert worker.run_once(db, ps, SPECS)["verdict"] == "PR_OPEN"


@pytest.mark.parametrize("ran", [
    _claude_error("Claude AI usage limit reached", usage={"output_tokens": 40}),
    _claude_error("Claude AI usage limit reached; REJECT"), _claude_error("The change is wrong"),
    (1, json.dumps({"is_error": True, "subtype": "error_max_turns"}), ""),
    (1, json.dumps({"is_error": True, "result": "usage limit reached", "structured_output": ["no"]}), ""),
    (None, "It is wrong", ""), (0, "It is wrong", ""), (1, '{"is_error": tr', ""), (1, "REJECT", "")],
    ids=["tokens", "names-a-verdict", "unknown-text", "turns", "structured", "killed", "text", "cut-off", "plain-verdict"])
def test_claude_text_beside_an_error_may_be_an_answer(ran):
    claude = providers.ClaudeCodeProvider(environ={"PATH": "/bin"}, runner=lambda *a: ran)
    asked = claude._run("p", stage_c_runner.REVIEW_SCHEMA, cwd="/", timeout_s=5, max_turns=1)
    assert asked.output is None and asked.answer_lost
    assert not claude._run("p", {"type": "object"}, cwd="/", timeout_s=5, max_turns=1).answer_lost   # no review, no verdict


@pytest.mark.parametrize("ran", [
    (0, json.dumps({"type": "turn.completed"}), ""), (1, json.dumps({"type": "item.completed", "item": {"type": "new"}}), ""),
    (1, json.dumps({"type": "item.updated", "item": {"type": "agent_message", "text": "It is"}}), ""), (1, "REJECT", ""),
    (1, '{"type": "item.compl', ""), (None, "It is wrong", "")],
    ids=["finished", "unknown-event", "partial", "plain-verdict", "cut-off", "killed"])
def test_codex_output_that_is_no_refusal_may_be_an_answer(tmp_path, ran):
    r = _codex(tmp_path, lambda *a: ran)[0]._run("p", stage_c_runner.REVIEW_SCHEMA, cwd="/", timeout_s=5, max_turns=1)
    assert r.output is None and r.answer_lost


def test_a_claude_that_did_not_start_gave_no_answer():
    def run(*a):
        raise FileNotFoundError("claude")
    r = providers.ClaudeCodeProvider(environ={"PATH": "/bin"}, runner=run)._run(
        "p", stage_c_runner.REVIEW_SCHEMA, cwd="/", timeout_s=5, max_turns=1)
    assert r.output is None and r.health == providers.Health.BROKEN and not r.answer_lost


def test_an_answer_survives_a_scratch_directory_that_cannot_be_removed(monkeypatch, tmp_path):
    refused = []

    def refuse(path, *a, **kw):
        refused.append(path)
        raise PermissionError("busy")
    call = stage_c_runner.provider_reviewer(Reviewer("codex"))
    monkeypatch.setattr(stage_c_runner.tempfile, "tempdir", str(tmp_path))
    with monkeypatch.context() as m:
        m.setattr(stage_c_runner.os, "rmdir", refuse)
        assert call({"fingerprint": "f"})["verdict"] == "APPROVE" and refused
    assert len(list(tmp_path.iterdir())) == 1
    call({"fingerprint": "f"})
    assert len(list(tmp_path.iterdir())) == 1          # the ordinary case leaves nothing behind


@pytest.mark.parametrize("dies", [False, True], ids=["rejected", "worker-dies"])
def test_a_task_changed_during_the_review_still_needs_the_founder(monkeypatch, tmp_path, dies):
    """The worker leaves a task that someone changed as it is, so only its run says that the reviewer was asked."""
    pipeline(monkeypatch, tmp_path)
    db = _db()
    task = write_task(db)

    def changed(packet):
        task.status, task.error = T.BLOCKED, "stopped by an operator"
        db.commit()
        if dies:
            raise SystemExit("worker stopped")
        return providers.ProviderResult("codex", providers.Health.AVAILABLE, output={
            "verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": ["wrong"]})
    ps = {"claude": Reviewer("claude"), "codex": Loses(changed)}
    if dies:
        with pytest.raises(SystemExit):
            worker.run_once(db, ps, SPECS)
        db.rollback()
        db.query(models.AgentRun).one().started_at = worker._now() - timedelta(hours=2)
        db.commit()
        worker.recover_stale(db)
    else:
        worker.run_once(db, ps, SPECS)
    db.refresh(task)
    run = db.query(models.AgentRun).one()
    assert run.status == enums.AgentRunStatus.FAILED and run.tool_calls["reviewer_asked"] is True
    assert (task.status, task.error) == (T.BLOCKED, "stopped by an operator")
    assert stage_c_worker.review_answer_lost(db, task)


def _asked(engine, runs):  # noqa: F811
    """A task that an operator stopped, without the marker: its runs say what happened."""
    client = _lost(engine)
    with Session(engine) as db:
        t = db.scalar(select(models.Task).where(models.Task.key == "TASK-0010"))
        t.error = "stopped by an operator"
        for calls in runs:
            db.add(models.AgentRun(task_id=t.id, provider="claude", status=enums.AgentRunStatus.FAILED, tool_calls=calls))
            db.flush()
        db.commit()
    return client


ASKED = {"stage_c": True, "reviewer_asked": True, "outcome": "PUBLISHED_PR_REFUSED"}


@pytest.mark.parametrize("runs", [[ASKED], [ASKED, {"herdr_state": "cancelled"}, None],
                                  [{"stage_c": True, "reviewer_asked": True, "interrupted": True}]],
                         ids=["asked", "other-runs-after-it", "worker-died"])
def test_only_the_founder_continues_when_only_the_run_says_it(engine, runs):  # noqa: F811
    op = _asked(engine, runs)
    r = op.post("/tasks/TASK-0010/status", json={"status": "READY", "actor": "founder", "reason": "x"})
    assert r.status_code in (401, 403), r.text
    r = op.post("/tasks/TASK-0010/run-report", json={
        "herdr_state": {"state": "cancelled", "workflow": {"name": "w"}, "created_at": "2026-10-20T10:00:00Z"},
        "reported_by": "herdr", "changed_files": []})
    assert r.status_code == 201, r.text
    assert _state(engine, "TASK-0010")[0] == T.BLOCKED
    assert _ready("TASK-0010").status_code == 200


@pytest.mark.parametrize("runs", [[{**ASKED, "outcome": "REVIEW_FAILED"}], [ASKED, {"stage_c": True, "outcome": "LEASE_BUSY"}], []],
                         ids=["no-answer-given", "a-later-run-did-not-ask", "no-run"])
def test_an_operator_continues_when_no_answer_was_lost(engine, runs):  # noqa: F811
    r = _asked(engine, runs).post("/tasks/TASK-0010/status", json={"status": "READY", "actor": "x", "reason": "x"})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("asked", [True, False])
@pytest.mark.parametrize("wait", ["dependency", "external"])
def test_the_worker_releases_no_wait_after_a_lost_answer(monkeypatch, wait, asked):
    """An operator may park such a task; what it waits for must not make it READY."""
    monkeypatch.setattr(worker, "ENABLE_AUTOMATIC_EXTERNAL_RELEASE", True)
    monkeypatch.setattr(worker, "_admission_gate", lambda *a, **k: (None, None))
    db = _db()
    task = write_task(db)
    task.status = T.WAITING_EXTERNAL
    task.context = {**task.context, "improvement": {"stage": "INDEPENDENT_REVIEW", "history": []}, **(
        {"release_on_dependencies": True} if wait == "dependency" else {"external_wait": {
            "source": "s", "event_type": "E", "match": {"k": "v"}, "after_event_id": 0,
            "since": (worker._now() - timedelta(minutes=1)).isoformat()}})}
    db.add(models.Event(source="s", event_type="E", severity=enums.Severity.LOW, occurred_at=worker._now(), project_id=task.project_id,
                        payload={"k": "v", "evidence": ["seen"]}))
    db.add(models.TaskDependency(task_id=task.id, depends_on_id=_other_task(db, key="TASK-0200", status=T.DONE).id))
    db.add(models.AgentRun(task_id=task.id, provider="claude", status=enums.AgentRunStatus.FAILED,
                           tool_calls={**ASKED, "reviewer_asked": asked}))
    db.commit()
    released = worker.release_dependency_waits(db) if wait == "dependency" else worker.release_external_waits(db, SPECS)
    assert released == ([] if asked else [task.key])


def test_an_operator_continues_when_the_approval_is_recorded(engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(stage_c_runner, "approved_review", lambda db, task: True)
    r = _asked(engine, [ASKED]).post("/tasks/TASK-0010/status", json={"status": "READY", "actor": "x", "reason": "x"})
    assert r.status_code == 200, r.text


def test_an_operator_may_stop_a_task_while_it_is_reviewed(engine):  # noqa: F811
    r = _asked(engine, [ASKED]).post("/tasks/TASK-0010/status", json={"status": "BLOCKED", "actor": "x", "reason": "x"})
    assert r.status_code == 200, r.text


def _lost(engine):  # noqa: F811
    _task(engine, "TASK-0010", T.BLOCKED, write=True)
    with Session(engine) as db:
        t = db.scalar(select(models.Task).where(models.Task.key == "TASK-0010"))
        t.context = {**t.context, "improvement": {"stage": "INDEPENDENT_REVIEW", "history": [{"stage": "INDEPENDENT_REVIEW"}]}}
        t.error = stage_c_worker.REVIEW_ANSWER_LOST_TEXT
        db.commit()
    _stage_c_ready(engine)
    return TestClient(main.app, base_url="http://testserver", client=("127.0.0.1", 50000))   # loopback = operator:local


def test_only_the_founder_continues_after_a_lost_answer(engine):  # noqa: F811
    op = _lost(engine)
    for status in ("READY", "BACKLOG"):                                   # BACKLOG would be a detour to READY
        r = op.post("/tasks/TASK-0010/status", json={"status": status, "actor": "founder", "reason": "x"})
        assert r.status_code in (401, 403), r.text
    assert _state(engine, "TASK-0010") == (T.BLOCKED, 0)
    assert _ready("TASK-0010").status_code == 200
    assert _state(engine, "TASK-0010")[0] == T.READY


def test_an_operator_run_report_does_not_continue_after_a_lost_answer(engine):  # noqa: F811
    r = _lost(engine).post("/tasks/TASK-0010/run-report", json={
        "herdr_state": {"state": "cancelled", "workflow": {"name": "w"}, "created_at": "2026-10-20T10:00:00Z"},
        "reported_by": "herdr", "changed_files": []})
    assert r.status_code == 201, r.text
    assert _state(engine, "TASK-0010") == (T.BLOCKED, 0)


def test_the_marker_of_a_lost_answer_is_neither_written_nor_erased_by_a_status_caller(engine):  # noqa: F811
    _lost(engine)
    _task(engine, "TASK-0011", T.BLOCKED, write=True)
    c = TestClient(main.app, base_url="https://desk.example.invalid", client=("172.18.0.5", 50000))
    for key, error in (("TASK-0010", "anything"), ("TASK-0011", stage_c_worker.REVIEW_ANSWER_LOST_TEXT)):
        r = c.post(f"/tasks/{key}/status", headers={"Cf-Access-Jwt-Assertion": "founder"}, json={"status": "BLOCKED", "error": error})
        assert r.status_code == 422, r.text


def _serve(status):
    """A reasoner that reads the request and then answers `status`, or closes the connection (None)."""
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["content-length"]))
            if status is None:
                self.close_connection = True
                return
            self.send_response(status)
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


@pytest.mark.parametrize("status,lost", [(400, False), (404, False), (413, False), (None, True), (500, True), (502, True), (200, True)])
def test_only_a_reasoner_that_refused_the_request_was_never_asked(status, lost):
    """200 without a body: the run was made, its answer did not arrive."""
    srv, url = _serve(status)
    try:
        r = providers.RemoteProvider("codex", url, environ={})._run("p", stage_c_runner.REVIEW_SCHEMA, cwd="/", timeout_s=5, max_turns=1)
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.output is None and r.answer_lost is lost


def test_a_reasoner_that_cannot_be_reached_was_never_asked():
    r = providers.RemoteProvider("codex", "http://127.0.0.1:9", environ={})._run("p", stage_c_runner.REVIEW_SCHEMA, cwd="/", timeout_s=5,
                                                                              max_turns=1)
    assert r.output is None and r.answer_lost is False


def test_the_lease_of_an_attempt_lasts_as_long_as_the_attempt_can(monkeypatch, tmp_path):
    left, hooks = [], {}
    pipeline(monkeypatch, tmp_path, hooks)
    db = _db()
    write_task(db)

    def held():
        value = db.get(models.ControlState, stage_c.lease_key(stage_c_worker.REPOSITORY)).value
        left.append(worker.datetime.fromisoformat(value["expires_at"]) - worker._now())
    hooks["after_coder_start"] = held
    assert worker.run_once(db, {n: Reviewer(n) for n in ("claude", "codex")}, SPECS)["verdict"] == "PR_OPEN"
    assert timedelta(minutes=76) < left[0] <= timedelta(minutes=78)


@pytest.mark.parametrize("minutes,lost", [(73, False), (79, True)])
def test_a_stage_c_run_counts_as_lost_after_78_minutes(minutes, lost):
    db = _db()
    task = write_task(db)
    assert worker.claim(db, task)
    run = models.AgentRun(task_id=task.id, agent_id=task.assigned_agent_id, provider="claude", status=enums.AgentRunStatus.STARTED,
                          tool_calls={"stage_c": True}, started_at=worker._now() - timedelta(minutes=minutes))
    db.add(run)
    db.commit()
    assert worker.recover_stale(db) == ([task.key] if lost else [])
