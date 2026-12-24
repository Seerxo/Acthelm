"""The real scripts/companyctl authorize/revoke/status path against a disposable database.

Only the two host boundaries are doubled: `docker` (runs the embedded python against a temp SQLite
database and logs every call) and `id` (stands in for root; the real non-root refusal is tested in
test_stage_c_deploy_interlock). Nothing here can reach production.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import control, enums, models


def _granted_paths(db, key):
    """The task's files as the founder's preview shows them (what the Desk sends as expected_paths)."""
    from sqlalchemy import select as _select
    return control._task_paths(db.scalar(_select(models.Task).where(models.Task.key == key)))


ROOT = Path(__file__).parents[1]
COMPANYCTL = ROOT / "scripts" / "companyctl"
SHA = "d" * 40

DOCKER = """#!/usr/bin/env bash
[ "$1" = inspect ] && { echo "inspect" >> "$FAKE_DOCKER_LOG"; echo; exit 0; }
[ "$1" = exec ] || { echo "unexpected docker call: $*" >&2; exit 9; }
shift
while [ "$1" = -e ] || [ "$1" = -i ]; do
  if [ "$1" = -e ]; then export "$2"; shift 2; else shift; fi
done
shift   # container name
echo "exec $1 $2" >> "$FAKE_DOCKER_LOG"
case "$1 $2" in
  "printenv COMPANY_OS_GIT_SHA") echo "$FAKE_WORKER_SHA" ;;
  "printenv ENABLE_AUTONOMOUS_CODE_WRITE") echo false ;;
  "python -c") exec "$FAKE_PYTHON" -c "$3" ;;
