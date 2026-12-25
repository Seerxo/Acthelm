"""Activation blocker A: the merge host's own review, kept where the worker cannot write."""
import json
import os
import pathlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import merge_authority, merge_review

HEAD, NOW = "a" * 40, datetime(2026, 12, 22, tzinfo=timezone.utc)
DIFF = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"


@pytest.fixture
def task(tmp_path, monkeypatch):
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path))
    (tmp_path / "host").mkdir()
    return SimpleNamespace(key="TASK-0070", objective="fix x", title="t", success_criteria="x is b")


def _says(verdict, seen=None):
    def ask(packet):
        if seen is not None:
            seen.append(packet)
        return {"verdict": verdict, "fingerprint": packet["fingerprint"], "findings": ["why"]}
    return ask


def _obtain(task, claude, codex, diff=DIFF):
    return merge_review.obtain(task, 7, HEAD, "CI green", lambda n, h: ("c" * 40, diff), {"claude": claude, "codex": codex}, NOW)


def test_both_providers_must_approve(task):
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"
    seen = []
    assert _obtain(task, _says("APPROVE", seen), _says("APPROVE", seen)) == {"claude": "APPROVE", "codex": "APPROVE"}
    assert [p["diff"] for p in seen] == [DIFF, DIFF]
    assert merge_review.denial(task, 7, HEAD) is None


def test_one_rejection_is_final_for_the_head(task):
    _obtain(task, _says("APPROVE"), _says("REJECT"))
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"
    assert _obtain(task, _says("APPROVE"), _says("APPROVE"))["codex"] == "REJECT"
    merge_authority.write_review(task.key, HEAD, "codex", {"verdict": "APPROVE"})
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"


def test_a_rejected_head_stays_rejected(task):
    """Which task a head belongs to is a database claim: a rejection follows the head to every task key."""
    from app import main_watch
    _obtain(task, _says("REJECT"), _says("APPROVE"))
    other = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
    asked = []
    assert merge_review.denial(other, 7, HEAD) == "merge_review_rejected"
    assert "rejected under TASK-0070" in _obtain(other, _says("APPROVE", asked), _says("APPROVE", asked))["claude"] and asked == []
    for p in merge_review.PROVIDERS:                                       # approvals from before that rejection
        merge_authority.write_review(other.key, HEAD, p, {"pr": 7, "base": "c" * 40, "head": HEAD, "verdict": "APPROVE",
                                                          "contract": merge_review.contract(other), "diff": merge_review.digest(DIFF)})
    view = main_watch.merge_view(other, 7, HEAD)
    assert view["denial"] == "merge_review_rejected"
    assert [(r["task"], r["provider"], r["verdict"]) for r in view["rejected_elsewhere"]] == [("TASK-0070", "claude", "REJECT")]


def test_an_approval_covers_only_its_pr_head_and_contract(task):
    _obtain(task, _says("APPROVE"), _says("APPROVE"))
    assert merge_review.denial(task, 8, HEAD) == "merge_review_changed"
    assert merge_review.denial(task, 7, "b" * 40) == "merge_review_missing"
    task.success_criteria = "anything"
    assert merge_review.denial(task, 7, HEAD) == "merge_review_changed"


def test_no_verdict_records_nothing_and_is_asked_again(task):
    def down(packet):
        raise RuntimeError("quota")
    wrong = lambda packet: {"verdict": "APPROVE", "fingerprint": "0" * 64}      # noqa: E731
    assert _obtain(task, down, wrong) == {"claude": "NO_VERDICT (RuntimeError)", "codex": "NO_VERDICT (it approved another change)"}
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"
    merge_review.obtain(task, 7, HEAD, "", lambda n, h: ("c" * 40, DIFF), {p: _says("APPROVE") for p in merge_review.PROVIDERS},
                        NOW + merge_review.FIRST_WAIT)
    assert merge_review.denial(task, 7, HEAD) is None


def test_any_rejection_counts(task):
    """A rejection that repeats the fingerprint wrongly is kept, under our fingerprint; an approval does not replace it."""
    from app import main_watch
    cut = lambda p: {"verdict": "REJECT", "fingerprint": p["fingerprint"][:9], "findings": ["unsafe"]}      # noqa: E731
    assert _obtain(task, cut, _says("APPROVE"))["claude"] == "REJECT"
    assert _obtain(task, _says("APPROVE"), _says("APPROVE"))["claude"] == "REJECT"
    r = merge_authority.read_review(task.key, HEAD, "claude")
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected" and len(r["fingerprint"]) == 64 and r["findings"] == ["unsafe"]
    # The commit is amended: what the earlier one was rejected for is still shown, and for this task also beside another PR.
    view = main_watch.merge_view(task, 7, "b" * 40)
    assert view["denial"] == "merge_review_missing"
    assert [(x["head"], x["verdict"], x["findings"]) for x in view["rejected_elsewhere"]] == [(HEAD, "REJECT", ["unsafe"])]
    assert [(x["head"], x["pr"]) for x in main_watch.merge_view(task, 8, "b" * 40)["rejected_elsewhere"]] == [(HEAD, 7)]
    stranger = SimpleNamespace(**{**vars(task), "key": "TASK-0072"})
    assert main_watch.merge_view(stranger, 8, "b" * 40)["rejected_elsewhere"] == []
    assert [r["task"] for r in main_watch.merge_view(stranger, 7, "b" * 40)["rejected_elsewhere"]] == [task.key]   # the same PR


