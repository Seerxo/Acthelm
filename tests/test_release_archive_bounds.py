"""release_archive / payload_listing / verified_release read git through a bounded loop: transferred bytes counted,
one wall-clock budget that kills a stalled git, an entry cap, no whole tree or tar held."""
import io
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from app import release_gateway as rg

REQUIRED = ("app/a.py", "migrations/m.py", "scripts/s.sh", "agents/a", "skills/s", "tests/t.py", "alembic.ini",
            "requirements.txt", "Dockerfile", "docker-compose.yml", "docs/PERMANENT_FACTS.md")


def git(repo, *argv):
    return subprocess.run(["git", "-C", str(repo), *argv], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    for name in REQUIRED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"{name}\n")
    return root


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    return git(repo, "rev-parse", "HEAD")


def test_the_streamed_digest_equals_the_digest_of_the_tar_it_streamed(repo):
    sha = commit(repo)
    sink = io.BytesIO()
    digest = rg.verified_release(repo, sha, sink)
    assert digest == rg.inputs_digest(sink.getvalue()) == rg.inputs_digest(rg.release_archive(repo, sha))


def test_many_tiny_and_empty_files_hit_the_entry_cap_not_memory(repo, monkeypatch):
    for i in range(300):
        (repo / "app" / f"e{i}.py").write_text("" if i % 2 else "x\n")
    sha = commit(repo)
    assert rg.verified_release(repo, sha)
    monkeypatch.setattr(rg, "MAX_PAYLOAD_ENTRIES", 100)
    with pytest.raises(rg.Refused, match="more than 100 entries"):
        rg.verified_release(repo, sha)
    with pytest.raises(rg.Refused, match="more than 100 entries"):
        rg.payload_listing(repo, sha)


def test_the_cap_counts_transferred_bytes_and_kills_git(repo, monkeypatch):
    (repo / "app" / "big.bin").write_bytes(os.urandom(200_000))
    sha = commit(repo)
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(rg.subprocess, "Popen", lambda *a, **k: (started.append(real(*a, **k)), started[-1])[1])
    monkeypatch.setattr(rg, "MAX_PAYLOAD_BYTES", 50_000)
    with pytest.raises(rg.Refused, match="more than 50000 bytes"):
        rg.verified_release(repo, sha)
    assert started and all(p.poll() is not None for p in started)       # nothing left running


def test_a_stalled_git_is_killed_within_the_budget(repo, tmp_path, monkeypatch):
    sha = commit(repo)
    shim = tmp_path / "bin"
    shim.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    (shim / "git").write_text(f'#!/bin/sh\ncase " $* " in *" archive "*) exec sleep 60;; esac\nexec {real} "$@"\n')
    (shim / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    monkeypatch.setattr(rg, "ARCHIVE_BUDGET_S", 1)
    begun = time.monotonic()
    with pytest.raises(rg.Refused, match="budget"):
        rg.verified_release(repo, sha)
    assert time.monotonic() - begun < 10


def test_a_failing_git_is_an_infrastructure_error_not_a_verdict(repo):
    with pytest.raises(subprocess.CalledProcessError):
        rg.verified_release(repo, "0" * 40)


def test_a_submodule_entry_is_an_infrastructure_error_not_a_hash(repo):
    git(repo, "add", "-A")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},app/sub")
    git(repo, "commit", "-q", "-m", "c")
    sha = git(repo, "rev-parse", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        rg.payload_listing(repo, sha)


def test_payload_listing_requires_the_blob_reader_to_exit_cleanly_and_frame_every_object(repo, tmp_path, monkeypatch):
    """A `git cat-file --batch` that exits non-zero, or that does not end an object with a newline, is an
    infrastructure error, never a listing the gateway would sign over."""
    sha = commit(repo)
    assert rg.payload_listing(repo, sha)
    real_read = rg._GitStream.read
    monkeypatch.setattr(rg._GitStream, "read", lambda self, n=1 << 16: b"X" if n == 1 else real_read(self, n))
    with pytest.raises(subprocess.CalledProcessError):
        rg.payload_listing(repo, sha)
    monkeypatch.setattr(rg._GitStream, "read", real_read)
    shim = tmp_path / "bin"
    shim.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    (shim / "git").write_text(f'#!/bin/sh\ncase " $* " in *" cat-file "*) {real} "$@"; exit 3;; esac\nexec {real} "$@"\n')
    (shim / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    with pytest.raises(subprocess.CalledProcessError):
        rg.payload_listing(repo, sha)


def test_git_blob_text_is_bounded_and_the_hung_git_is_reaped(repo, tmp_path, monkeypatch):
    sha = commit(repo)
    assert rg.git_blob_text(repo, sha, "Dockerfile", 1000) == "Dockerfile\n"
    shim = tmp_path / "bin"
    shim.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    pid = tmp_path / "pid"
    (shim / "git").write_text(f'#!/bin/sh\ncase " $* " in *" cat-file "*) echo $$ > {pid}; exec sleep 60;; esac\nexec {real} "$@"\n')
    (shim / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    monkeypatch.setattr(rg, "GIT_READ_TIMEOUT_S", 1)
    begun = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        rg.git_blob_text(repo, sha, "Dockerfile", 1000)
    assert time.monotonic() - begun < 10
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)                  # killed and reaped, not left behind


def test_a_dockerignore_only_change_is_a_recipe_change(repo):
    base = commit(repo)
    (repo / ".dockerignore").write_text("node_modules\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "ignore")
    sha = git(repo, "rev-parse", "HEAD")
    assert rg.git_changed_paths(repo, base, sha) == [".dockerignore"] and rg.recipe_changed(repo, base, sha)
