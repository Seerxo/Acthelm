"""B5 interim detective control: main may only move through PRs merged by the founder; anything else alerts, and
an unrunnable check reports DEGRADED instead of passing silently."""
from urllib.parse import parse_qs

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import main_guard, models, notify


def sha(n: int) -> str:
    return f"{n:040x}"


class GitHub:
    """Fake read-only GitHub: a first-parent main history plus PR records."""

    def __init__(self, chain, prs, fail=None, base="main"):
        self.base = base
        self.chain, self.prs, self.fail, self.calls = chain, prs, fail, []   # chain: newest first

    def __call__(self, path):
        self.calls.append(path)
        if self.fail and self.fail in path:
            raise RuntimeError("GitHub 502")
        if path.startswith(f"/repos/{main_guard.REPOSITORY}/commits?"):
            query = parse_qs(path.split("?")[1])
            size, page = int(query["per_page"][0]), int(query.get("page", ["1"])[0])
            return [{"sha": s, "parents": [{"sha": p}] if p else []}
                    for s, p in zip(self.chain, self.chain[1:] + [None])][(page - 1) * size:page * size]
        if path.endswith("/pulls") and "/commits/" in path:
            c = path.split("/commits/")[1].split("/")[0]
            return [{"number": n, "merge_commit_sha": c, "merged_at": "2026-10-19T00:00:00Z", "base": {"ref": self.base}}
                    for n, (m, _) in self.prs.items() if m == c]
        n = int(path.rsplit("/", 1)[1])
        return {"number": n, "merged_by": {"login": self.prs[n][1]} if self.prs[n][1] else None}


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    seen = []
    monkeypatch.setattr(main_guard.time, "sleep", seen.append)
    return seen


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    sent = []
    monkeypatch.setattr(notify.notifier, "dispatch", lambda db, ev: sent.append(ev.event_type) or (True, None))
    with Session(engine) as s:
        s.sent = sent
        yield s


def events(db):
    return [(e.event_type, e.payload["message"]) for e in db.scalars(select(models.Event).order_by(models.Event.id))]


def test_first_run_records_a_baseline_and_judges_nothing(db):
    out = main_guard.run(db, GitHub([sha(2), sha(1)], {}))
    assert out == {"status": "OK", "head": sha(2), "problems": []} and events(db) == []
    assert db.get(models.ControlState, main_guard.CHECKPOINT).value == {"head": sha(2)}


def test_founder_merged_prs_pass_and_advance_the_checkpoint(db):
    main_guard.run(db, GitHub([sha(1)], {}))
    gh = GitHub([sha(3), sha(2), sha(1)], {10: (sha(2), "semihbugrasezer"), 11: (sha(3), "semihbugrasezer")})
    out = main_guard.run(db, gh)
    assert out["status"] == "OK" and out["head"] == sha(3) and events(db) == [] and db.sent == []


@pytest.mark.parametrize("prs, why", [
    ({}, "direct push"),                                            # no PR at all
    ({10: (sha(2), "seerxo-agent")}, "merged by seerxo-agent"),     # the agent merged its own PR
    ({10: (sha(2), None)}, "merged by unknown"),                    # no merged_by recorded
])
def test_anything_but_a_founder_merge_alerts_critically(db, prs, why):
    main_guard.run(db, GitHub([sha(1)], {}))
    out = main_guard.run(db, GitHub([sha(2), sha(1)], prs))
    assert out["status"] == "ALERT"
    (kind, message), = events(db)
    assert kind == "MAIN_UNEXPECTED_CHANGE" and why in message and sha(2)[:12] in message
    assert db.sent == ["MAIN_UNEXPECTED_CHANGE"]
    assert notify.notifier.category(db.scalars(select(models.Event)).one()) == "critical"   # reaches Telegram


def test_a_merge_into_another_branch_does_not_excuse_a_push_to_main(db):
    main_guard.run(db, GitHub([sha(1)], {}))
    out = main_guard.run(db, GitHub([sha(2), sha(1)], {10: (sha(2), "semihbugrasezer")}, base="side"))
    assert out["status"] == "ALERT" and "direct push" in out["problems"][0]


def test_a_merge_whose_pr_is_shown_a_moment_later_is_no_push(db, monkeypatch):
    main_guard.run(db, GitHub([sha(1)], {}))
    gh = GitHub([sha(2), sha(1)], {})
    monkeypatch.setattr(main_guard.time, "sleep", lambda s: gh.prs.update({10: (sha(2), "semihbugrasezer")}))
    assert main_guard.run(db, gh)["status"] == "OK" and events(db) == []


def test_many_pushes_wait_once(db, waits):
    main_guard.run(db, GitHub([sha(1)], {}))
    assert len(main_guard.run(db, GitHub([sha(3), sha(2), sha(1)], {}))["problems"]) == 2
    assert waits == [main_guard.PR_SHOWN_AFTER]


def test_one_bad_commit_among_good_ones_is_named(db):
    main_guard.run(db, GitHub([sha(1)], {}))
    gh = GitHub([sha(4), sha(3), sha(2), sha(1)], {10: (sha(2), "semihbugrasezer"), 12: (sha(4), "semihbugrasezer")})
    out = main_guard.run(db, gh)
    assert out["status"] == "ALERT" and len(out["problems"]) == 1 and out["problems"][0].startswith(sha(3) + ":")


