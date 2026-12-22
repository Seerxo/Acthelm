"""Binding review of d81497f: tests wipe EXTERNAL_RELEASE_TEST_DATABASE_URL, so a wrong one must stop the run first."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import unsafe_test_database

ROOT = Path(__file__).resolve().parents[1]
NAME = "company_external_release_test"


@pytest.mark.parametrize("host", ["127.0.0.1:5432", "localhost", "[::1]:5432"])
def test_the_local_disposable_database_is_allowed(host):
    assert unsafe_test_database(f"postgresql+psycopg://u:p@{host}/{NAME}", {}) is None


@pytest.mark.parametrize("url, environ", [
    (f"postgresql+psycopg://u@db.example.com/{NAME}", {}), (f"postgresql+psycopg://u@/{NAME}", {}),
    ("postgresql+psycopg://u@127.0.0.1/company", {}),
    (f"postgresql+psycopg://u@127.0.0.1/{NAME}?host=db.example.com", {}),
    (f"postgresql+psycopg://u@127.0.0.1/{NAME}?hostaddr=192.0.2.1", {}),
    (f"postgresql+psycopg://u@127.0.0.1/{NAME}?dbname=company", {}),
    (f"postgresql+psycopg://u@127.0.0.1/{NAME}", {"PGHOSTADDR": "192.0.2.1"}),
    (f"postgresql+psycopg://u@127.0.0.1/{NAME}", {"PGSERVICE": "production"}),
], ids=["remote", "no-host", "name", "query-host", "query-addr", "query-db", "env-addr", "env-service"])
def test_any_other_database_is_refused(url, environ):
    assert unsafe_test_database(url, environ)


@pytest.mark.parametrize("args", [["tests/test_ids.py"], ["--collect-only", "tests"]], ids=["file", "suite"])
def test_no_test_runs_with_a_refused_database(args):
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=ROOT, text=True,
                         capture_output=True, timeout=120, env={
                             **os.environ, "EXTERNAL_RELEASE_TEST_DATABASE_URL": f"postgresql+psycopg://u:hidden@db.example.com/{NAME}"})
    out = run.stdout + run.stderr
    assert run.returncode == 3 and "its host is not this machine" in out and "passed" not in out
    assert "hidden" not in out and "::" not in out


def test_a_run_from_a_distant_parent_directory_is_refused_too(tmp_path):
    tests = tmp_path / "a" / "repo" / "tests"           # pytest loads this conftest only while collecting
    tests.mkdir(parents=True)
    (tests / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text())
    (tests / "test_wipe.py").write_text("def test_wipe():\n    open('ran', 'w').close()\n")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)], cwd=tmp_path,
                         text=True, capture_output=True, timeout=120, env={
                             **os.environ, "EXTERNAL_RELEASE_TEST_DATABASE_URL": f"postgresql+psycopg://u@db.example.com/{NAME}"})
    assert run.returncode and "its host is not this machine" in run.stdout + run.stderr      # a collection error there
    assert not (tmp_path / "ran").exists()
