"""The merge host's reading half: its GitHub reads, its reviews, its heartbeat, and the tokens it may leave behind."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app import enums, main_watch, merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as executor, stage_c_merge_reader as reader
from tests.test_c6_app import Fake, NOW, key_file  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import SHA, _ready, _same_repository_publishing  # noqa: F401 (autouse)

BOT = "acthelm-stagec-merge[bot]"
FUTURE = datetime.now(timezone.utc) + timedelta(minutes=50)


@pytest.fixture(autouse=True)
def _ledger(tmp_path, monkeypatch):
    (tmp_path / "authority/host").mkdir(mode=0o700, parents=True)
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "authority"))


@pytest.fixture
def ready(monkeypatch):
    """TASK-0070 waits for the host's review of its PR 7 at SHA; reviews are enabled."""
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(reader.FLAG, "true")
    db, task, facts = _ready()
    db.commit()
    monkeypatch.setattr(executor, "read_facts", lambda number, **kw: facts)       # GitHub shows the head's checks green
    return db, task


@pytest.fixture
def host(ready, monkeypatch):
    """The main loop with GitHub's App answers replaced."""
    monkeypatch.setattr(stage_c_merge_app, "installation_token", lambda **kw: ("ghs_read_only", FUTURE, BOT))
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", lambda token: None)
    return ready


def _shown(now=None):
    return [i for i in main_watch.attention(now) if i["kind"] == "merge_token"]


def test_reads_use_a_minted_read_token_only(monkeypatch):
    """The default read path: a READ-ONLY App token minted for this read, revoked after it; nothing of the process
    environment (an ambient GH_TOKEN, the database URL) reaches gh."""
    monkeypatch.setenv("GH_TOKEN", "ambient-token")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    seen, revoked = [], []
    def run(cmd, **kw):
        seen.append((cmd, kw["env"], kw.get("stdin")))
        raise RuntimeError("stop after the first call")          # the env is what is under test
    def mint():
        return "ghs_read_only", FUTURE, BOT
    with pytest.raises(RuntimeError):
        reader.read_diff(7, SHA, mint_fn=mint, revoke_fn=lambda t: revoked.append(t), run=run)
    cmd, env, stdin = seen[0]
    assert cmd[:2] == ["gh", "api"] and env["GH_TOKEN"] == "ghs_read_only" and stdin is not None
    assert "ambient-token" not in env.values() and not any("secret" in v for v in env.values())
    assert set(env) <= {"PATH", "HOME", "LANG", "GH_TOKEN", "GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "NO_COLOR"}
    assert revoked == ["ghs_read_only"]                          # revoked on the failure path too


def test_a_refused_token_request_is_an_unreadable_diff():
    def mint():
        raise stage_c_merge_app.AppAuthError("GitHub refused the App request (401/401)")
    with pytest.raises(RuntimeError, match="no GitHub read token"):
        reader.read_diff(7, SHA, mint_fn=mint, revoke_fn=lambda t: None, run=lambda *a, **k: None)


def test_read_tokens_are_requested_read_only(key_file):   # noqa: F811
    for perms in (stage_c_merge_app.READ_PERMISSIONS, stage_c_merge_app.DIFF_PERMISSIONS):
        fake = Fake(permissions={**perms, "metadata": "read"})
        stage_c_merge_app.installation_token(client=fake.client(), now=NOW, permissions=perms)
        body = next(json.loads(r.content) for r in fake.requests if r.method == "POST")
        assert body == {"repositories": ["Acthelm"], "permissions": perms} and set(perms.values()) == {"read"}
        with pytest.raises(stage_c_merge_app.AppAuthError, match="other permissions"):     # a broader answer is refused
            stage_c_merge_app.installation_token(client=Fake(permissions={**perms, "contents": "write"}).client(), now=NOW, permissions=perms)


def test_merge_service_has_no_github_token():
    services = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())["services"]
    host = services["company-stage-c-merge"]
    assert not [k for k in host["environment"] if "GH_" in k or "GITHUB" in k or "TELEGRAM" in k] and not host.get("env_file")


