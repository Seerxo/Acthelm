"""The kernel separates the API (root) from the merge host (uid 10004) in the merge authority ledger, with both real users."""
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

from app import merge_authority as ledger

ROOT, HOST = Path(__file__).resolve().parents[1], 10004
LIVE, GONE, FAKE, HEAD = "a" * 64, "b" * 64, "c" * 64, "d" * 40


def test_the_directory_is_provisioned_as_tested_here():
    assert "`sudo install -d -o root -g 10004 -m 1770 /var/lib/acthelm-merge-authority`" in (
        ROOT / "docs/runbooks/stage-c-merge-app.md").read_text()
    assert f'user: "{HOST}:{HOST}"' in (ROOT / "docker-compose.yml").read_text()
    step = (ROOT / ".github/workflows/python-tests.yml").read_text().split("Real merge ledger, API as root", 1)[1]
    assert re.search(r'SEERXO_REAL_LEDGER=1 .*tests/test_merge_ledger_ownership\.py', step)


def test_api_records_count_only_when_the_directory_owner_made_them(tmp_path, monkeypatch):
    monkeypatch.setenv(ledger.DIR_ENV, str(tmp_path))
    ledger.record("TASK-0001", LIVE, "issued")
    ledger.record("TASK-0001", LIVE, "spent")
    ledger.acknowledge(HEAD, 1)
    ledger.accept_outcome(7, HEAD, "closed", 1)
    ledger.accept_baseline(HEAD, HEAD, 1)
    assert ledger.acknowledged() and ledger.seen_outcomes() and ledger.baselines()
    monkeypatch.setattr(ledger, "_owner", lambda name, fd: os.geteuid() + 1)
    assert ledger.records("TASK-0001") == {(LIVE, "spent")}
    assert not (ledger.acknowledged() or ledger.seen_outcomes() or ledger.baselines())


def test_a_directory_others_could_empty_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv(ledger.DIR_ENV, str(tmp_path))
    for mode, ok in ((0o700, True), (0o1770, True), (0o770, False), (0o707, False)):
        tmp_path.chmod(mode)
        if ok:
            ledger.record("TASK-0001", LIVE, "issued")
        else:
            with pytest.raises(ledger.Unavailable):
                ledger.records("TASK-0001")
    tmp_path.chmod(0o700)
    monkeypatch.setattr(ledger.os, "geteuid", lambda real=os.geteuid(): real + 1)            # someone else's directory
    if os.stat(tmp_path).st_uid != 0:
        with pytest.raises(ledger.Unavailable):
            ledger.records("TASK-0001")


def test_the_api_takes_over_a_record_another_user_put_there(tmp_path, monkeypatch):
    monkeypatch.setenv(ledger.DIR_ENV, str(tmp_path))
    ledger.record("TASK-0001", LIVE, "issued")
    ledger.record("TASK-0001", LIVE, "void")
    file = tmp_path / f"TASK-0001.{LIVE}.void"
    before = tmp_path / "before"
    before.hardlink_to(file)
    ledger.withdraw("TASK-0001")
    assert file.samefile(before)                                      # its own stays as it is
    real = ledger._owner
    monkeypatch.setattr(ledger, "_owner", lambda name, fd: real(name, fd) + name.endswith((".void", ".called")))
    for again in (lambda: ledger.withdraw("TASK-0001"), ledger.withdraw_unused):
        again()
        assert not file.samefile(before)
        before.unlink()
        before.hardlink_to(file)
    assert [n for n in os.listdir(tmp_path) if n.startswith(".tmp")] == []


def _as_merge_host(act) -> None:
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            os.setgroups([])
            os.setgid(HOST)
            os.setuid(HOST)
            act()
            code = 0
        except BaseException as exc:  # noqa: BLE001 - reported through the exit code
            print(f"merge host: {type(exc).__name__}: {exc}", flush=True)
        os._exit(code)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


