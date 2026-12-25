"""The merge ledger's own rules. Each test fails without the rule it names; the two users are in
tests/test_merge_ledger_ownership.py, the records' content in tests/test_merge_review.py and tests/test_main_watch.py."""
import os

import pytest

from app import merge_authority as ledger

TASK, G, OTHER_G, HEAD = "TASK-0070", "a" * 64, "b" * 64, "c" * 40


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    (tmp_path / "host").mkdir()
    monkeypatch.setenv(ledger.DIR_ENV, str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("records,spent,why", [
    ((), False, "merge_grant_not_issued"),
    (("issued",), False, None),
    (("issued",), True, "merge_grant_consumed"),                      # the pass that spent it must find its own record
    (("issued", "spent"), False, "merge_grant_consumed"),
    (("issued", "spent"), True, None),
    (("issued", "void"), False, "merge_grant_revoked"),
    (("issued", "spent", "void"), True, "merge_grant_revoked"),       # withdrawn after the spend: the last check stops
    (("issued", "spent", "called"), True, "merge_grant_consumed")])
def test_what_each_record_denies(records, spent, why):
    for kind in records:
        ledger.record_issued(TASK, G) if kind == "issued" else ledger.record(TASK, G, kind)
    assert ledger.denial(TASK, G, 7, HEAD, spent=spent) == why
    assert ledger.denial(TASK, OTHER_G, 7, HEAD) == ("merge_grant_consumed" if "called" in records else "merge_grant_not_issued")


def test_a_pr_and_head_already_called_are_denied_under_every_task():
    ledger.record_issued("TASK-0071", G)
    ledger.record_call(7, HEAD)
    assert ledger.denial("TASK-0071", G, 7, HEAD) == "merge_grant_consumed"
    assert ledger.denial("TASK-0071", G, 8, HEAD) is None and ledger.denial("TASK-0071", G, 7, "d" * 40) is None


def test_a_grant_only_the_merge_host_calls_issued_is_not(home):
    (home / f"host/{TASK}.{G}.issued").touch()
    assert ledger.denial(TASK, G, 7, HEAD) == "merge_grant_not_issued"


def test_without_the_directory_everything_is_denied(monkeypatch, home):
    monkeypatch.setenv(ledger.DIR_ENV, str(home / "none"))
    assert ledger.denial(TASK, G, 7, HEAD) == "merge_authority_unavailable"
    with pytest.raises(ledger.Unavailable):
        ledger.record_issued(TASK, G)


def test_only_one_holds_the_lock():
    with ledger.lock():
        with pytest.raises(ledger.Unavailable, match="locked"):
            with ledger.lock(wait=0.1):
                pass
    with ledger.lock(wait=0.1):
        pass


def test_an_existing_record_is_not_opened_or_changed(home):
    """O_EXCL: what already has the name, a link included, stays as it is."""
    target = home / "elsewhere"
    (home / f"{TASK}.{G}.void").symlink_to(target)
    ledger._create(f"{TASK}.{G}.void", ledger._NAME)
    assert not target.exists()
    path = home / f"{TASK}.{G}.issued"
    path.write_text("x")
    path.chmod(0o400)
    ledger.record_issued(TASK, G)
    assert path.read_text() == "x"


def test_a_withdrawal_needs_no_lock_first_and_misses_no_later_grant(monkeypatch):
    """Both halves of withdraw_unused: the first is on record while a merge host still holds the lock, the second also ends a
    grant issued in between."""
    ledger.record_issued(TASK, G)
    real, before = ledger.lock, []

    def lock(*a):
        before.append((G, "void") in ledger.records(TASK))
        ledger.record_issued(TASK, OTHER_G)
        return real(*a)
    monkeypatch.setattr(ledger, "lock", lock)
    assert ledger.withdraw_unused() == 2 and before == [True]
    assert {ledger.denial(TASK, g, 7, HEAD) for g in (G, OTHER_G)} == {"merge_grant_revoked"}


def test_a_withdrawal_ends_every_grant_of_its_task_only():
    for task, g in ((TASK, G), (TASK, OTHER_G), ("TASK-0071", G)):
        ledger.record_issued(task, g)
    assert ledger.withdraw(TASK) is True and ledger.withdraw(TASK) is False
    assert ledger.denial(TASK, G, 7, HEAD) == ledger.denial(TASK, OTHER_G, 7, HEAD) == "merge_grant_revoked"
    assert ledger.denial("TASK-0071", G, 7, HEAD) is None


def test_a_called_grant_is_kept_as_called_not_as_withdrawn(home):
    """The API's own copy: a merge host that removed its record could not make the call unhappen."""
    ledger.record_issued(TASK, G)
    ledger.record(TASK, G, "called")
    assert ledger.withdraw_unused() == 0
    (home / f"host/{TASK}.{G}.called").unlink()
    assert ledger.denial(TASK, G, 7, HEAD) == "merge_grant_consumed" and (G, "void") not in ledger.records(TASK)


def test_a_record_too_large_to_read_back_is_not_written(home):
    with pytest.raises(ledger.Unavailable, match="too large"):
        ledger.write_review(TASK, HEAD, "codex", {"findings": "x" * ledger.MAX_REVIEW})
    assert os.listdir(home / "host") == []
    ledger.write_state({"x": "x" * ledger.MAX_REVIEW})                # main.state has a limit of its own, written and read
    assert len(ledger.read_state()["x"]) == ledger.MAX_REVIEW
    with pytest.raises(ledger.Unavailable, match="too large"):
        ledger.write_state({"x": "x" * ledger.MAX_STATE})


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
def test_a_number_that_is_no_json_makes_the_record_unreadable(home, number):
    (home / "host/main.state").write_text('{"found": %s}' % number)
    with pytest.raises(ledger.Unavailable, match="main.state cannot be read"):       # says which one
        ledger.read_state()


def test_a_record_is_on_the_disk_with_its_name_before_the_write_returns(home, monkeypatch):
    import stat
    real, synced = os.fsync, []

    def fsync(fd):
        synced.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real(fd)
    monkeypatch.setattr(os, "fsync", fsync)
    ledger.write_state({"x": 1})
    ledger.write_review(TASK, HEAD, "codex", {"x": 1})
    assert synced == ["file", "directory"] * 2
    synced.clear()
    ledger.record_call(7, HEAD)                                       # an empty file: its name is all it says
    assert synced == ["directory"]


@pytest.mark.parametrize("name", [
    f"TASK-\u0661.{HEAD}.claude.review", f"TASK-\u0661.{HEAD}.review-try", f"pr-\u0661.{HEAD}.called", f"pr-\u0661.{HEAD}.closed-1.seen",
    f"pr-1.{HEAD}.closed-\u0661.seen", f"main.{HEAD}.\u0661.acknowledged", f"main.{HEAD}.{HEAD}.\u0661.baseline"])
def test_no_record_name_has_other_digits(name):
    ascii_name = name.replace("\u0661", "1")
    forms = (ledger._NAME, ledger._REVIEW, ledger._TRY, ledger._CALL, ledger._SEEN, ledger._ACK, ledger._BASELINE)
    assert any(f.fullmatch(ascii_name) for f in forms) and not any(f.fullmatch(name) for f in forms)