def test_diff_is_read_by_commit_and_the_token_revoked():
    cmds, revoked, shown = [], [], ["x", "y"]

    def run(cmd, **kw):
        cmds.append((cmd, kw["env"]["GH_TOKEN"]))
        body = "".join(f"diff --git a/{f} b/{f}\n" for f in shown) if "-H" in cmd else json.dumps(
            {"merge_base_commit": {"sha": "e" * 40}, "files": [{}, {}], "total_commits": 1, "commits": [{"parents": [{}]}]})
        return SimpleNamespace(returncode=0, stdout=body.encode())
    kw = dict(mint_fn=lambda: ("ghs_read", FUTURE, BOT), revoke_fn=lambda t: revoked.append(t), run=run)
    base, diff = reader.read_diff(7, SHA, **kw)
    assert base == "e" * 40 and diff.count("diff --git") == 2 and revoked == ["ghs_read"]
    assert cmds[0][0][-1].endswith(f"/compare/main...{SHA}") and cmds[0][1] == "ghs_read"      # never by PR number
    assert all(c[0][-1].endswith(f"/compare/{'e' * 40}...{SHA}") for c in cmds[1:])
    shown.pop()                                           # GitHub lists two files, the diff shows one
    with pytest.raises(RuntimeError, match="complete"):
        reader.read_diff(7, SHA, **kw)
    with pytest.raises(ValueError):
        reader.read_diff(7, "main", **kw)


def _diff(diff=b"diff --git a/x b/x\n+a\n", **span):
    body = {"merge_base_commit": {"sha": "e" * 40}, "files": [{}], "total_commits": 1, "commits": [{"parents": [{}]}], **span}
    return reader.read_diff(7, SHA, mint_fn=lambda: ("ghs_read", FUTURE, BOT), revoke_fn=lambda t: None, run=lambda cmd, **kw:
                        SimpleNamespace(returncode=0, stdout=diff if "-H" in cmd else json.dumps(body).encode()))[1]


def test_only_a_plain_line_of_commits_is_read():
    assert _diff()
    for span in ({"commits": [{"parents": [{}, {}]}]}, {"total_commits": 2}, {"commits": [], "total_commits": 0}):
        with pytest.raises(merge_review.Unreviewable):
            _diff(**span)


def test_the_diff_is_githubs_bytes():
    assert "a = 2\r    print" in _diff(b"diff --git a/x b/x\n+    a = 2\r    print('x')\n")       # never shown as a new line
    with pytest.raises(merge_review.Unreviewable, match="UTF-8"):
        _diff(b"diff --git a/x b/x\n+\xff\n")


def test_a_diff_github_may_have_cut_is_refused():
    n = reader.COMPARE_FILES                                             # GitHub lists no more: there may be others
    with pytest.raises(RuntimeError, match="complete"):
        _diff(b"diff --git a/x b/x\n" * n, files=[{}] * n)
    assert _diff(b"diff --git a/x b/x\n" * (n - 1), files=[{}] * (n - 1))


def test_reviews_are_off_unless_the_flag_is_true(monkeypatch):
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.delenv(reader.FLAG, raising=False)
    assert reader.enabled() is False
    monkeypatch.setenv(reader.FLAG, "true")
    assert reader.enabled() is True
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: False)
    assert reader.enabled() is False                                     # the flag alone is not a credential


