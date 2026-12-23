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
    real = os.fstat
    monkeypatch.setattr(ledger.os, "fstat", lambda fd: os.stat_result((*real(fd)[:4], real(fd).st_uid + 1, *real(fd)[5:])))
    assert ledger.records("TASK-0001") == {(LIVE, "spent")}
    assert not (ledger.acknowledged() or ledger.seen_outcomes() or ledger.baselines())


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


def test_the_merge_host_cannot_touch_the_apis_records(monkeypatch):
    if os.environ.get("SEERXO_REAL_LEDGER") != "1":
        pytest.skip("needs root to act as both users: its own CI step (SEERXO_REAL_LEDGER=1)")
    assert os.geteuid() == 0
    path = tempfile.mkdtemp(dir="/tmp")
    try:
        os.chown(path, 0, HOST)
        os.chmod(path, 0o1770)
        monkeypatch.setenv(ledger.DIR_ENV, path)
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
    finally:
        shutil.rmtree(path)


def _own(path: str) -> str:
    own = f"{path}/own"
    with open(own, "w"):
        return own
