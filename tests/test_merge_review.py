"""Activation blocker A: the merge host's own review, kept where the worker cannot write."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import merge_authority, merge_review

HEAD, NOW = "a" * 40, datetime(2026, 12, 22, tzinfo=timezone.utc)
DIFF = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"


@pytest.fixture
def task(tmp_path, monkeypatch):
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path))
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
                                                          "contract": merge_review.contract(other)})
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
    assert _obtain(task, down, wrong) == {"claude": "NO_VERDICT (RuntimeError)", "codex": "NO_VERDICT (invalid)"}
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"
    _obtain(task, _says("APPROVE"), _says("APPROVE"))
    assert merge_review.denial(task, 7, HEAD) is None


def test_any_rejection_counts(task):
    """A rejection that repeats the fingerprint wrongly is kept, under our fingerprint; an approval does not replace it."""
    from app import main_watch
    cut = lambda p: {"verdict": "REJECT", "fingerprint": p["fingerprint"][:9], "findings": ["unsafe"]}      # noqa: E731
    assert _obtain(task, cut, _says("APPROVE"))["claude"] == "REJECT"
    assert _obtain(task, _says("APPROVE"), _says("APPROVE"))["claude"] == "REJECT"
    r = merge_authority.read_review(task.key, HEAD, "claude")
    assert merge_review.denial(task, 7, HEAD) == "merge_review_rejected" and len(r["fingerprint"]) == 64 and r["findings"] == ["unsafe"]
    # The commit is amended: the new head is judged anew, and the panel still shows what the earlier one was rejected for.
    view = main_watch.merge_view(task, 7, "b" * 40)
    assert view["denial"] == "merge_review_missing"
    assert [(x["head"], x["verdict"], x["findings"]) for x in view["rejected_elsewhere"]] == [(HEAD, "REJECT", ["unsafe"])]
    assert main_watch.merge_view(task, 8, "b" * 40)["rejected_elsewhere"] == []


@pytest.mark.parametrize("diff", ["", "Binary files a/x and b/x differ\n", "x" * (merge_review.MAX_DIFF + 1),
                                  "+    a = 2\r    print('x')\n", "\u20ac" * (merge_review.MAX_REQUEST // 7)],
                         ids=["empty", "binary", "large", "bare-cr", "encoded"])
def test_what_a_reviewer_cannot_see_is_never_approved(task, diff):
    assert all(v.startswith("UNREVIEWABLE (") for v in _obtain(task, _says("APPROVE"), _says("APPROVE"), diff).values())
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"


def test_a_damaged_or_missing_ledger_denies(task, tmp_path, monkeypatch):
    (tmp_path / f"{task.key}.{HEAD}.claude.review").write_text("{")
    assert merge_review.denial(task, 7, HEAD) == "merge_authority_unavailable"
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "none"))
    assert merge_review.denial(task, 7, HEAD) == "merge_authority_unavailable"


def test_both_verdicts_name_one_base(task):
    body = {"pr": 7, "head": HEAD, "contract": merge_review.contract(task), "verdict": "APPROVE"}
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


def test_a_reviewer_without_a_usable_verdict_is_asked_three_times(task):
    asked = []
    def timeout(packet):
        asked.append(1)
        raise RuntimeError("timeout after 300s")
    for _ in range(6):
        out = _obtain(task, _says("APPROVE"), timeout)
    assert len(asked) == merge_review.MAX_ASKS == 3 and out["codex"].startswith("UNREVIEWABLE (asked 3 times")
    assert merge_review.denial(task, 7, HEAD) == "merge_review_missing"                # and never mergeable without it
    reads = []
    merge_review.obtain(task, 7, HEAD, "", lambda n, h: reads.append(1), {}, NOW)
    assert reads == []                                                                 # nothing is read for it either


def test_a_reviewer_that_could_not_run_is_asked_until_it_can(task):
    from app import stage_c_runner
    def no_quota(packet):
        raise stage_c_runner.ReviewerNotRun("codex: QUOTA_EXHAUSTED")
    for _ in range(5):
        assert "could not run" in _obtain(task, _says("APPROVE"), no_quota)["codex"]
    assert _obtain(task, _says("APPROVE"), _says("APPROVE"))["codex"] == "APPROVE"


def test_an_ask_the_host_died_in_counts(task):
    def die(packet):
        raise SystemExit
    for _ in range(3):
        with pytest.raises(SystemExit):
            _obtain(task, _says("APPROVE"), die)
    assert "asked 3 times" in _obtain(task, _says("APPROVE"), _says("APPROVE"))["codex"]


@pytest.mark.parametrize("health, counts", [("AVAILABLE", True), ("QUOTA_EXHAUSTED", False), ("RATE_LIMITED", False),
                                            ("AUTH_REQUIRED", False), ("BROKEN", False)])
def test_only_a_provider_that_ran_counts_as_asked(health, counts):
    from app import providers, stage_c_runner
    provider = SimpleNamespace(run=lambda *a, **k: providers.ProviderResult("codex", providers.Health(health), error="x"))
    with pytest.raises(RuntimeError) as e:
        stage_c_runner.provider_reviewer(provider)({"diff": ""})
    assert isinstance(e.value, stage_c_runner.ReviewerNotRun) is not counts