def test_the_heartbeat_says_what_the_host_can_do(host, monkeypatch):
    """An idle host proves its read token every READ_CHECK, so neither answer is kept for ever."""
    from app import control
    db, _ = host
    state = lambda: merge_authority.read_state(merge_authority.HOST_STATE)                                   # noqa: E731
    now, asked = datetime.now(timezone.utc), []

    def token(**kw):
        asked.append(kw["permissions"])
        return "ghs_read_only", FUTURE, BOT
    monkeypatch.setattr(stage_c_merge_app, "installation_token", token)
    executor.tick(db, now=now)
    assert state()["github_read"] == "ok" and state()["enabled"] is True and state()["paused"] is False
    executor.tick(db, now=now + reader.READ_CHECK)
    assert asked == [stage_c_merge_app.READ_PERMISSIONS]                  # not again so soon
    later = now + reader.READ_CHECK + timedelta(seconds=1)
    monkeypatch.setattr(reader, "read_token_check", lambda: (_ for _ in ()).throw(RuntimeError("401")))
    executor.tick(db, now=later)
    assert state()["github_read"] == "failed" and state()["at"] == later.isoformat()
    monkeypatch.setattr(control, "agents_paused", lambda db: True)
    executor.tick(db, now=later + 2 * reader.READ_CHECK)
    assert state()["paused"] is True and state()["github_read_at"] == later.isoformat()    # paused: nothing is read


def test_a_ledger_that_cannot_be_written_ends_no_pass(host, monkeypatch):
    db, _ = host

    def full(*a, **k):
        raise merge_authority.Unavailable("disk full")
    monkeypatch.setattr(merge_authority, "write_state", full)
    executor.tick(db)
    assert reader.review_pass(db, {}, diff_fn=lambda n, h: ("e" * 40, "diff"))["task"] == "TASK-0070"


