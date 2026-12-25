"""Blockers B, C, D: main and the merge history as the merge host records them, out of the worker's reach."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import desk, main_guard, main_watch, merge_authority, stage_c_merge_reader as reader, stage_c_merge_view

BOT, NOW = "acthelm-stagec-merge[bot]", datetime(2026, 12, 22, tzinfo=timezone.utc)
sha = lambda n: f"{n:040x}"                                                                  # noqa: E731
us = lambda t: int(t.timestamp() * 1_000_000)                                                # noqa: E731
AT = us(NOW)


class GitHub:
    """main (newest first) and its PRs: {number: {merge, by, head, state}}."""

    def __init__(self, chain, prs):
        self.chain, self.prs = chain, prs

    def __call__(self, path):
        if "/commits?" in path:
            page = int(path.partition("&page=")[2] or 1)
            rows = [{"sha": s, "parents": [{"sha": p}] if p else []} for s, p in zip(self.chain, self.chain[1:] + [None])]
            return rows[(page - 1) * main_guard.MAX_WALK:page * main_guard.MAX_WALK]
        if "/commits/" in path:
            c = path.split("/commits/")[1].split("/")[0]
            return [{"number": n, "merge_commit_sha": c, "merged_at": "t", "base": {"ref": p.get("base", "main")}} for n, p in self.prs.items() if p.get("merge") == c]
        n = int(path.rsplit("/", 1)[1])
        p = self.prs[n]
        return {"number": n, "merged": bool(p.get("merge")), "state": p.get("state", "closed"), "head": {"sha": p["head"]},
                "base": {"ref": p.get("base", "main")},
                "closed_at": p.get("closed_at"), "merged_by": {"login": p.get("by")}, "merge_commit_sha": p.get("merge"), "merged_at": "t"}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(main_watch.main_guard, "PR_SHOWN_AFTER", 0)


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path))
    (tmp_path / "host").mkdir()
    main_watch.run(GitHub([sha(1)], {}), BOT, NOW)                                           # the baseline
    return tmp_path


def _titles(now=NOW):
    return [i["title"] for i in main_watch.attention(now)]


def test_recorded_app_merge_is_authorized(ledger):
    merge_authority.record_call(7, sha(70))
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": BOT, "head": sha(70)}})
    assert main_watch.run(gh, BOT, NOW)["problems"] == 0 and _titles() == []
    assert merge_authority.read_state()["merges"][f"7.{sha(70)}"] == {
        "state": "MERGED", "commit": sha(2), "by": BOT, "at": "t", "found": AT}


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


def test_a_closed_pr_stays_shown_until_the_founder_has_seen_it(ledger):
    """Closed is not settled: the PR can be reopened and the request may still complete. The ledger alone must say so."""
    merge_authority.record_call(7, sha(70))
    closed, opened = {7: {"head": sha(70)}}, {7: {"head": sha(70), "state": "open"}}
    with pytest.raises(ValueError):
        main_watch.accept_outcome(7, sha(70), "closed", AT)                                       # not read yet
    main_watch.run(GitHub([sha(1)], opened), BOT, NOW)
    with pytest.raises(ValueError):
        main_watch.accept_outcome(7, sha(70), "closed", AT)
    main_watch.run(GitHub([sha(1)], closed), BOT, NOW)
    assert [i["kind"] for i in main_watch.attention(NOW)] == [f"main_call 7 {sha(70)} closed {AT}"]
    for other in ((8, sha(70), "closed", AT), (7, sha(71), "closed", AT), (7, sha(70), "late", AT), (7, sha(70), "closed", AT + 1)):
        with pytest.raises(ValueError):
            main_watch.accept_outcome(*other)
    main_watch.accept_outcome(7, sha(70), "closed", AT)
    assert _titles() == [] and merge_authority.calls() == {(7, sha(70))} and merge_authority.acknowledged() == set()
    main_watch.run(GitHub([sha(1)], opened), BOT, NOW)
    assert "OPEN" in main_watch.attention(NOW)[0]["why"]                                      # reopened: shown again
    merge = sha(2 << 120)
    main_watch.run(GitHub([merge, sha(1)], {7: {"merge": merge, "by": BOT, "head": sha(70)}}), BOT, NOW)
    item = main_watch.attention(NOW)[0]
    assert "merged late" in item["title"] and item["kind"] == f"main_call 7 {sha(70)} late {AT}"
    main_watch.accept_outcome(7, sha(70), "late", AT)
    assert _titles() == []


@pytest.mark.parametrize("before", ["open", "closed"])
@pytest.mark.parametrize("by", [BOT, "semihbugrasezer"], ids=["app", "founder"])
def test_a_late_merge_is_shown_whatever_the_founder_did_before(ledger, before, by):
    """The founder may have withdrawn the grant and nothing else; the database may no longer hold the attempt. A merge the
    founder made is no late call."""
    merge_authority.record_call(7, sha(70))
    main_watch.run(GitHub([sha(1)], {7: {"head": sha(70), "state": before}}), BOT, NOW)
    merge = sha(2 << 120)
    gh = GitHub([merge, sha(1)], {7: {"merge": merge, "by": by, "head": sha(70)}})
    for _ in range(2):                                                                       # and it stays shown
        assert main_watch.run(gh, BOT, NOW)["problems"] == 0
        assert _titles() == (["PR #7 was merged late"] if by == BOT else [])
    if by == BOT:
        main_watch.accept_outcome(7, sha(70), "late", AT)
    assert _titles() == []


def test_seeing_a_closed_pr_hides_no_push_of_its_head(ledger):
    head = sha(70 << 120)
    merge_authority.record_call(7, head)
    main_watch.run(GitHub([sha(1)], {7: {"head": head}}), BOT, NOW)
    main_watch.accept_outcome(7, head, "closed", AT)
    main_watch.run(GitHub([head, sha(1)], {7: {"head": head}}), BOT, NOW)
    assert _titles() == ["main changed outside an authorized merge"]


def test_a_check_that_stopped_or_fails_is_shown(ledger):
    assert _titles() == [] and _titles(NOW + timedelta(hours=1)) == ["The merge host is not checking main"]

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


@pytest.mark.parametrize("body", ['{"problems": 5}', '{"merges": [1]}', '{"problems": [{}]}', '{"unlinked": 3}'],
                         ids=["number", "list", "empty-problem", "number-head"])
def test_a_malformed_record_is_a_warning_and_hides_no_other(ledger, body):
    merge_authority.record_call(7, sha(70))
    merge_authority.write_token("f" * 16, {"task": "TASK-0001", "kind": "merge token", "why": "x",
                                           "expires_at": (NOW + timedelta(hours=1)).isoformat()})
    (ledger / "host/main.state").write_text(body)
    titles = _titles()
    assert "The merge authority records cannot be read" in titles and "TASK-0001: merge token may be unrevoked" in titles


def test_a_merge_host_that_was_never_started_is_a_warning(tmp_path, monkeypatch):
    """The state right after the release that brings the ledger: said, but not as an alarm. One that stopped is an alarm."""
    (tmp_path / "ledger/host").mkdir(parents=True, mode=0o700)
    (tmp_path / "ledger").chmod(0o700)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "ledger"))
    (item,) = main_watch.attention(NOW)
    assert item["title"] == "The merge host is not checking main" and "Expected until" in item["action"]
    assert [i["level"] for i in desk.needs_you([], [], [], {}, None, False, NOW, merge_attention=[item])
            if i["title"] == item["title"]] == ["warning"]
    merge_authority.write_state({"head": "a" * 40, "checked_at": (NOW - timedelta(hours=2)).isoformat()})
    assert main_watch.attention(NOW)[0]["level"] == "critical"


def test_the_desk_reads_it_without_the_database(ledger, monkeypatch):
    monkeypatch.setattr(stage_c_merge_view, "attention", lambda db: [])                                      # every row erased
    items = desk._merge_attention(None)
    assert [i["title"] for i in items] == ["The merge host is not checking main"]                      # NOW is long past
    shown = desk.needs_you([], [], [], {}, None, False, NOW, merge_attention=items)
    assert [i["target"] for i in shown if i["title"] == "The merge host is not checking main"] == [{"page": "approvals", "key": None}]


def test_the_worker_guard_still_accepts_only_the_founder():
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": BOT, "head": sha(70)}})
    assert "not the founder" in main_guard.check(gh, sha(1))[1][0]


def test_watch_pass_reads_with_a_revoked_read_token(ledger):
    revoked, gh = [], GitHub([sha(1)], {})

    def run(cmd, **kw):
        return SimpleNamespace(returncode=0, stdout=json.dumps(gh("/" + cmd[-1])))
    out = reader.watch_pass(now=NOW, mint_fn=lambda: ("ghs_read", NOW, BOT), revoke_fn=lambda t: revoked.append(t), run=run)
    assert out == {"head": sha(1), "problems": 0} and revoked == ["ghs_read"]
    no_token = reader.stage_c_merge_app.AppAuthError("not configured")

    def refuse():
        raise no_token
    assert reader.watch_pass(now=NOW, mint_fn=refuse)["error"] == "RuntimeError" and merge_authority.read_state()["error"]


def test_the_founder_acknowledges_one_commit(ledger):
    gh = GitHub([sha(3 << 120), sha(2 << 120), sha(1)], {})
    main_watch.run(gh, BOT, NOW)
    kinds = [i["kind"] for i in main_watch.attention(NOW)]
    assert kinds == [f"main_change {sha(2 << 120)} {AT}", f"main_change {sha(3 << 120)} {AT}"]
    main_watch.acknowledge(sha(2 << 120), AT)
    assert [i["kind"] for i in main_watch.attention(NOW)] == kinds[1:]


def test_only_a_shown_commit_can_be_acknowledged_and_only_that_one(ledger):
    """An acknowledgement made before the finding, or for a commit that shares its first characters, silences nothing."""
    seen, later = "ab" * 6 + "0" * 28, "ab" * 6 + "1" * 28
    for early in (seen, later, seen[:12]):
        with pytest.raises(ValueError):
            main_watch.acknowledge(early, AT)
    main_watch.run(GitHub([seen, sha(1)], {}), BOT, NOW)
    main_watch.acknowledge(seen, AT)
    with pytest.raises(ValueError):
        main_watch.acknowledge(seen, AT)                                                         # already put away
    with pytest.raises(ValueError):
        main_watch.acknowledge(later, AT)
    assert _titles() == [] and merge_authority.acknowledged() == {(seen, AT)}
    main_watch.run(GitHub([later, seen, sha(1)], {}), BOT, NOW)
    assert [i["kind"] for i in main_watch.attention(NOW)] == [f"main_change {later} {AT}"]


@pytest.mark.parametrize("checked_between", [True, False])
def test_a_commit_taken_off_main_and_pushed_again_is_shown_again(ledger, checked_between):
    """An acknowledgement answers one finding: not the same commit on main a second time."""
    bad, t = sha(9 << 120), [NOW + timedelta(minutes=10 * n) for n in range(5)]
    main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[0])
    main_watch.acknowledge(bad, us(t[0]))
    main_watch.run(GitHub([sha(1)], {}), BOT, t[1])                                          # the founder reset main
    main_watch.accept(bad, sha(1), us(t[1]))
    if checked_between:
        assert main_watch.run(GitHub([sha(1)], {}), BOT, t[2])["problems"] == 0
    assert _titles(t[2]) == []
    main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[3])
    assert [i["kind"] for i in main_watch.attention(t[3])] == [f"main_change {bad} {us(t[3])}"]
    main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[4])                                     # found once, not on every pass
    assert len(_titles(t[4])) == 1


@pytest.mark.parametrize("by", [BOT, "semihbugrasezer"])
def test_a_removed_merge_pushed_again_is_shown(ledger, by):
    """A merge excuses its commit on main once: not after the founder took it off main."""
    merge_authority.record_call(7, sha(70))
    on, off = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": by, "head": sha(70)}}), GitHub([sha(1)], {
        7: {"merge": sha(2), "by": by, "head": sha(70)}})
    t = [NOW + timedelta(minutes=10 * n) for n in range(4)]
    assert main_watch.run(on, BOT, t[0])["problems"] == 0
    main_watch.run(off, BOT, t[1])
    main_watch.accept(sha(2), sha(1), us(t[1]))
    assert main_watch.run(off, BOT, t[2])["problems"] == 0 and _titles(t[2]) == []
    assert main_watch.run(on, BOT, t[3])["problems"] == 1
    assert [i["kind"] for i in main_watch.attention(t[3])] == [f"main_change {sha(2)} {us(t[3])}"]


@pytest.mark.parametrize("between", [[], [sha(33), sha(32)]], ids=["not-accepted", "accepted-then-rewritten"])
def test_a_removed_commit_put_back_before_the_rewrite_is_settled_is_shown(ledger, between):
    bad, t = sha(9 << 120), [NOW + timedelta(minutes=10 * n) for n in range(5)]
    main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[0])
    main_watch.acknowledge(bad, us(t[0]))
    main_watch.run(GitHub([sha(1)], {}), BOT, t[1])
    if between:
        main_watch.accept(bad, sha(1), us(t[1]))
        assert main_watch.run(GitHub(between, {}), BOT, t[2]) == {"error": "Unlinked"}
    assert main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[3])["problems"] == 1
    assert [i["kind"] for i in main_watch.attention(t[3])] == [f"main_change {bad} {us(t[3])}"]
    main_watch.acknowledge(bad, us(t[3]))
    assert main_watch.run(GitHub([bad, sha(1)], {}), BOT, t[4])["problems"] == 0 and _titles(t[4]) == []


def test_an_answer_does_not_survive_another_rewrite(ledger):
    """Accepted, rewritten to something else before the next check, and back: asked again."""
    t = [NOW + timedelta(minutes=10 * n) for n in range(4)]
    for n, head in ((1, sha(12)), (2, sha(22)), (3, sha(12))):
        assert main_watch.run(GitHub([head], {}), BOT, t[n]) == {"error": "Unlinked"}
        assert [i["kind"] for i in main_watch.attention(t[n])] == [f"main_baseline {sha(1)} {head} {us(t[n])}"]
        if n == 1:
            main_watch.accept(sha(1), head, us(t[1]))


def test_the_same_rewrite_made_again_is_asked_again(ledger):
    long, short = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": "semihbugrasezer", "head": sha(70)}}), GitHub([sha(1)], {})
    t = [NOW + timedelta(minutes=10 * n) for n in range(6)]
    main_watch.run(long, BOT, t[0])
    main_watch.run(short, BOT, t[1])
    main_watch.accept(sha(2), sha(1), us(t[1]))
    main_watch.run(short, BOT, t[2])
    main_watch.run(long, BOT, t[3])                                                          # put back, and reviewed
    main_watch.acknowledge(sha(2), us(t[3]))
    for at in t[4:]:                                                                         # rewritten the same way again
        assert main_watch.run(short, BOT, at) == {"error": "Unlinked"}
        assert [i["kind"] for i in main_watch.attention(at)] == [f"main_baseline {sha(2)} {sha(1)} {us(t[4])}"]


def test_a_pr_closed_a_second_time_is_shown_a_second_time(ledger):
    merge_authority.record_call(7, sha(70))
    closed, t = GitHub([sha(1)], {7: {"head": sha(70)}}), [NOW + timedelta(minutes=10 * n) for n in range(4)]
    main_watch.run(closed, BOT, t[0])
    main_watch.accept_outcome(7, sha(70), "closed", us(t[0]))
    main_watch.run(closed, BOT, t[1])
    assert _titles(t[1]) == []                                                               # the same closing
    main_watch.run(GitHub([sha(1)], {7: {"head": sha(70), "state": "open"}}), BOT, t[2])
    main_watch.run(closed, BOT, t[3])
    assert [i["kind"] for i in main_watch.attention(t[3])] == [f"main_call 7 {sha(70)} closed {us(t[3])}"]
    later = NOW + timedelta(minutes=40)                                                      # reopened and closed in between
    main_watch.run(GitHub([sha(1)], {7: {"head": sha(70), "closed_at": "later"}}), BOT, later)
    assert [i["kind"] for i in main_watch.attention(later)] == [f"main_call 7 {sha(70)} closed {us(later)}"]


def test_a_long_move_of_main_is_followed_page_by_page(ledger):
    chain = [sha(n) for n in range(180, 0, -1)]
    assert main_watch.run(GitHub(chain, {}), BOT, NOW)["problems"] == 179
    assert merge_authority.read_state()["head"] == sha(180)


def test_the_founder_accepts_a_rewritten_main(ledger):
    new, prs = [sha(12), sha(11), sha(10)], {}
    assert main_watch.run(GitHub(new, prs), BOT, NOW) == {"error": "Unlinked"}
    item = main_watch.attention(NOW)[0]
    assert item["kind"] == f"main_baseline {sha(1)} {sha(12)} {AT}" and merge_authority.read_state()["head"] == sha(1)

    def down(path):
        raise RuntimeError("502")
    main_watch.run(down, BOT, NOW)
    assert main_watch.attention(NOW)[0]["kind"] == item["kind"]                              # a GitHub error does not hide it
    for other in ((sha(1), sha(11), AT), (sha(2), sha(12), AT), (sha(1), sha(12), AT + 1)):
        with pytest.raises(ValueError):
            main_watch.accept(*other)
    main_watch.accept(sha(1), sha(12), AT)
    assert _titles() == []
    moved = GitHub([sha(13), *new], prs)                                                     # moved again meanwhile
    assert main_watch.run(moved, BOT, NOW)["problems"] == 1                                  # judged after the accepted head
    assert merge_authority.read_state()["head"] == sha(13) and _titles() == ["main changed outside an authorized merge"]
    main_watch.run(GitHub([sha(22), sha(21)], prs), BOT, NOW)                                # another rewrite asks again
    assert any(i["kind"].startswith("main_baseline") for i in main_watch.attention(NOW))


def test_a_call_recorded_while_main_is_read_is_no_false_alarm(ledger):
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": BOT, "head": sha(70)}})

    def racing(path):
        merge_authority.record_call(7, sha(70))
        return gh(path)
    assert main_watch.run(racing, BOT, NOW)["problems"] == 0


def test_a_merge_into_another_base_is_shown_until_acknowledged(ledger):
    merge_authority.record_call(7, sha(70))
    main_watch.run(GitHub([sha(1)], {7: {"merge": sha(5 << 120), "by": BOT, "head": sha(70), "base": "other"}}), BOT, NOW)
    item = main_watch.attention(NOW)[0]
    assert "another branch" in item["title"] and item["kind"] == f"main_call 7 {sha(70)} other_base {AT}"
    main_watch.accept_outcome(7, sha(70), "other_base", AT)
    assert _titles() == []
    prs = {7: {"merge": sha(5 << 120), "by": BOT, "head": sha(70), "base": "other"}}
    main_watch.run(GitHub([sha(5 << 120), sha(1)], prs), BOT, NOW)                            # pushed to main afterwards
    assert _titles() == ["main changed outside an authorized merge"]


def test_a_pr_merged_at_another_head_settles_the_call(ledger):
    merge_authority.record_call(7, sha(70))
    gh = GitHub([sha(2), sha(1)], {7: {"merge": sha(2), "by": "semihbugrasezer", "head": sha(71)}})
    main_watch.run(gh, BOT, NOW)
    assert merge_authority.read_state()["merges"][f"7.{sha(70)}"]["state"] == "MERGED_OTHER_HEAD" and _titles() == []


def test_unacknowledged_changes_are_never_dropped(ledger, monkeypatch):
    monkeypatch.setattr(main_watch, "KEEP", 2)
    chain = [sha(n << 120) for n in (4, 3, 2)] + [sha(1)]
    assert main_watch.run(GitHub(chain, {}), BOT, NOW) == {"error": "Degraded"}
    main_watch.run(GitHub(chain[1:], {}), BOT, NOW)
    main_watch.acknowledge(chain[2], AT)
    assert main_watch.run(GitHub(chain, {}), BOT, NOW)["problems"] == 1                      # room again: the check goes on
    assert [p["commit"] for p in merge_authority.read_state()["problems"]] == [chain[1], chain[0]]


def test_a_time_ahead_of_this_clock_is_not_fresh(ledger):
    """A wrong or forged time must not keep a stopped check quiet for ever."""
    def shown(at):
        merge_authority.write_state({**merge_authority.read_state(), "checked_at": at})
        merge_authority.write_state({"at": NOW.isoformat(), "enabled": True}, merge_authority.HOST_STATE)
        merge_authority.write_state({"at": at}, merge_authority.REVIEWS_STATE)
        return _titles()
    assert shown((NOW + timedelta(minutes=4)).isoformat()) == []
    late = ["The merge host is not checking main", "The merge host's reviews have stopped"]
    assert shown((NOW + timedelta(minutes=6)).isoformat()) == late and shown("2126-01-01T00:00:00+00:00") == late


def test_a_state_too_large_to_write_is_a_failed_check(ledger, monkeypatch):
    monkeypatch.setattr(merge_authority, "MAX_STATE", 600)
    merge_authority.record_call(7, sha(70))
    prs = {n: {"merge": sha(2), "by": "b" * 300, "head": sha(70)} for n in (7,)}
    before = merge_authority.read_state()
    assert main_watch.run(GitHub([sha(2), sha(1)], prs), BOT, NOW + timedelta(hours=1)) == {"error": "Unavailable"}
    after = merge_authority.read_state()
    assert after["error"] == "Unavailable" and (after["head"], after["checked_at"]) == (before["head"], before["checked_at"])
    assert "The merge host is not checking main" in _titles(NOW + timedelta(hours=1))


def test_thousands_of_merges_fit_the_state():
    entry = {"state": "MERGED", "commit": sha(2), "by": BOT, "at": "2026-12-22T00:00:00Z", "found": AT}
    size = len(json.dumps({f"{n}.{sha(n)}": entry for n in range(10_000)}))
    assert size < merge_authority.MAX_STATE and merge_authority.MAX_STATE > merge_authority.MAX_REVIEW


def test_a_database_error_never_ends_a_loop(ledger, monkeypatch):
    """Nor does it lose an unrevoked token: that is in the ledger, not the database."""
    from app import stage_c_merge_host as host
    passes = []

    def watch(on_unrevoked):
        on_unrevoked("2126-12-22T00:00:00+00:00", "HTTP 500", True)
        return {}

    def down():
        raise RuntimeError("database down")

    def sleep(seconds):
        passes.append(1)
        if len(passes) % 2 == 0:
            raise KeyboardInterrupt
    monkeypatch.setattr(reader, "watch_pass", watch)
    monkeypatch.setattr(host, "SessionLocal", down)
    monkeypatch.setattr(host.time, "sleep", sleep)
    monkeypatch.setattr(host.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(host, "bound_lock_waits", lambda engine: None)
    for loop in (host._watch, host._reviews, host.main):
        with pytest.raises(KeyboardInterrupt):
            loop()
    assert len(passes) == 6 and "merge host: read-only token may be unrevoked" in _titles()


def test_the_merge_hosts_main_loop_runs_the_executors_tick(monkeypatch):
    import contextlib

    from app import stage_c_merge_host as host
    ticks = []

    def sleep(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(host, "SessionLocal", lambda: contextlib.nullcontext("session"))
    monkeypatch.setattr(host.stage_c_merge_executor, "tick", lambda db: ticks.append(db) or [])
    monkeypatch.setattr(host.time, "sleep", sleep)
    monkeypatch.setattr(host.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr(host, "bound_lock_waits", lambda engine: None)
    with pytest.raises(KeyboardInterrupt):
        host.main()
    assert ticks == ["session"]


def test_reviews_stopped(ledger):
    from datetime import timedelta
    main_watch.run(GitHub([sha(1)], {}), BOT, NOW)

    def shown(host, minutes):
        merge_authority.write_state({"at": NOW.isoformat(), **host}, merge_authority.HOST_STATE)
        if minutes is not None:
            merge_authority.write_state({"at": (NOW - timedelta(minutes=minutes)).isoformat()}, merge_authority.REVIEWS_STATE)
        return _titles()
    stopped = ["The merge host's reviews have stopped"]
    assert shown({"enabled": True}, None) == stopped and shown({"enabled": True}, 31) == stopped
    assert shown({"enabled": True}, 25) == []                                       # a pass of two slow reviewers
    assert shown({"enabled": False}, 31) == shown({"enabled": True, "paused": True}, 31) == []
