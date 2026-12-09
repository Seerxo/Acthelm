"""The write scope is enforced where the change is made, not only where the task is admitted: the diff import and the
delivery commit refuse anything outside the granted paths or hard-denied, whatever the profile says."""
import subprocess
from types import SimpleNamespace

import pytest

from app import stage_c_runner, stage_c_scope as sc, stage_c_worker


def test_outside_lists_ungranted_and_hard_denied_paths():
    assert sc.outside(["app/goals.py"], ["app/goals.py"]) == []
    assert sc.outside(["app/goals.py", "app/other.py"], ["app/goals.py"]) == ["app/other.py"]
    assert sc.outside(["app/control.py"], ["app/control.py"]) == ["app/control.py"]       # granted but hard-denied
    assert sc.outside([".github/workflows/ci.yml"], [".github/workflows/ci.yml"]) == [".github/workflows/ci.yml"]
    assert sc.outside([], ["app/goals.py"]) == []


def _repo(tmp_path):
    def git(*a):
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True,
                              capture_output=True, text=True).stdout.strip()
    git("init", "-q", "-b", "main")
    for name in ("app/goals.py", "app/control.py", "tests/test_goals.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x = 1\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "task/TASK-1")
    return git, base


def _diff(tmp_path, git, names):
    for name in names:
        (tmp_path / name).write_text("x = 2\n")
    return subprocess.run(["git", "-C", str(tmp_path), "diff"], check=True, capture_output=True).stdout   # left applied in the worktree


@pytest.mark.parametrize("touched,granted,ok", [
    (["app/goals.py"], ["app/goals.py"], True),
    (["app/goals.py", "tests/test_goals.py"], ["app/goals.py", "tests/test_goals.py"], True),
    (["app/goals.py", "tests/test_goals.py"], ["app/goals.py"], False),      # a file the task was not granted
    (["app/control.py"], ["app/control.py"], False),                          # granted, but authority-bearing
    (["app/control.py", "app/goals.py"], ["app/goals.py"], False)])
def test_the_delivery_tree_may_differ_from_the_base_only_in_granted_files(tmp_path, monkeypatch, touched, granted, ok):
    git, base = _repo(tmp_path)
    diff = _diff(tmp_path, git, touched)
    monkeypatch.setattr(stage_c_runner, "_public_text", lambda key, approval: ("t", "b", "TASK-1: change"))
    monkeypatch.setattr(stage_c_runner, "_outgoing_credentials", lambda d: False)
    task = SimpleNamespace(key="TASK-1", context={"improvement": {"approval": {}}, "stage_c": {"paths": granted}})
    job = SimpleNamespace(base=base)
    if ok:
        head = stage_c_worker.delivery_commit(task, job, diff, tmp_path)
        assert git("rev-parse", f"{head}^") == base
    else:
        with pytest.raises(ValueError, match="outside the granted write scope"):
            stage_c_worker.delivery_commit(task, job, diff, tmp_path)
        assert git("rev-parse", "HEAD") == base                                  # nothing was committed


def test_the_runner_checks_the_diff_against_the_granted_paths_and_the_deny_set():
    src = open(stage_c_runner.__file__).read()
    assert "stage_c_scope.outside([*change[\"modified\"], *change[\"added\"]], [*job.paths, *job.allowed_new])" in src