OTHER = DIFF.replace("+b", "+c")                                           # a coder's fix: another change
MOVED = DIFF.replace("@@ -1 +1 @@", "@@ -9,2 +9,2 @@").replace("--- a/x.py", "index 1a2b..3c4d 100644\n--- a/x.py")


def _elsewhere(task, codex, diff, *, pr=8, head="b" * 40, key="TASK-0071"):
    other = SimpleNamespace(**{**vars(task), "key": key})
    asked = []
    out = merge_review.obtain(other, pr, head, "CI green", lambda n, h: ("c" * 40, diff),
                              {"claude": _says("APPROVE", asked), "codex": codex or _says("APPROVE", asked)}, NOW + timedelta(days=9))
    return out, len(asked), merge_review.denial(other, pr, head)


@pytest.mark.parametrize("lost", [False, True], ids=["rejected", "lost"])
def test_the_same_change_stays_refused_under_any_head_pr_and_task(task, monkeypatch, lost):
    from app import main_watch, stage_c_runner
    _restart(monkeypatch)

    def codex(packet):
        if lost:
            raise stage_c_runner.AnswerLost("codex: gone")
        return _says("REJECT")(packet)
    first = MOVED if lost else DIFF.replace("a/x.py b/x.py", "a/x.py b/x.py\nindex 1a2b..3c4d 100644")
    _obtain(task, _says("APPROVE"), codex, first)
    _restart(monkeypatch)
    for same in (first, first.replace("1a2b..3c4d", "5e6f..7a8b").replace("@@ -1 +1 @@", "@@ -5 +5 @@")):
        out, asked, denied = _elsewhere(task, None, same)
        assert asked == 0 and denied == "merge_review_missing" and ("may be" if lost else "same change was rejected under TASK-0070, PR #7") in out["codex"]
    # Under another task, PR and commit: the refusal is shown with its task, or the founder sees a refusal without its reason.
    stranger = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
    (why,) = main_watch.merge_view(stranger, 8, "b" * 40)["rejected_elsewhere"]
    assert (why["task"], why["head"], why["same_change"], why["verdict"]) == ("TASK-0070", HEAD, True, None if lost else "REJECT")
    assert _elsewhere(task, None, OTHER, head="d" * 40)[1:] == (2, None)   # a changed diff is reviewed, and can be merged
    shown = main_watch.merge_view(task, 8, "b" * 40)["rejected_elsewhere"]  # this task's, although the PR is another one
    assert [(r["task"], r["provider"], r["verdict"], r["pr"]) for r in shown] == [("TASK-0070", "codex", None if lost else "REJECT", 7)]
    amended = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})            # its other commit has another change: listed, and said to be one
    merge_authority.write_review("TASK-0071", "e" * 40, "claude", {"pr": 8, "head": "e" * 40, "verdict": "REJECT", "diff": "0" * 64})
    assert [r["same_change"] for r in main_watch.merge_view(amended, 8, "b" * 40)["rejected_elsewhere"] if r["head"] == "e" * 40] == [False]


def test_a_lost_answer_about_this_head_under_another_task_is_listed(task, monkeypatch):
    from app import main_watch, stage_c_runner

    def gone(packet):
        raise stage_c_runner.AnswerLost("codex: gone")
    _obtain(task, _says("APPROVE"), gone)
    _restart(monkeypatch)
    other = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
    assert [(r["task"], r["verdict"], r["same_change"]) for r in main_watch.merge_view(other, 9, HEAD)["rejected_elsewhere"]] == [("TASK-0070", None, True)]
    assert main_watch.merge_view(task, 7, HEAD)["rejected_elsewhere"] == []                       # its own is in the reviews


@pytest.mark.parametrize("lost", [False, True], ids=["rejected", "lost"])
def test_two_approvals_do_not_outlive_a_refusal_of_the_same_change_elsewhere(task, monkeypatch, lost):
    _restart(monkeypatch)
    assert _elsewhere(task, None, DIFF)[2] is None
    if lost:
        merge_authority.write_try(task.key, HEAD, {"asks": {"codex": {"n": 1, "last": NOW.isoformat(), "open": True, "pr": 7,
                                                                      "diff": merge_review.digest(DIFF)}}})
    else:
        merge_authority.write_review(task.key, HEAD, "codex", {"verdict": "REJECT", "pr": 7, "diff": merge_review.digest(DIFF)})
    other = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
    assert merge_review.denial(other, 8, "b" * 40) == ("merge_review_interrupted" if lost else "merge_review_rejected")