@pytest.mark.parametrize("gh", [
    GitHub([sha(9), sha(8)], {}),                                   # previous head no longer on main (rewritten)
    GitHub([sha(2), sha(1)], {}, fail="/commits/"),                 # GitHub error while checking
    GitHub([], {}),                                                 # empty answer
])
def test_an_unrunnable_check_is_degraded_never_a_silent_pass(db, gh):
    main_guard.run(db, GitHub([sha(1)], {}))
    out = main_guard.run(db, gh)
    assert out["status"] == "DEGRADED"
    assert [k for k, _ in events(db)] == ["MAIN_GUARD_DEGRADED"]
    assert db.get(models.ControlState, main_guard.CHECKPOINT).value == {"head": sha(1)}    # not advanced
    assert notify.notifier.category(db.scalars(select(models.Event)).one()) == "action_required"


def test_a_long_message_says_that_it_was_cut(db):
    main_guard.run(db, GitHub([sha(1)], {}))
    main_guard.run(db, GitHub([sha(n) for n in range(31, 0, -1)], {}))     # 30 pushes
    (_, message), = events(db)
    shown, note = message.split(" ... (")
    whole = main_guard.APP_MERGE + "; ".join(f"{sha(n)}: on main without a pull request merged into it (direct push)" for n in range(2, 32))
    assert whole.startswith(shown) and note == f"{len(whole) - len(shown)} more characters not shown)"
    assert main_guard.MAX_DETAIL - 60 < len(message) <= main_guard.MAX_DETAIL
    main_guard._record(db, "MAIN_GUARD_DEGRADED", main_guard.enums.Severity.MEDIUM, "t", "x" * main_guard.MAX_DETAIL)
    assert events(db)[1][1] == "x" * main_guard.MAX_DETAIL                 # nothing is cut that fits


def test_it_only_reads_github():
    import inspect
    src = inspect.getsource(main_guard)
    assert ".post(" not in src and ".put(" not in src and ".patch(" not in src and ".delete(" not in src


def test_a_previous_head_on_an_older_page_is_found(db):
    chain = [sha(n) for n in range(121, 0, -1)]                      # 120 new commits: three pages of 50
    main_guard.run(db, GitHub([sha(1)], {}))
    prs = {n: (sha(n), "semihbugrasezer") for n in range(2, 122)}
    gh = GitHub(chain, prs)
    assert main_guard.run(db, gh) == {"status": "OK", "head": sha(121), "problems": []}
    first, *older = [call for call in gh.calls if "commits?" in call]
    assert "sha=main&" in first and len(older) == 2
    assert all(f"sha={sha(121)}&" in call for call in older)         # main may move meanwhile: the same history is read on


def test_a_previous_head_beyond_the_last_page_is_degraded_and_names_the_reason(db):
    main_guard.run(db, GitHub([sha(1)], {}))
    out = main_guard.run(db, GitHub([sha(n) for n in range(main_guard.MAX_WALK * main_guard.MAX_PAGES + 2, 0, -1)], {}))
    assert out["status"] == "DEGRADED" and "too many commits" in events(db)[0][1]
    assert sha(1) in events(db)[0][1]                                # the full id
    assert events(db)[0][1].startswith("Degraded: ")                 # the alert's name since before Unlinked existed
    assert db.get(models.ControlState, main_guard.CHECKPOINT).value == {"head": sha(1)}


def test_the_schedule_is_unconditional():
    import pathlib
    line, = [x for x in (pathlib.Path(__file__).parents[1] / "scripts/company-os.cron").read_text().splitlines()
             if "app.main_guard" in x and not x.startswith("#")]
    assert line.split("root", 1)[1].split(">>")[0].strip() == "docker exec company-worker python -m app.main_guard"


def test_a_merge_by_the_app_always_alerts(db):
    """Whatever the database says: a worker can write any row, so none excuses a merge the founder did not make."""
    head = sha(77)
    db.add(models.ControlState(key="stage-c-merge-grant:TASK-1", updated_by="t", value={
        "consumed_at": "2026-12-23T00:00:00Z", "pr_number": 10,
        "attempt": {"state": "MERGED", "head": head, "merger_login": "acthelm-stagec-merge[bot]"}}))
    db.commit()
    main_guard.run(db, GitHub([sha(1)], {}))
    assert main_guard.run(db, GitHub([sha(2), sha(1)], {10: (sha(2), "acthelm-stagec-merge[bot]")}))["status"] == "ALERT"
    (_, message), = events(db)
    assert "merged by acthelm-stagec-merge[bot]" in message and "expected only if you just authorized it" in message
    assert db.sent == ["MAIN_UNEXPECTED_CHANGE"]


def test_an_app_merge_does_not_use_up_the_alert(db, monkeypatch):
    """Through the real notifier: a Desk merge, another one and then a direct push are three messages, each head once."""
    class Telegram:
        configured, sent = True, 0

        def send(self, text):
            Telegram.sent += 1
    monkeypatch.setattr(main_guard, "notifier", notify.NotificationService(Telegram()))
    bot = "acthelm-stagec-merge[bot]"
    chain, prs = [sha(1)], {10: (sha(2), bot), 11: (sha(3), bot)}
    main_guard.run(db, GitHub(chain, {}))
    for n, new in enumerate((sha(2), sha(3), sha(4)), start=1):
        chain = [new, *chain]
        for _ in range(2):                                          # the second run finds nothing new
            main_guard.run(db, GitHub(chain, prs))
        assert Telegram.sent == n
