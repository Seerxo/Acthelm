"""Blockers B, C, D: main and the merge history as the merge host records them, out of the worker's reach."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import desk, main_guard, main_watch, merge_authority, stage_c_merge_executor as ex

BOT, NOW = "acthelm-stagec-merge[bot]", datetime(2026, 12, 22, tzinfo=timezone.utc)
sha = lambda n: f"{n:040x}"                                                                  # noqa: E731


class GitHub:
    """main (newest first) and its PRs: {number: {merge, by, head, state}}."""

    def __init__(self, chain, prs):
        self.chain, self.prs = chain, prs

    def __call__(self, path):
        if "/commits?" in path:
            return [{"sha": s, "parents": [{"sha": p}] if p else []} for s, p in zip(self.chain, self.chain[1:] + [None])]
        if "/commits/" in path:
            c = path.split("/commits/")[1].split("/")[0]
            return [{"number": n, "merge_commit_sha": c, "merged_at": "t"} for n, p in self.prs.items() if p.get("merge") == c]
        n = int(path.rsplit("/", 1)[1])
        p = self.prs[n]
        return {"number": n, "merged": bool(p.get("merge")), "state": p.get("state", "closed"), "head": {"sha": p["head"]},
                "merged_by": {"login": p.get("by")}, "merge_commit_sha": p.get("merge"), "merged_at": "t"}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path))
    main_watch.run(GitHub([sha(1)], {}), BOT, NOW)                                           # the baseline
    return tmp_path


def _titles(now=NOW):
    return [i["title"] for i in main_watch.attention(now)]


def test_recorded_app_merge_is_authorized(ledger):
    merge_authority.record_call(7, sha(70))
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": BOT, "head": sha(70)}})
    assert main_watch.run(gh, BOT, NOW)["problems"] == 0 and _titles() == []
    assert merge_authority.read_state()["merges"][f"7.{sha(70)}"] == {
        "state": "MERGED", "commit": sha(2), "by": BOT, "at": "t"}


@pytest.mark.parametrize("call, by", [(None, BOT), ((7, sha(71)), BOT), ((8, sha(70)), BOT), ((7, sha(70)), "intruder")],
                         ids=["no-call", "other-head", "other-pr", "other-login"])
def test_any_other_merge_is_shown(ledger, call, by):
    if call:
        merge_authority.record_call(*call)
    prs = {7: {"merge": sha(2), "by": by, "head": sha(70)}, 8: {"head": sha(70)}}
    assert main_watch.run(GitHub([sha(2), sha(1)], prs), BOT, NOW)["problems"] == 1
    assert "main changed outside an authorized merge" in _titles()
    main_watch.run(GitHub([sha(2), sha(1)], prs), BOT, NOW)
    assert "main changed outside an authorized merge" in _titles()                           # it stays shown


def test_a_call_github_does_not_show_is_shown(ledger):
    merge_authority.record_call(7, sha(70))
    assert "not read yet" in main_watch.attention(NOW)[0]["why"]
    main_watch.run(GitHub([sha(1)], {7: {"head": sha(70), "state": "open"}}), BOT, NOW)
    assert "OPEN" in main_watch.attention(NOW)[0]["why"]
    main_watch.run(GitHub([sha(1)], {7: {"head": sha(70)}}), BOT, NOW)
    assert _titles() == []


def test_a_check_that_stopped_or_fails_is_shown(ledger):
    assert _titles() == [] and _titles(NOW + timedelta(hours=1)) == ["main is not being checked"]

    def down(path):
        raise RuntimeError("502")
    later = NOW + timedelta(hours=1)
    assert main_watch.run(down, BOT, later) == {"error": "RuntimeError"}
    assert "RuntimeError" in main_watch.attention(later)[0]["why"]
    assert merge_authority.read_state()["head"] == sha(1)                                    # not moved past the unchecked


def test_without_a_ledger_nothing_or_a_warning(monkeypatch, tmp_path):
    for unset in ("", "/dev/null"):
        monkeypatch.setenv(merge_authority.DIR_ENV, unset)
        assert main_watch.attention(NOW) == []
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "lost"))
    assert _titles() == ["The merge authority records cannot be read"]


def test_the_desk_reads_it_without_the_database(ledger, monkeypatch):
    monkeypatch.setattr(ex, "attention", lambda db: [])                                      # every row erased
    items = desk._merge_attention(None)
    assert [i["title"] for i in items] == ["main is not being checked"]                      # NOW is long past
    shown = desk.needs_you([], [], [], {}, None, False, NOW, merge_attention=items)
    assert [i["target"] for i in shown if i["title"] == "main is not being checked"] == [{"page": "health", "key": None}]


def test_the_worker_guard_still_accepts_only_the_founder():
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": BOT, "head": sha(70)}})
    assert "not the founder" in main_guard.check(gh, sha(1))[1][0]


def test_watch_pass_reads_with_a_revoked_read_token(ledger):
    revoked, gh = [], GitHub([sha(1)], {})

    def run(cmd, **kw):
        return SimpleNamespace(returncode=0, stdout=json.dumps(gh("/" + cmd[-1])))
    out = ex.watch_pass(now=NOW, mint_fn=lambda: ("ghs_read", NOW, BOT), revoke_fn=lambda t: revoked.append(t), run=run)
    assert out == {"head": sha(1), "problems": 0} and revoked == ["ghs_read"]
    no_token = ex.stage_c_merge_app.AppAuthError("not configured")

    def refuse():
        raise no_token
    assert ex.watch_pass(now=NOW, mint_fn=refuse)["error"] == "RuntimeError" and merge_authority.read_state()["error"]


def test_the_founder_acknowledges_one_commit(ledger):
    gh = GitHub([sha(3 << 120), sha(2 << 120), sha(1)], {})
    main_watch.run(gh, BOT, NOW)
    kinds = [i["kind"] for i in main_watch.attention(NOW)]
    assert kinds == [f"main_change {sha(2 << 120)[:12]}", f"main_change {sha(3 << 120)[:12]}"]
    merge_authority.acknowledge(sha(2 << 120)[:12])
    assert [i["kind"] for i in main_watch.attention(NOW)] == kinds[1:]