def test_a_kept_rejection_counts_for_the_same_change_before_the_ledger_takes_it(task, monkeypatch):
    _restart(monkeypatch)
    assert _elsewhere(task, None, DIFF)[2] is None
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {(task.key, HEAD, "codex"): {"verdict": "REJECT", "diff": merge_review.digest(DIFF)}})
    assert merge_review.denial(SimpleNamespace(**{**vars(task), "key": "TASK-0071"}), 8, "b" * 40) == "merge_review_rejected"


def test_an_approval_without_the_digest_of_its_change_does_not_count(task):
    _obtain(task, _says("APPROVE"), _says("APPROVE"))
    path = next(pathlib.Path(os.environ[merge_authority.DIR_ENV]).glob("host/*.codex.review"))
    record = json.loads(path.read_text())
    path.write_text(json.dumps({k: v for k, v in record.items() if k != "diff"}))
    assert merge_review.denial(task, 7, HEAD) == "merge_review_changed"


@pytest.mark.parametrize("diff", ["", "Binary files a/x and b/x differ\n", "x" * (merge_review.MAX_DIFF + 1),
                                  "+    a = 2\r    print('x')\n", "\u20ac" * (merge_review.MAX_REQUEST // 7)],
                         ids=["empty", "binary", "large", "bare-cr", "encoded"])
def test_what_a_reviewer_cannot_see_is_never_approved(task, diff):
    assert all(v.startswith("UNREVIEWABLE (") for v in _obtain(task, _says("APPROVE"), _says("APPROVE"), diff).values())
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"


def test_a_damaged_or_missing_ledger_denies(task, tmp_path, monkeypatch):
    (tmp_path / f"host/{task.key}.{HEAD}.claude.review").write_text("{")
    assert merge_review.denial(task, 7, HEAD) == "merge_authority_unavailable"
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "none"))
    assert merge_review.denial(task, 7, HEAD) == "merge_authority_unavailable"


def test_both_verdicts_name_one_base(task):
    body = {"pr": 7, "head": HEAD, "contract": merge_review.contract(task), "verdict": "APPROVE", "diff": merge_review.digest(DIFF)}
    merge_authority.write_review(task.key, HEAD, "claude", {**body, "base": "c" * 40})
    merge_authority.write_review(task.key, HEAD, "codex", {**body, "base": "d" * 40})
    assert merge_review.denial(task, 7, HEAD) == "merge_review_changed"


def test_a_crlf_file_is_reviewable(task):
    assert _obtain(task, _says("APPROVE"), _says("APPROVE"), "+a\r\n+b\r\n")["codex"] == "APPROVE"


def test_a_padded_contract_is_never_asked(task):
    task.objective = "fix x" + " " * merge_review.MAX_CONTRACT
    seen = []
    assert "too long" in _obtain(task, _says("REJECT", seen), _says("REJECT", seen))["claude"] and seen == []


@pytest.mark.parametrize("findings", [["\U0001f600" * 2000] * 20, 5, "why"], ids=["huge", "number", "text"])
def test_a_rejection_is_recorded_whatever_its_findings(task, findings):
    reject = lambda p: {"verdict": "REJECT", "fingerprint": p["fingerprint"], "findings": findings}         # noqa: E731
    _obtain(task, reject, reject)
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"
    assert merge_authority.read_review(task.key, HEAD, "codex")["findings"]


def test_a_rejection_the_ledger_did_not_take_is_not_forgotten(task, monkeypatch):
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {})
    asked = []

    def full(*a):
        raise merge_authority.Unavailable("disk full")
    with monkeypatch.context() as m:
        m.setattr(merge_authority, "write_review", full)
        for claude in (_says("REJECT"), _says("APPROVE", asked)):          # the second pass asks nobody
            with pytest.raises(merge_authority.Unavailable):
                _obtain(task, claude, _says("APPROVE", asked))
        other = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
        assert asked == [] and merge_review.denial(other, 7, HEAD) == "merge_review_rejected"
    assert _obtain(task, _says("APPROVE", asked), _says("APPROVE", asked))["claude"] == "REJECT" and asked == []
    assert merge_authority.read_review(task.key, HEAD, "claude")["findings"] == ["why"] and merge_review._UNWRITTEN == {}
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"


def _restart(monkeypatch):
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {})
    monkeypatch.setattr(merge_review, "_ENDED", set())


