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


@pytest.fixture
def one_user(tmp_path, monkeypatch):
    (tmp_path / "host").mkdir()
    monkeypatch.setenv(ledger.DIR_ENV, str(tmp_path))
    return tmp_path


def test_the_directories_are_provisioned_as_tested_here():
    runbook = (ROOT / "docs/runbooks/stage-c-merge-app.md").read_text()
    assert "`sudo install -d -o root -g 10004 -m 0750 /var/lib/acthelm-merge-authority`" in runbook
    assert "`sudo install -d -o 10004 -g 10004 -m 0700 /var/lib/acthelm-merge-authority/host`" in runbook
    assert f'user: "{HOST}:{HOST}"' in (ROOT / "docker-compose.yml").read_text()
    step = (ROOT / ".github/workflows/python-tests.yml").read_text().split("Real merge ledger, API as root", 1)[1]
    assert re.search(r'SEERXO_REAL_LEDGER=1 .*tests/test_merge_ledger_ownership\.py', step)


def test_the_apis_records_count_only_in_the_apis_directory(one_user):
    ledger.record_issued("TASK-0001", LIVE)
    ledger.record("TASK-0001", LIVE, "spent")
    names = (f"main.{HEAD}.1.acknowledged", f"pr-7.{HEAD}.closed-1.seen", f"main.{HEAD}.{HEAD}.1.baseline", f"TASK-0001.{FAKE}.issued")
    for name in names:
        (one_user / "host" / name).touch()
    assert ledger.records("TASK-0001") == {(LIVE, "issued"), (LIVE, "spent")}
    assert not (ledger.acknowledged() or ledger.seen_outcomes() or ledger.baselines())
    for name in names:
        (one_user / name).touch()
    assert (FAKE, "issued") in ledger.records("TASK-0001")
    assert ledger.acknowledged() and ledger.seen_outcomes() and ledger.baselines()


def test_a_directory_others_could_write_is_refused(one_user, monkeypatch):
    for mode, ok in ((0o700, True), (0o750, True), (0o770, False), (0o1770, False), (0o702, False)):
        one_user.chmod(mode)
        for use in (lambda: ledger.records("TASK-0001"), lambda: ledger.record_issued("TASK-0001", LIVE), ledger.read_state):
            if ok:
                use()
            else:
                with pytest.raises(ledger.Unavailable):
                    use()
    one_user.chmod(0o700)
    monkeypatch.setattr(ledger.os, "geteuid", lambda real=os.geteuid(): real + 1)            # someone else's directory
    if os.stat(one_user).st_uid != 0:
        with pytest.raises(ledger.Unavailable):
            ledger.records("TASK-0001")


@pytest.mark.parametrize("kind", ["directory", "fifo", "fifo-with-writer", "link"])
def test_what_is_no_regular_file_is_refused_and_costs_no_descriptor(one_user, kind):
    """The merge host owns host/. Leaked descriptors would end with an API that can no longer record a withdrawal."""
    path, writer = one_user / "host/main.state", None
    if kind == "directory":
        path.mkdir()
    elif kind == "link":
        path.symlink_to(one_user / "elsewhere")
    else:
        os.mkfifo(path)
        writer = os.open(path, os.O_RDWR) if kind == "fifo-with-writer" else None
    before = len(os.listdir("/dev/fd"))
    for _ in range(20):
        with pytest.raises(ledger.Unavailable):
            ledger.read_state()
    assert len(os.listdir("/dev/fd")) == before
    if writer is not None:
        os.close(writer)


def test_only_ascii_digits_name_a_record(one_user):
    for key in ("TASK-\u0661", "TASK-\uff11"):
        with pytest.raises(ledger.Unavailable):
            ledger.record(key, LIVE, "issued")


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
    os.chmod(path, 0o750)
    os.mkdir(f"{path}/host", 0o700)
    os.chown(f"{path}/host", HOST, HOST)
    monkeypatch.setenv(ledger.DIR_ENV, path)
    yield path
    shutil.rmtree(path)


@pytest.mark.parametrize("withdraw", [lambda: ledger.withdraw("TASK-0001"), ledger.withdraw_unused], ids=["revoke", "api-start"])
@pytest.mark.parametrize("make", ["void", "called", "directory"])
def test_the_merge_host_cannot_prevent_or_undo_a_withdrawal(real, withdraw, make):
    """Whatever it put there first and removes afterwards, the grant stays unusable; nor is another task's grant spared."""
    ledger.record_issued("TASK-0001", LIVE)
    ledger.record_issued("TASK-0002", GONE)

    def foresee():
        if make == "directory":
            os.makedirs(f"{real}/host/TASK-0001.{LIVE}.void/x")
        else:
            ledger.record("TASK-0001", LIVE, make)
    _as_merge_host(foresee)
    withdraw()

    def undo():
        shutil.rmtree(f"{real}/host", ignore_errors=True)             # all it can remove: what is inside
        assert os.listdir(f"{real}/host") == []
        ledger.record("TASK-0001", LIVE, "spent")
        ledger.record("TASK-0002", GONE, "spent")
    _as_merge_host(undo)
    assert ledger.denial("TASK-0001", LIVE, 7, HEAD, spent=True) in ("merge_grant_revoked", "merge_grant_consumed")
    if withdraw is ledger.withdraw_unused:
        assert ledger.denial("TASK-0002", GONE, 8, HEAD, spent=True) == "merge_grant_revoked"


def test_the_merge_host_cannot_touch_the_apis_records(real):
    ledger.record_issued("TASK-0001", LIVE)
    ledger.record_issued("TASK-0001", GONE)
    ledger.withdraw("TASK-0001")
    ledger.record_issued("TASK-0001", FAKE)
    ledger.acknowledge(HEAD, 1)
    api = sorted(n for n in os.listdir(real) if n != "host")
    before = ledger.records("TASK-0001")

    def host():
        assert ledger.records("TASK-0001") == before
        open(f"{real}/host/own", "w").close()
        attacks = [lambda: os.mkdir(f"{real}/x"), lambda: open(f"{real}/x", "w"), lambda: os.rename(f"{real}/host", f"{real}/x"),
                   lambda: os.chmod(real, 0o777), lambda: ledger.acknowledge(HEAD, 2), lambda: ledger.record_issued("TASK-0001", "e" * 64)]
        for name in api:
            attacks += [lambda n=name: os.unlink(f"{real}/{n}"), lambda n=name: os.rename(f"{real}/{n}", f"{real}/host/x"),
                        lambda n=name: os.rename(f"{real}/host/own", f"{real}/{n}"), lambda n=name: open(f"{real}/{n}", "w")]
        for attack in attacks:
            with pytest.raises((PermissionError, ledger.Unavailable)):
                attack()
        with ledger.lock(wait=1):                                     # and its own work goes on
            ledger.record("TASK-0001", FAKE, "spent")
            ledger.record("TASK-0001", GONE, "void")
            ledger.record_call(7, HEAD)
        ledger.write_state({"head": "1"})
        ledger.write_state({"head": "2"})
        ledger.write_token("f" * 16, {"task": "TASK-0001"})
        ledger.drop_token("f" * 16)
    _as_merge_host(host)
    assert sorted(n for n in os.listdir(real) if n != "host") == api
    assert ledger.read_state() == {"head": "2"} and ledger.tokens() == {} and ledger.calls() == {(7, HEAD)}
    assert ledger.records("TASK-0001") == before | {(FAKE, "spent")} and ledger.acknowledged() == {(HEAD, 1)}