def test_a_malformed_task_stops_no_review_and_is_named(ready):
    db, _ = ready
    for n in range(1, 30):
        db.add(models.Task(key=f"TASK-{n:04}", title="t", objective="o", success_criteria="s", context={"improvement": "x"},
                           status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    assert reader.review_pass(db, reviewers, diff_fn=lambda n, h: ("e" * 40, "diff"))["task"] == "TASK-0070"
    named = merge_authority.read_state(merge_authority.REVIEWS_STATE)["problems"]
    assert len(named) == reader.MAX_PROBLEMS + 1 and named[0]["row"] == "TASK-0001" and named[-1]["row"] == "9 more"


def test_every_connection_of_the_host_waits_a_bounded_time_for_a_lock(monkeypatch):
    """A compromised worker can hold any row lock."""
    from sqlalchemy import create_engine, event
    from app import stage_c_merge_host as merge_host
    engine, seen = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/none"), []
    monkeypatch.setattr(merge_host, "engine", engine)

    class Stop(BaseException):
        pass

    def start(**kw):                                                      # main() bounds the waits before its first loop starts
        @event.listens_for(engine, "do_connect")
        def connect(dialect, record, args, params):
            seen.append(params.get("options"))
            raise Stop
        with pytest.raises(Stop):
            engine.connect()
        raise Stop
    monkeypatch.setattr(merge_host.threading, "Thread", start)
    with pytest.raises(Stop):
        merge_host.main()
    assert seen == ["-c lock_timeout=5s"]


def test_review_pass_reviews_a_ready_head_once(ready, monkeypatch):
    db, task = ready
    asked = []

    def approve(packet):
        asked.append(packet["diff"])
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    reviewers = {p: approve for p in merge_review.PROVIDERS}
    read = lambda number, head: ("e" * 40, f"diff of {number} at {head}")                                   # noqa: E731
    with monkeypatch.context() as m:
        m.setenv(reader.FLAG, "false")
        assert reader.review_pass(db, reviewers, diff_fn=read) is None
    assert reader.review_pass(db, reviewers, diff_fn=read)["codex"] == "APPROVE" and asked == [f"diff of 7 at {SHA}"] * 2
    assert reader.review_pass(db, reviewers, diff_fn=read) is None and len(asked) == 2
    assert merge_review.denial(task, 7, SHA) is None


def test_the_reviewers_get_the_results_of_the_checks_and_nobody_is_asked_without_them(ready, monkeypatch):
    """A promise that CI will be checked is no evidence: the first real task was rejected over it, for good."""
    db, task = ready
    facts, asked = executor.read_facts(7), []

    def approve(packet):
        asked.append(packet["checks"])
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    reviewers, read = {p: approve for p in merge_review.PROVIDERS}, lambda number, head: ("e" * 40, "diff")

    def shows(**changed):
        return reader.review_pass(db, reviewers, diff_fn=read, facts_fn=lambda number: {**facts, **changed})
    first, *others = facts["runs"]
    for changed in ({"runs": [{**first, "status": "in_progress", "conclusion": None}, *others]}, {"runs": [{**first, "conclusion": "failure"}, *others]},
                    {"runs": [{**first, "head_sha": "b" * 40}, *others]}, {"runs": [{**first, "event": "push"}, *others]},
                    {"runs": [{**first, "path": ".github/workflows/other.yml"}, *others]}, {"runs": others}, {"runs": [first, *facts["runs"]]},
                    {"runs": []}, {"checks_complete": False}, {"head_sha": "b" * 40}, {"status_problems": ["unknown publisher"]}):
        assert set(v for k, v in shows(**changed).items() if k in merge_review.PROVIDERS) == {
            "NOT_ASKED (GitHub does not show every required check of this commit as passed yet)"}, changed

    def unreadable(number):
        raise RuntimeError("GitHub read failed")
    assert reader.review_pass(db, reviewers, diff_fn=read, facts_fn=unreadable)["codex"].startswith("NO_VERDICT")
    assert asked == [] and merge_review.denial(task, 7, SHA) == "merge_review_missing"      # none of these spent an ask
    assert shows()["codex"] == "APPROVE" and len(asked) == 2 and merge_review.denial(task, 7, SHA) is None
    assert all(f"- workflow {run['path']}: run on head commit {SHA}, status completed, conclusion success" in text.splitlines()
               for text in asked for run in facts["runs"])


@pytest.mark.parametrize("wrong", [None, {"head_sha": "b" * 40}, {"conclusion": "failure"}, {"status": "in_progress", "conclusion": None},
                                   {"path": ".github/workflows/other.yml"}, {"event": "push"}, {"head_branch": "task/TASK-9999"}])
def test_the_evidence_comes_from_githubs_answers_for_this_commit(wrong):
    """From GitHub's raw answers, through the merge host's reader, to the text: one run that is not a passed run of a required
    workflow for this commit is enough to ask nobody."""
    policy, asked = executor.stage_c_merge_gate._policy(), []
    repo = executor.stage_c_merge_gate.REPOSITORY
    pr = {"state": "open", "merged": False, "draft": False, "head_sha": SHA, "head_ref": "task/TASK-0070", "head_repo": repo,
          "base_ref": "main", "merged_by": None, "merged_at": None, "merge_commit": None}
    runs = [{"path": path, "name": f"name {n}", "head_sha": SHA, "head_branch": "task/TASK-0070", "event": "pull_request", "status": "completed",
             "conclusion": "success", "run_number": 1, "run_attempt": 1, "updated_at": "2026-12-26T10:00:00Z", "run_repo": repo, "head_repo": repo}
            for n, path in enumerate(policy["workflows"])]
    runs[0].update(wrong or {})

    def github(cmd, **kw):
        asked.append(cmd[4])
        body = pr if "/pulls/" in cmd[4] else {"total_count": len(runs), "workflow_runs": runs} if "/actions/runs" in cmd[4] else []
        return SimpleNamespace(returncode=0, stdout=json.dumps(body))
    facts = executor.read_facts(7, mint_fn=lambda: ("ghs_read_only", FUTURE, BOT), revoke_fn=lambda token: None, run=github)
    assert any(f"actions/runs?head_sha={SHA}&event=pull_request" in path for path in asked)
    if wrong:
        with pytest.raises(merge_review.ChecksNotGreen):
            reader.green_checks(SHA, facts)
    else:
        text = reader.green_checks(SHA, facts)
        assert all(f"- workflow {r['path']}: run on head commit {SHA}, status completed, conclusion success" in text for r in runs)
        assert "name 0" not in text                                     # written by the change under review
        with pytest.raises(merge_review.ChecksNotGreen):
            reader.green_checks("b" * 40, facts)


@pytest.mark.parametrize("state", ["success", "failure", "pending", None])
def test_a_commit_status_the_policy_requires_must_have_passed(ready, state):
    policy = {**executor.stage_c_merge_gate._policy(), "required_statuses": ["ci/other"]}
    facts = {**executor.read_facts(7), "statuses": {"ci/other": state} if state else {}}
    if state == "success":
        assert f"- commit status ci/other on {SHA}: success" in reader.green_checks(SHA, facts, policy).splitlines()
    else:
        with pytest.raises(merge_review.ChecksNotGreen):
            reader.green_checks(SHA, facts, policy)


def test_an_old_verdict_does_not_end_the_review_pass(ready):
    """TASK-0070 has one verdict and its other reviewer has no quota: the next head is reviewed in the same pass."""
    db, task = ready
    db.add(models.Task(key="TASK-0071", title="later", objective="other", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    quota = []

    def approve(packet):
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}

    def codex(packet):
        if not quota:
            raise RuntimeError("no quota")
        return approve(packet)
    reviewers = {**{p: approve for p in merge_review.PROVIDERS}, "codex": codex}
    read = lambda number, head: ("e" * 40, "diff")                                                          # noqa: E731
    assert reader.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0070"        # Claude's verdict
    merge_authority.write_try("TASK-0071", SHA, {"at": "2099-01-01T00:00:00+00:00"})  # TASK-0070 is tried first again
    quota.append(1)
    assert reader.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0071"


def test_the_review_pass_writes_a_kept_rejection_when_the_ledger_is_back(ready, monkeypatch):
    """Its head is no longer waiting for a review, and no other head is: the pass itself must write it."""
    db, task = ready
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {})
    asked = []

    def reject(packet):
        asked.append(1)
        return {"verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": ["why"]}

    def full(*a):
        raise merge_authority.Unavailable("disk full")
    reviewers, read = {p: reject for p in merge_review.PROVIDERS}, lambda number, head: ("e" * 40, "diff")
    with monkeypatch.context() as m:
        m.setattr(merge_authority, "write_review", full)
        reader.review_pass(db, reviewers, diff_fn=read)
        reader.review_pass(db, reviewers, diff_fn=read)                      # still full: the pass goes on, nobody is asked again
    assert asked == [1] and merge_authority.head_reviews(SHA) == []
    reader.review_pass(db, reviewers, diff_fn=read)
    assert [r[2]["verdict"] for r in merge_authority.head_reviews(SHA)] == ["REJECT"] and merge_review._UNWRITTEN == {}
    assert asked == [1] and merge_review.denial(task, 7, SHA) == "merge_review_rejected"


def test_an_unreviewable_head_never_holds_up_another(ready):
    db, task = ready
    context = {**task.context}
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI", context=context,
                       status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    bodies, asked = ["Binary files a/x and b/x differ\n", "diff"], []

    def approve(packet):
        asked.append(packet["diff"])
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    reviewers = {p: approve for p in merge_review.PROVIDERS}
    out = reader.review_pass(db, reviewers, diff_fn=lambda n, h: ("e" * 40, bodies.pop(0)))
    assert out["task"] == "TASK-0071" and out["claude"] == "APPROVE" and asked == ["diff"] * 2
    from app import main_watch
    shown = main_watch.merge_view(task, 7, SHA)["reviews"]
    assert [r["verdict"] for r in shown] == [None, None] and all("binary" in r["why"] for r in shown)


def test_a_contract_edited_during_an_earlier_review_is_reviewed_as_it_is_now(ready):
    """A verdict on the old text would be kept for that head, which could then never be merged."""
    db, task = ready
    later = models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                        context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1)
    db.add(later)
    db.commit()
    bodies = ["Binary files a/x and b/x differ\n", "diff"]

    def read(number, head):
        if len(bodies) == 2:                               # while TASK-0070 is tried
            with db.get_bind().begin() as other:           # another connection: this session keeps the row it loaded
                other.execute(models.Task.__table__.update().where(models.Task.key == "TASK-0071").values(objective="fix more"))
        return "e" * 40, bodies.pop(0)
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    assert reader.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0071"
    db.refresh(later)
    assert later.objective == "fix more" and merge_review.denial(later, 7, SHA) is None


def test_a_pause_during_a_review_starts_no_other_one(ready):
    from app import control
    db, task = ready
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    read = []

    def unreviewable(number, head):                        # so the pass would go on to the next head
        read.append(head)
        with db.get_bind().begin() as other:
            other.execute(models.ControlState.__table__.insert().values(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        return "e" * 40, "Binary files a/x and b/x differ\n"
    assert reader.review_pass(db, dict.fromkeys(merge_review.PROVIDERS), diff_fn=unreviewable)["task"] == "TASK-0070"
    assert len(read) == 1 and reader.review_pass(db, {}, diff_fn=unreviewable) is None


def test_a_pause_between_the_two_reviewers_of_a_pass_stops_the_second(ready):
    from app import control
    db, _ = ready
    first, second = merge_review.PROVIDERS

    def approve_and_pause(packet):
        with db.get_bind().begin() as other:
            other.execute(models.ControlState.__table__.insert().values(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    out = reader.review_pass(db, {first: approve_and_pause}, diff_fn=lambda n, h: ("e" * 40, "diff"))
    assert out[first] == "APPROVE" and out[second] == "NOT_ASKED (agents are paused)"


def test_no_transaction_is_open_while_a_review_runs(ready):
    """A review takes minutes: an open transaction holds the tasks table against a migration for that long."""
    db, task = ready
    seen = []

    def read(number, head):
        seen.append(("diff", db.in_transaction()))
        return "e" * 40, "diff"

    def reviewer(provider):
        def ask(packet):
            seen.append((provider, db.in_transaction()))
            return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
        return ask
    reader.review_pass(db, {p: reviewer(p) for p in merge_review.PROVIDERS}, diff_fn=read)
    assert seen == [(step, False) for step in ("diff", *merge_review.PROVIDERS)]
    assert merge_review.denial(task, 7, SHA) is None                      # the review is of the task's own text
    task.objective = "something else"
    assert merge_review.denial(task, 7, SHA) == "merge_review_changed"    # and a text changed meanwhile is still refused


def test_the_longest_untried_head_is_reviewed_first(ready):
    db, task = ready
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    merge_authority.write_try("TASK-0070", SHA, {"at": "2026-12-22T00:00:00+00:00", "out": {}})
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    read = lambda n, h: ("e" * 40, "diff")                                                                 # noqa: E731
    assert [reader.review_pass(db, reviewers, diff_fn=read)["task"] for _ in range(2)] == ["TASK-0071", "TASK-0070"]


def test_the_review_pass_keeps_the_count_of_asks(ready):
    db, _ = ready
    asked = []
    def bad(packet):
        asked.append(1)
        raise RuntimeError("timeout")
    t0 = datetime.now(timezone.utc)
    for minute in (0, 1, 5, 6, 10, 15):
        reader.review_pass(db, {p: bad for p in merge_review.PROVIDERS}, diff_fn=lambda n, h: ("e" * 40, "+x\n"),
                       now=t0 + timedelta(minutes=minute))
    assert len(asked) == 2 * 3                                                         # at 0, 5 and 15 minutes


def test_a_head_that_moved_during_an_earlier_review_is_not_reviewed(ready):
    db, task = ready
    later = models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                        context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1)
    db.add(later)
    db.commit()
    asked = []

    def read(number, head):
        asked.append(head)
        with db.get_bind().begin() as other:               # while TASK-0070 is tried, TASK-0071 is no longer ready
            other.execute(models.Task.__table__.update().where(models.Task.key == "TASK-0071").values(context={}))
        return "e" * 40, "Binary files a/x and b/x differ\n"
    assert reader.review_pass(db, {}, diff_fn=read)["task"] == "TASK-0070" and asked == [SHA]


def test_unrevoked_read_token_is_shown():
    seen = []
    def run(cmd, **kw):
        raise RuntimeError("stop")
    with pytest.raises(RuntimeError):
        reader.read_diff(7, SHA, mint_fn=lambda: ("ghs_read_only", FUTURE, BOT), revoke_fn=lambda t: "HTTP_500", run=run,
                      on_unrevoked=lambda *a: seen.append(a))
    # GitHub's expiry is on GitHub's clock: the same margin as for a merge token
    assert seen == [((FUTURE + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), "HTTP_500", True)]
    reader._read_token_left(*seen[0])
    (item,) = _shown()
    assert item["kind"] == "merge_token" and "read-only" in item["title"] and "can change nothing" in item["why"]


def test_broader_read_token_not_called_read_only(host, monkeypatch):
    """A read token refused for OTHER permissions and not revoked may be write-capable. Both read
    paths say so, and a later or shorter read-only warning never replaces or hides it before it expires."""
    db, _ = host
    late = datetime.now(timezone.utc) + timedelta(minutes=60)
    def refused(**kw):
        err = stage_c_merge_app.AppAuthError("other permissions than requested; NOT revoked")
        err.unrevoked = {"failure": "HTTP_500", "expires_by": late.isoformat()}
        raise err
    seen = []
    with pytest.raises(RuntimeError):
        reader.read_diff(7, SHA, mint_fn=refused, on_unrevoked=lambda *a: seen.append(a))
    assert seen == [(late.isoformat(), "HTTP_500", False)]
    monkeypatch.setattr(stage_c_merge_app, "installation_token", refused)
    executor.tick(db)                                                                        # the idle check's path
    reader._read_token_left((late + timedelta(minutes=5)).isoformat(), "Timeout", True)     # read-only, and later
    reader._read_token_left((late - timedelta(minutes=20)).isoformat(), "Timeout", False)
    for now in (None, late - timedelta(minutes=1)):
        (item,) = [i for i in _shown(now=now) if "read-only" not in i["title"]]
        assert "unverified" in item["title"] and "may be able to write" in item["why"] and late.isoformat() in item["why"]
        assert "can change nothing" not in item["why"]
    (item,) = _shown(now=late + timedelta(seconds=1))                        # each until its own expiry
    assert "read-only" in item["title"]
    assert _shown(now=late + timedelta(minutes=6)) == []


def test_idle_check_unrevoked_read_token_shown(host, monkeypatch):
    db, _ = host
    monkeypatch.setattr(reader, "read_token_check", lambda: ("ghs_read_only", FUTURE))
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", lambda t: "HTTP_500")
    executor.tick(db)
    assert [i["kind"] for i in _shown()] == ["merge_token"]


def test_an_unanswered_token_request_is_shown_and_a_refused_one_is_not(host, monkeypatch):
    db, _ = host

    def failing(maybe):
        def mint(**kw):
            err = stage_c_merge_app.AppAuthError("x")
            err.maybe_minted = maybe
            raise err
        return mint
    monkeypatch.setattr(stage_c_merge_app, "installation_token", failing(False))
    executor.tick(db)
    assert _shown() == []                                                # a definite refusal: nothing exists
    monkeypatch.setattr(stage_c_merge_app, "installation_token", failing(True))
    reader._heartbeat(None, github_read_at=None)
    executor.tick(db)
    (item,) = _shown()
    assert "unverified" in item["title"] and "not answered" in item["why"] and "may be able to write" in item["why"]
    seen = []
    with pytest.raises(RuntimeError):
        reader.read_diff(7, SHA, on_unrevoked=lambda *a: seen.append(a))
    assert len(seen) == 1 and seen[0][2] is False and "not answered" in seen[0][1]