@pytest.mark.parametrize("lost", ["answer", "write"])
def test_a_head_whose_review_the_host_did_not_survive_is_never_merged(task, monkeypatch, lost):
    """A rejection the host took with it must not be followed by an approval, under this task or another one."""
    _restart(monkeypatch)
    approve_all = {p: _says("APPROVE") for p in merge_review.PROVIDERS}

    class Killed(BaseException):
        pass

    def die(*a):
        raise Killed
    with monkeypatch.context() as m, pytest.raises((Killed, merge_authority.Unavailable)):
        if lost == "write":
            m.setattr(merge_authority, "write_review", lambda *a: (_ for _ in ()).throw(merge_authority.Unavailable("disk full")))
        _obtain(task, die if lost == "answer" else _says("REJECT"), approve_all["codex"])
    _restart(monkeypatch)
    later, asked = NOW + timedelta(days=30), []
    other = SimpleNamespace(**{**vars(task), "key": "TASK-0071"})
    for t in (task, other):
        out = merge_review.obtain(t, 7, HEAD, "CI green", lambda n, h: ("c" * 40, DIFF),
                                  {p: _says("APPROVE", asked) for p in merge_review.PROVIDERS}, later)
        assert all("a rejection may be" in out[p] for p in merge_review.PROVIDERS) and asked == []
        assert merge_review.denial(t, 7, HEAD) == "merge_review_missing"
    for p in merge_review.PROVIDERS:                                       # approvals the other task had already
        merge_authority.write_review(other.key, HEAD, p, {"pr": 7, "base": "c" * 40, "head": HEAD, "verdict": "APPROVE",
                                                          "contract": merge_review.contract(other), "diff": merge_review.digest(DIFF)})
    assert merge_review.denial(other, 7, HEAD) == "merge_review_interrupted"


def test_a_head_is_not_lost_when_the_ask_could_not_be_noted(task, monkeypatch):
    """The file is replaced and only its directory sync fails: the ledger says open, and nobody was asked."""
    _restart(monkeypatch)
    real, asked = merge_authority.write_try, []

    def written_but_unsure(*a):
        real(*a)
        raise merge_authority.Unavailable("EIO")
    with monkeypatch.context() as m, pytest.raises(merge_authority.Unavailable):
        m.setattr(merge_authority, "write_try", written_but_unsure)
        _obtain(task, _says("APPROVE", asked), _says("APPROVE", asked))
    assert asked == [] and merge_review.interrupted(HEAD) == []
    assert _at(task, 60, _says("APPROVE")) == "APPROVE" and merge_review.denial(task, 7, HEAD) is None


def test_an_answer_lost_on_its_way_is_not_asked_again(task, monkeypatch):
    from app import stage_c_runner
    _restart(monkeypatch)

    def lost(packet):
        raise stage_c_runner.AnswerLost("codex: BROKEN: reasoner: ReadTimeout")
    assert "a rejection may be" in _at(task, 0, lost)
    assert "a rejection may be" in _at(task, 60 * 24 * 30, _says("APPROVE"))
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"


@pytest.mark.parametrize("error,lost", [("ConnectError", False), ("ConnectTimeout", False), ("ReadTimeout", True),
                                        ("RemoteProtocolError", True), ("ReadError", True),
                                        (400, False), (404, False), (413, False), (500, True), (502, True)])
def test_only_a_request_that_reached_no_model_counts_as_not_answered(error, lost):
    import httpx
    from app import providers, stage_c_runner

    class Client:
        def get(self, url, timeout):
            return httpx.Response(200, json={"codex": {"health": "AVAILABLE"}}, request=httpx.Request("GET", url))

        def post(self, url, json, timeout):
            if isinstance(error, int):
                return httpx.Response(error, json={}, request=httpx.Request("POST", url))
            raise getattr(httpx, error)("gone")
    ask = stage_c_runner.provider_reviewer(providers.RemoteProvider("codex", "http://reasoner:8100", client=Client(), environ={}))
    with pytest.raises(RuntimeError) as failed:
        ask({"diff": "x"})
    assert isinstance(failed.value, stage_c_runner.AnswerLost) is lost


def _listed(tmp_path):
    """The runbook's command, on this ledger."""
    import re
    import subprocess
    from pathlib import Path
    runbook = (Path(__file__).resolve().parents[1] / "docs/runbooks/stage-c-merge-app.md").read_text()
    command = re.search(r"`sudo (grep -rlE [^`]*)`", runbook)[1].replace("/var/lib/acthelm-merge-authority", str(tmp_path))
    return subprocess.run(command, shell=True, capture_output=True, text=True).stdout.split()


@pytest.mark.parametrize("claude,codex", [("APPROVE", "APPROVE"), ("REJECT", "APPROVE"), ("APPROVE", "REJECT")])
def test_the_runbooks_list_names_a_review_only_while_it_runs(task, tmp_path, monkeypatch, claude, codex):
    _restart(monkeypatch)
    during = []

    def ask(verdict):
        return lambda p: during.append(_listed(tmp_path)) or {"verdict": verdict, "fingerprint": p["fingerprint"]}
    _obtain(task, ask(claude), ask(codex))
    assert all(len(names) == 1 for names in during) and during and _listed(tmp_path) == []


def test_the_runbooks_list_is_empty_again_after_a_kept_rejection_is_written(task, tmp_path, monkeypatch):
    _restart(monkeypatch)
    with monkeypatch.context() as m, pytest.raises(merge_authority.Unavailable):
        m.setattr(merge_authority, "write_review", lambda *a: (_ for _ in ()).throw(merge_authority.Unavailable("disk full")))
        _obtain(task, _says("REJECT"), _says("APPROVE"))
    assert len(_listed(tmp_path)) == 1
    merge_review.write_kept()
    assert _listed(tmp_path) == [] and merge_review.denial(task, 7, HEAD) == "merge_review_rejected"