@pytest.fixture
def real(monkeypatch):
    if os.environ.get("SEERXO_REAL_LEDGER") != "1":
        pytest.skip("needs root to act as both users: its own CI step (SEERXO_REAL_LEDGER=1)")
    assert os.geteuid() == 0
    path = tempfile.mkdtemp(dir="/tmp")
    os.chown(path, 0, HOST)
    os.chmod(path, 0o1770)
    monkeypatch.setenv(ledger.DIR_ENV, path)
    yield path
    shutil.rmtree(path)


@pytest.mark.parametrize("withdraw", [lambda: ledger.withdraw("TASK-0001"), ledger.withdraw_unused], ids=["revoke", "api-start"])
@pytest.mark.parametrize("kind", ["void", "called"])
def test_the_merge_host_cannot_undo_a_withdrawal_it_foresaw(real, withdraw, kind):
    """It puts the record there first, the API withdraws, it removes its own file: the grant stays unusable."""
    ledger.record("TASK-0001", LIVE, "issued")
    _as_merge_host(lambda: ledger.record("TASK-0001", LIVE, kind))
    withdraw()

    def undo():
        for name in os.listdir(real):
            try:
                os.unlink(f"{real}/{name}")
            except PermissionError:
                pass
        ledger.record("TASK-0001", LIVE, "spent")
        assert ledger.denial("TASK-0001", LIVE, 7, HEAD, spent=True) in ("merge_grant_revoked", "merge_grant_consumed")
    _as_merge_host(undo)
    assert ledger.denial("TASK-0001", LIVE, 7, HEAD, spent=True) is not None


def test_the_founders_answer_replaces_a_file_the_merge_host_put_there(real):
    _as_merge_host(lambda: ledger.acknowledge(HEAD, 1))
    assert ledger.acknowledged() == set()
    ledger.acknowledge(HEAD, 1)
    assert ledger.acknowledged() == {(HEAD, 1)}


def test_the_merge_host_cannot_touch_the_apis_records(real):
    path = real
    ledger.record("TASK-0001", LIVE, "issued")
    ledger.record("TASK-0001", GONE, "issued")
    ledger.record("TASK-0001", GONE, "void")
    ledger.acknowledge(HEAD, 1)
    api = sorted(os.listdir(path))

    def host():
        assert ledger.records("TASK-0001") == {(LIVE, "issued"), (GONE, "issued"), (GONE, "void")}
        for name in api:                                          # neither removed, moved away, replaced nor written
            for attack in (lambda: os.unlink(f"{path}/{name}"), lambda: os.rename(f"{path}/{name}", f"{path}/x"),
                           lambda: os.rename(_own(path), f"{path}/{name}"), lambda: open(f"{path}/{name}", "w")):
                with pytest.raises(PermissionError):
                    attack()
        for attack in (lambda: os.chmod(path, 0o777), lambda: os.rename(path, path + ".x")):
            with pytest.raises(PermissionError):
                attack()
        with ledger.lock(wait=1):                                 # and its own work goes on
            ledger.record("TASK-0001", LIVE, "spent")
            ledger.record("TASK-0001", GONE, "void")              # already there: stays the API's
            ledger.record_call(7, HEAD)
        ledger.write_state({"head": "1"})
        ledger.write_state({"head": "2"})
        ledger.write_token("f" * 16, {"task": "TASK-0001"})
        ledger.drop_token("f" * 16)
        ledger.record("TASK-0001", FAKE, "issued")                # forged: only names, not root's
        ledger.acknowledge(HEAD, 2)
    _as_merge_host(host)
    assert set(api) <= set(os.listdir(path)) and ledger.read_state() == {"head": "2"} and ledger.tokens() == {}
    assert ledger.records("TASK-0001") == {(LIVE, "issued"), (LIVE, "spent"), (GONE, "issued"), (GONE, "void")}
    assert ledger.calls() == {(7, HEAD)} and ledger.acknowledged() == {(HEAD, 1)}
    ledger.record("TASK-0001", LIVE, "void")                      # the API can still withdraw
    assert ledger.withdraw("TASK-0001") is False


def _own(path: str) -> str:
    own = f"{path}/own"
    with open(own, "w"):
        return own