esac
"""


@pytest.fixture
def host(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(DOCKER)
    (bin_dir / "id").write_text("#!/bin/sh\necho 0\n")
    for tool in ("docker", "id"):
        (bin_dir / tool).chmod(0o755)
    url = f"sqlite:///{tmp_path / 'state.db'}"
    engine = create_engine(url)
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(models.Task(key="TASK-0045", title="pilot", success_criteria="s",
                           status=enums.TaskStatus.READY, priority=enums.Priority.P2,
                           risk_level=enums.RiskLevel.LOW, context={"stage_c": {"paths": ["docs/pilot.md"]}}))
        db.commit()
    env = os.environ | {"PATH": f"{bin_dir}:{os.environ['PATH']}", "DATABASE_URL": url, "PYTHONPATH": str(ROOT),
                        "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"), "FAKE_PYTHON": sys.executable,
                        "FAKE_WORKER_SHA": SHA, "STAGE_C_MERGE_AUTHORITY_DIR": str(tmp_path / "authority")}
    (tmp_path / "authority" / "host").mkdir(parents=True, mode=0o700)

    def run(*args, **override):
        return subprocess.run(["bash", str(COMPANYCTL), "stage-c", *args], text=True, capture_output=True,
                              env=env | override)
    run.engine, run.log = engine, tmp_path / "docker.log"
    return run


def row(host):
    with Session(host.engine) as db:
        state = db.get(models.ControlState, "stage-c-pilot-authorization")
        return (dict(state.value), state.updated_by) if state else None


def audits(host):
    with Session(host.engine) as db:
        return [a.action for a in db.query(models.AuditLog).filter_by(entity_key="stage-c-pilot-authorization")]


FOUNDER = "founder:access:founder@example.invalid"


def issue(host, task="TASK-0045"):
    """Stands in for POST /stage-c/authorization: the only issuer is a verified founder principal."""
    with Session(host.engine) as db:
        return control.authorize_pilot(db, task, SHA, paths=_granted_paths(db, task), founder=FOUNDER)


def test_root_on_the_host_can_no_longer_issue_a_founder_authorization(host):
    for args in (("authorize", "TASK-0045", "20"), ("authorize", "TASK-0045"), ("authorize",)):
        result = host(*args)
        assert result.returncode == 1 and "verified founder identity" in result.stderr
        assert row(host) is None and audits(host) == []
    assert not host.log.exists()  # refused before any docker call: nothing touched the worker or the database


def test_issued_authorization_is_bound_audited_and_attributed_to_the_founder(host):
    value = issue(host)
    stored, writer = row(host)
    assert writer == FOUNDER and stored["issued_by"] == FOUNDER and stored["action"] == "stage_c.code_write"
    assert (stored["task_key"], stored["source_sha"]) == ("TASK-0045", SHA)
    assert stored["repository"] == "seerxo/acthelm" and stored["consumed_at"] is None and value == stored
    assert audits(host) == ["stage-c.authorization.issue"]


def test_consumed_exactly_once_then_never_reusable_and_status_shows_it(host):
    issue(host)
    with Session(host.engine) as db:
        assert control.consume_pilot_authorization(db, "TASK-0045", SHA, 7) is None
        db.commit()
    with Session(host.engine) as db:
        assert control.consume_pilot_authorization(db, "TASK-0045", SHA, 8) == "stage_c_authorization_consumed"
        assert control.pilot_authorization_denial(db, "TASK-0045", SHA) == "stage_c_authorization_consumed"
    assert row(host)[0]["consumed_by_run_id"] == 7
    status = host("status")
    assert status.returncode == 0, status.stderr
    shown = json.loads(status.stdout)
    assert shown["authorization"] == {"consumed": True, "expires_at": row(host)[0]["expires_at"],
                                      "source_sha": SHA, "task_key": "TASK-0045"}
    assert shown["code_write_flag"] is False and "TOKEN" not in status.stdout


def test_revoke_removes_it_and_is_audited_and_idempotent(host):
    issue(host)
    first = host("revoke")
    assert first.returncode == 0 and json.loads(first.stdout) == {"revoked": True}
    assert row(host) is None
    assert json.loads(host("revoke").stdout) == {"revoked": False}
    assert audits(host) == ["stage-c.authorization.issue", "stage-c.authorization.revoke"]
    with Session(host.engine) as db:
        revoke = db.query(models.AuditLog).filter_by(action="stage-c.authorization.revoke").one()
        assert revoke.actor == "operator:host-root"  # an operator withdrew it; never recorded as the founder


def test_no_command_enables_writes_or_deploys_anything(host):
    issue(host)
    for args in (("status",), ("revoke",)):
        assert host(*args).returncode == 0
    assert host("authorize", "TASK-0045").returncode == 1
    calls = host.log.read_text().splitlines()
    # only read-the-environment and run-python-in-the-worker; never compose/up/restart/run/rm/stop
    assert set(calls) <= {"inspect", "exec printenv COMPANY_OS_GIT_SHA", "exec printenv ENABLE_AUTONOMOUS_CODE_WRITE", "exec python -c"}
    with Session(host.engine) as db:
        assert db.get(models.ControlState, "agents_paused") is None
        assert db.query(models.AgentRun).count() == 0


def test_stop_pauses_agents_and_withdraws_both_authorizations_in_one_command(host):
    with Session(host.engine) as db:
        control.authorize_pilot(db, "TASK-0045", SHA, paths=_granted_paths(db, "TASK-0045"), founder=FOUNDER)
        control.issue_standing(db, ["tests/test_metrics.py"], SHA, founder=FOUNDER, days=1, max_per_day=1)
    res = host("stop")
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {"paused": True, "pilot_revoked": True, "standing_revoked": True,
                                      "merge_grants_withdrawn": 0}
    with Session(host.engine) as db:
        assert control.agents_paused(db)
        assert db.get(models.ControlState, control.STANDING_AUTHORIZATION) is None
        assert db.get(models.ControlState, "stage-c-pilot-authorization") is None
        actors = {a.actor for a in db.query(models.AuditLog).filter(models.AuditLog.action.in_(
            ["agents.pause", "stage-c.standing.revoke"]))}
    assert actors == {"operator:host-root"}
    assert host("stop").returncode == 0            # idempotent: nothing left to withdraw is not an error


def test_the_stop_command_pauses_a_running_release_without_merge_authorizations(host, tmp_path):
    """Between the installation of the new sources and the switch of the containers, the new command runs in the old API."""
    old = tmp_path / "old-python"
    old.write_text(f"#!/bin/sh\nexec {sys.executable} -c \"import sys; sys.modules['app.merge_authority'] = None; "
                   "sys.argv = ['-c']; exec(sys.stdin.read())\" <<END\n$2\nEND\n")
    old.chmod(0o755)
    res = host("stop", FAKE_PYTHON=str(old))
    assert res.returncode == 3 and '"paused": true' in res.stdout and "no merge authorizations" in res.stdout, res.stderr
    with Session(host.engine) as db:
        assert control.agents_paused(db)


def test_stop_revokes_even_when_the_pause_fence_is_unavailable(host, tmp_path):
    with Session(host.engine) as db:
        control.issue_standing(db, ["tests/test_metrics.py"], SHA, founder=FOUNDER, days=1, max_per_day=1)
    res = host("stop", CODER_PAUSE_FENCE_ENABLED="true")      # fence enabled but absent: the pause cannot apply
    assert res.returncode == 3
    out = json.loads(res.stdout)
    assert out["standing_revoked"] is True and out["paused"] is False and "pause_error" in out
    with Session(host.engine) as db:
        assert db.get(models.ControlState, control.STANDING_AUTHORIZATION) is None