def test_a_verdict_counts_when_only_its_closing_note_fails(task, monkeypatch):
    _restart(monkeypatch)
    real, writes = merge_authority.write_try, []

    def no_close(key, head, body):
        writes.append(body)
        if len(writes) == 2:
            raise merge_authority.Unavailable("disk full")
        real(key, head, body)
    monkeypatch.setattr(merge_authority, "write_try", no_close)
    assert _obtain(task, _says("REJECT"), _says("APPROVE")) == {"claude": "REJECT", "codex": "APPROVE"}
    _restart(monkeypatch)
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"


def test_a_pause_between_the_two_reviewers_stops_the_second(task):
    paused, asked = [], []

    def claude(packet):
        paused.append(1)
        return _says("APPROVE")(packet)
    out = merge_review.obtain(task, 7, HEAD, "CI green", lambda n, h: ("c" * 40, DIFF), {"claude": claude, "codex": _says("APPROVE", asked)},
                              NOW, lambda: bool(paused))
    assert out == {"claude": "APPROVE", "codex": "NOT_ASKED (agents are paused)"} and asked == []


def test_a_rejection_under_another_task_that_arrives_during_the_check_is_seen(task, monkeypatch):
    _restart(monkeypatch)
    _obtain(task, _says("APPROVE"), _says("APPROVE"))
    merge_authority.write_try("TASK-0071", HEAD, {"asks": {"codex": {"n": 1, "last": NOW.isoformat(), "open": True}}})
    read, calls = merge_review.interrupted, []

    def arrives(*a):
        merge_authority.write_review("TASK-0071", HEAD, "codex", {"verdict": "REJECT"})
        calls.append(a)
        return read(*a)
    monkeypatch.setattr(merge_review, "interrupted", arrives)
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected" and calls


@pytest.mark.parametrize("restart", [False, True])
def test_an_ask_that_ended_without_a_verdict_is_asked_again(task, monkeypatch, restart):
    _restart(monkeypatch)

    def down(packet):
        raise OSError("outage")
    assert "OSError" in _obtain(task, down, lambda p: {"verdict": "APPROVE", "fingerprint": "0"})["claude"]
    if restart:
        _restart(monkeypatch)
    out = merge_review.obtain(task, 7, HEAD, "CI green", lambda n, h: ("c" * 40, DIFF),
                              {p: _says("APPROVE") for p in merge_review.PROVIDERS}, NOW + timedelta(hours=1))
    assert out == {"claude": "APPROVE", "codex": "APPROVE"} and merge_review.denial(task, 7, HEAD) is None


@pytest.mark.parametrize("answer", [{"verdict": "Maybe"}, {"Verdict": "REJECT"}, ["REJECT"], "REJECT", None])
def test_an_answer_without_a_verdict_may_be_a_rejection(task, monkeypatch, answer):
    _restart(monkeypatch)
    assert "was lost" in _obtain(task, _says("APPROVE"), lambda p: answer)["codex"]
    assert merge_review.interrupted(HEAD) == [(task.key, "codex")]
    _restart(monkeypatch)
    out = merge_review.obtain(task, 7, HEAD, "CI green", lambda n, h: ("c" * 40, DIFF),
                              {p: _says("APPROVE") for p in merge_review.PROVIDERS}, NOW + timedelta(hours=1))
    assert "was lost" in out["codex"] and merge_review.denial(task, 7, HEAD)


def test_an_outage_that_the_ledger_did_not_take_blocks_only_after_a_restart(task, monkeypatch):
    _restart(monkeypatch)
    real, writes = merge_authority.write_try, []

    def once(*a):
        writes.append(a)
        if len(writes) == 2:                                               # the note that the ask ended
            raise merge_authority.Unavailable("disk full")
        real(*a)

    def down(packet):
        raise OSError("outage")
    monkeypatch.setattr(merge_authority, "write_try", once)
    with pytest.raises(merge_authority.Unavailable):
        _obtain(task, down, _says("APPROVE"))
    assert merge_review.interrupted(HEAD) == []
    _restart(monkeypatch)
    assert merge_review.interrupted(HEAD) == [(task.key, "claude")]


def test_a_rejection_written_while_it_is_looked_for_is_seen(task, monkeypatch):
    """The review thread writes it and drops it from memory between the two reads of the merge thread."""
    body = {"verdict": "REJECT", "head": HEAD}
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {("TASK-0071", HEAD, "codex"): body})
    read = merge_authority.head_reviews

    def meanwhile(head):
        found = read(head)
        merge_review.write_kept()
        return found
    monkeypatch.setattr(merge_authority, "head_reviews", meanwhile)
    assert merge_review.rejections(HEAD) == [("TASK-0071", "codex", body)] and merge_review._UNWRITTEN == {}
    assert merge_review.rejections(HEAD) == [("TASK-0071", "codex", body)]


def test_a_record_nested_too_deep_is_unreadable_not_a_crash(task, tmp_path):
    (tmp_path / "host" / "main.state").write_text("[" * 200_000)
    with pytest.raises(merge_authority.Unavailable, match="cannot be read"):
        merge_authority._read("main.state")


def _at(task, minutes, codex):
    return merge_review.obtain(task, 7, HEAD, "CI green", lambda n, h: ("c" * 40, DIFF),
                               {"claude": _says("APPROVE"), "codex": codex}, NOW + timedelta(minutes=minutes))["codex"]


@pytest.mark.parametrize("failure", [RuntimeError("codex: QUOTA_EXHAUSTED"), RuntimeError("timeout after 300s"), None])
def test_a_reviewer_without_a_usable_verdict_is_asked_ever_less_often(task, failure):
    asked = []
    def bad(packet):
        asked.append(1)
        if failure is not None:
            raise failure
        return {"verdict": "APPROVE", "fingerprint": "0" * 64}
    minutes = []
    for minute in range(0, 24 * 60, 5):                                    # one day of passes
        before = len(asked)
        out = _at(task, minute, bad)
        if len(asked) > before:
            minutes.append(minute)
    assert minutes == [0, 5, 15, 35, 75, 155, 315, 555, 795, 1035, 1275]
    assert "asked 11 times" in out and "asked again after 2026-12-23 01:15 UTC" in out
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"    # and not mergeable without it
    assert _at(task, 1275 + 239, _says("APPROVE")).startswith("NO_VERDICT")
    assert _at(task, 1275 + 240, _says("APPROVE")) == "APPROVE"            # whatever the cause was, never stuck for ever


def test_nothing_is_read_while_nobody_is_due(task):
    def down(packet):
        raise RuntimeError("x")
    reads = []
    for _ in range(2):
        merge_review.obtain(task, 7, HEAD, "", lambda n, h: reads.append(1) or ("c" * 40, DIFF), {"claude": down, "codex": down}, NOW)
    assert reads == [1]


def test_an_ask_the_host_died_in_is_not_repeated_however_long_after(task):
    def die(packet):
        raise SystemExit
    with pytest.raises(SystemExit):
        _at(task, 0, die)
    for minutes in (1, 5, 60 * 24 * 30):
        assert "a rejection may be" in _at(task, minutes, _says("APPROVE"))
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"


def test_the_wait_is_bounded_however_often_it_was_asked():
    assert merge_review._wait(10 ** 6) == merge_review.LONGEST_WAIT


# --- founder decision 2026-12-25: Codex's quota is used up, another Claude run reviews in its place ----------------------
FB = merge_review.FALLBACK


def _codex(state, says=None):
    """Codex with a scripted answer to the short question; shown a change, it answers `says`."""
    says = says or _says("APPROVE")

    def ask(packet):
        return says(packet)
    ask.ready = state if callable(state) else lambda: state
    return ask


def _fail(exc):
    def ask(packet):
        raise exc
    return ask


def _with_fallback(task, codex, second, now=NOW, claude=None, head=HEAD):
    return merge_review.obtain(task, 7, head, "CI green", lambda n, h: ("c" * 40, DIFF),
                               {"claude": claude or _says("APPROVE"), "codex": codex, FB: second}, now)


def test_a_used_up_codex_quota_is_answered_by_another_claude_run_under_its_own_name(task):
    from app import main_watch
    shown = []
    out = _with_fallback(task, _codex("QUOTA_EXHAUSTED", _says("APPROVE", shown)), _says("APPROVE"))
    assert out == {"claude": "APPROVE", "codex": "SKIPPED (its subscription quota was used up)", FB: "APPROVE"} and shown == []
    assert merge_authority.read_review(task.key, HEAD, "codex") is None
    assert merge_authority.read_review(task.key, HEAD, FB)["instead_of"] == "codex"
    assert merge_review.denial(task, 7, HEAD) is None and merge_review.interrupted(HEAD) == []
    assert [(r["provider"], r.get("instead_of"), r["verdict"]) for r in main_watch.merge_view(task, 7, HEAD)["reviews"]] == [
        ("claude", None, "APPROVE"), (FB, "codex", "APPROVE")]
    assert _with_fallback(task, _codex("AVAILABLE", _says("REJECT", shown)), _says("REJECT", shown)) == out and shown == []   # recorded: nobody is asked again


def test_when_codex_cannot_answer_for_another_reason_nobody_is_shown_the_change(task):
    shown = []
    def broken():
        raise TimeoutError
    for i, state in enumerate(("RATE_LIMITED", "AUTH_REQUIRED", "BROKEN", "NO_ANSWER", "INVALID", broken)):
        out = _with_fallback(task, _codex(state, _says("APPROVE", shown)), _says("APPROVE", shown), NOW + timedelta(days=i))
        assert out["codex"].startswith("NO_VERDICT (it cannot answer now")
    # The short question waits longer each time, too.
    assert "asked 6 times" in _with_fallback(task, _codex("AVAILABLE", _says("APPROVE", shown)), _says("APPROVE", shown), NOW + timedelta(days=5, minutes=30))["codex"]
    assert shown == [] and merge_review.denial(task, 7, HEAD) == "merge_review_missing"
    assert _with_fallback(task, _codex("AVAILABLE"), _says("REJECT"), NOW + timedelta(days=9))["codex"] == "APPROVE"
    assert merge_review.denial(task, 7, HEAD) is None


def test_once_codex_was_shown_a_head_nobody_takes_its_place(task):
    """Whatever came back, and under whichever task: it may have been a rejection."""
    from app import stage_c_runner
    second = []
    answers = (_fail(RuntimeError("codex: QUOTA_EXHAUSTED: x")), _fail(stage_c_runner.AnswerLost("x")), lambda p: {"verdict": "APPROVE", "fingerprint": "0" * 64}, _says("REJECT"))
    for i, answer in enumerate(answers):
        head, other = f"{i}" * 40, SimpleNamespace(**{**vars(task), "key": f"TASK-009{i}"})
        assert _with_fallback(task, _codex("AVAILABLE", answer), _says("APPROVE", second), head=head)["codex"] != "APPROVE"
        for t in (task, other):
            _with_fallback(t, _codex("QUOTA_EXHAUSTED"), _says("APPROVE", second), NOW + timedelta(days=1), head=head)
            assert merge_review.denial(t, 7, head) is not None
    assert second == []


@pytest.mark.parametrize("lost", [False, True])                    # each with its own ledger: the first would refuse the second
def test_a_head_claude_just_rejected_or_lost_is_not_sent_to_the_second_run(task, lost):
    from app import stage_c_runner
    second, probed = [], []
    claude = _fail(stage_c_runner.AnswerLost("x")) if lost else _says("REJECT")
    _with_fallback(task, _codex(lambda: probed.append(1) or "QUOTA_EXHAUSTED"), _says("APPROVE", second), claude=claude)
    assert probed and second == []
    assert merge_review.interrupted(HEAD) == ([(task.key, "claude")] if lost else [])
    assert merge_review.denial(task, 7, HEAD) == ("merge_review_missing" if lost else "merge_review_rejected")


def test_the_second_run_stands_in_for_nobody_but_codex_and_hides_no_rejection(task):
    out = _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("APPROVE"), claude=_fail(RuntimeError("claude: QUOTA_EXHAUSTED: x")))
    assert out["claude"].startswith("NO_VERDICT") and merge_review.denial(task, 7, HEAD) == "merge_review_missing"
    _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("APPROVE"), NOW + timedelta(days=1))
    assert merge_review.denial(task, 7, HEAD) is None
    merge_authority.write_review("TASK-0098", HEAD, "codex", {"verdict": "REJECT"})
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"


def test_a_rejection_or_lost_answer_of_the_second_run_is_final_for_the_head(task):
    from app import stage_c_runner
    assert _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("REJECT"))[FB] == "REJECT"
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected"
    out = merge_review.obtain(task, 8, "f" * 40, "", lambda n, h: ("c" * 40, DIFF + "+another change\n"),
                              {"claude": _says("APPROVE"), "codex": _codex("QUOTA_EXHAUSTED"), FB: _fail(stage_c_runner.AnswerLost("x"))}, NOW)
    assert out["codex"].startswith(f"NOT_ASKED (the answer of {FB}") and merge_review.interrupted("f" * 40) == [(task.key, FB)]


def test_a_second_run_without_a_verdict_waits_before_anybody_is_asked_again(task):
    shown = []
    assert f"in its place, {FB}: NO_VERDICT" in _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _fail(RuntimeError("x")))["codex"]
    assert _with_fallback(task, _codex("AVAILABLE", _says("APPROVE", shown)), _says("APPROVE", shown), NOW + timedelta(minutes=1))["codex"].startswith("NO_VERDICT") and shown == []
    assert _with_fallback(task, _codex("AVAILABLE"), _says("REJECT"), NOW + timedelta(minutes=6)) == {"claude": "APPROVE", "codex": "APPROVE"}
    assert merge_review.denial(task, 7, HEAD) is None


def test_a_record_that_does_not_say_whose_place_it_takes_authorizes_nothing(task):
    _obtain(task, _says("APPROVE"), lambda p: None)
    merge_authority.write_review(task.key, HEAD, FB, merge_authority.read_review(task.key, HEAD, "claude"))
    assert merge_review.denial(task, 7, HEAD) == "merge_authority_unavailable"


def test_the_short_question_never_contains_the_change_and_only_a_real_answer_counts():
    from app import providers, stage_c_runner
    H, seen = providers.Health, []

    def answer(**r):
        def run(prompt, schema, **kw):
            seen.append(prompt)
            return providers.ProviderResult("codex", **r)
        return stage_c_runner.provider_reviewer(SimpleNamespace(run=run)).ready()
    assert answer(health=H.AVAILABLE, output={"ok": True}) == "AVAILABLE"
    assert answer(health=H.AVAILABLE, output={"ok": False}) == answer(health=H.AVAILABLE, error="timeout") == "NO_ANSWER"
    assert answer(health=H.QUOTA_EXHAUSTED) == "QUOTA_EXHAUSTED" and answer(health=H.QUOTA_EXHAUSTED, output={"ok": True}) == "INVALID"
    assert set(seen) == {providers.PROBE}


@pytest.mark.parametrize("answer", ["reject", "lost", "open", "approve", "quota"])
def test_a_change_or_pr_codex_was_asked_about_never_gets_the_second_run(task, monkeypatch, answer):
    """An amended commit, another task or another PR does not wash off a rejection that exists or was lost."""
    from app import stage_c_runner
    first, second = "1" * 40, []
    says = {"reject": _says("REJECT"), "lost": _fail(stage_c_runner.AnswerLost("x")), "open": _fail(KeyboardInterrupt()), "approve": _says("APPROVE"),
            "quota": _fail(RuntimeError("codex: QUOTA_EXHAUSTED: x"))}[answer]
    try:
        _with_fallback(task, _codex("AVAILABLE", says), _says("APPROVE", second), head=first)
    except KeyboardInterrupt:                                    # the host died in the ask
        pass
    other = SimpleNamespace(**{**vars(task), "key": "TASK-0096"})
    # Another commit and base change blob ids and line numbers, not the change.
    moved = DIFF.replace("@@ -1", "@@ -9").replace("index 1", "index 2")
    edited = DIFF + "+one more line\n"
    for i, (who, number, diff, refused) in enumerate(((task, 7, DIFF, True), (task, 7, edited, True), (other, 8, moved, True), (other, 8, DIFF, True), (other, 7, edited, True),
                                                      (other, 8, edited, False))):       # the last one is the limit THREAT_MODEL.md names
        out = merge_review.obtain(who, number, f"{i + 2}" * 40, "", lambda n, h: ("c" * 40, diff), {"claude": _says("APPROVE"), "codex": _codex("QUOTA_EXHAUSTED"), FB: _says("APPROVE", second)}, NOW)
        assert (second == []) is refused and (FB not in out) is refused, (i, out)
        if number == 7 and diff == edited and answer != "approve":       # the same change is refused before anybody is asked
            assert "nobody takes its place" in out["codex"]
    # Codex itself still reviews a new commit of that PR.
    assert merge_review.obtain(task, 7, "9" * 40, "", lambda n, h: ("c" * 40, edited), {"claude": _says("APPROVE"), "codex": _codex("AVAILABLE")}, NOW)["codex"] == "APPROVE"


def test_the_digest_is_of_the_change_and_not_of_where_it_sits():
    a = "diff --git a/x b/x\nindex 1111111..2222222 100644\n--- a/x\n+++ b/x\n@@ -1,2 +1,3 @@ def f\n a\n+b\n"
    assert merge_review.digest(a) == merge_review.digest(a.replace("1111111..2222222", "3333333..4444444").replace("-1,2 +1,3", "-90,2 +91,3"))
    assert merge_review.digest(a) != merge_review.digest(a.replace("+b", "+c")) and merge_review.digest(a) != merge_review.digest(a.replace("a/x", "a/y"))


def test_a_rejection_of_the_same_change_by_anyone_stops_the_second_run(task):
    second = []
    _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("REJECT"), head="1" * 40)
    out = _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("APPROVE", second), head="2" * 40)
    assert second == [] and out["codex"].startswith("NOT_ASKED (the same change was rejected")


@pytest.mark.parametrize("record, shown", [({"n": 1, "last": NOW.isoformat(), "open": False}, True), ({"n": 1, "last": NOW.isoformat(), "pr": 9, "diff": "0" * 64}, False)])
def test_an_older_ask_that_names_no_pr_counts_as_one_about_this_change(task, record, shown):
    merge_authority.write_try("TASK-0095", "5" * 40, {"asks": {"codex": record}})
    second = []
    _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("APPROVE", second))
    assert (second == []) is shown


@pytest.mark.parametrize("names, shown", [({"pr": 7, "diff": "0" * 64}, True), ({"pr": 9, "diff": "0" * 64}, False), ({"pr": 9}, True), ({"diff": "0" * 64}, True)])
def test_a_verdict_of_codex_counts_by_its_pr_and_change_and_when_it_names_none(task, names, shown):
    merge_authority.write_review("TASK-0095", "5" * 40, "codex", {"verdict": "APPROVE", **names})
    second = []
    _with_fallback(task, _codex("QUOTA_EXHAUSTED"), _says("APPROVE", second))
    assert (second == []) is shown


def test_a_pause_asks_not_even_the_short_question(task):
    asked, paused = [], []

    def claude(packet):
        paused.append(True)                                      # the founder pauses during the first review
        return _says("APPROVE")(packet)
    out = merge_review.obtain(task, 7, HEAD, "", lambda n, h: ("c" * 40, DIFF),
                              {"claude": claude, "codex": _codex(lambda: asked.append(1) or "QUOTA_EXHAUSTED"), FB: _says("APPROVE")}, NOW, lambda: bool(paused))
    assert asked == [] and out["codex"] == "NOT_ASKED (agents are paused)"
