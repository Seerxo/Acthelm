"""Where the merge App's private key can and cannot be read (docs/runbooks/stage-c-merge-app.md, isolation table)."""
import re
from pathlib import Path

import yaml

from tests.test_coder_launch import CFG, L  # noqa: F401 - L is the launcher fixture

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
DOCKERFILE = (ROOT / "Dockerfile").read_text()
KEY_TARGET = "/run/secrets/stage-c-merge-app.pem"


def _stage(name: str) -> str:
    m = re.search(rf"(?ms)^FROM .* AS {name}\n(.*?)(?=^FROM |\Z)", DOCKERFILE)
    return m.group(1)


def _mounts(service: dict) -> list[str]:
    return [v if isinstance(v, str) else f'{v.get("source")}:{v.get("target")}' for v in service.get("volumes", [])]


def test_key_mounted_ro_only_in_merge_host():
    holders = {name: svc for name, svc in COMPOSE["services"].items() if any(KEY_TARGET in m for m in _mounts(svc))}
    assert list(holders) == ["company-stage-c-merge"]
    assert all(m.endswith(":ro") for m in _mounts(holders["company-stage-c-merge"]) if KEY_TARGET in m)
    host = [m.split(":/run/secrets")[0] for m in _mounts(holders["company-stage-c-merge"]) if KEY_TARGET in m][0]
    assert host.startswith("${STAGE_C_MERGE_APP_KEY_HOST") and "/dev/null" in host            # absent key = a refused device


def test_only_host_gets_key_group():
    holders = [n for n, svc in COMPOSE["services"].items() if svc.get("group_add")]
    assert holders == ["company-stage-c-merge"] and "STAGE_C_MERGE_APP_KEY_GID" in COMPOSE["services"]["company-stage-c-merge"]["group_add"][0]


def test_no_other_service_gets_key():
    for name, svc in COMPOSE["services"].items():
        env = svc.get("environment") or {}
        env = env if isinstance(env, dict) else dict(e.split("=", 1) for e in env)
        has = [k for k in env if k.startswith("STAGE_C_MERGE_APP") or k == "ENABLE_STAGE_C_MERGE_EXECUTOR"]
        assert (name == "company-stage-c-merge") == bool(has), (name, has)


def test_grant_key_only_api_and_merge_host():
    """The worker (and every other service) must not hold the key that makes a merge grant the founder's."""
    holders = {n for n, svc in COMPOSE["services"].items() if "STAGE_C_MERGE_GRANT_KEY" in repr(svc)}
    assert holders == {"company-api", "company-stage-c-merge"} and "GRANT_KEY" not in DOCKERFILE
    assert holders == {n for n, svc in COMPOSE["services"].items() if "merge-authority" in repr(svc)}   # nor its ledger
    assert {COMPOSE["services"][n]["environment"]["STAGE_C_MERGE_AUTHORITY_DIR"] for n in holders} == {"/run/stage-c-merge-authority"}
    # One ledger, from no setting: an API with another one, or none, could not withdraw what an old merge host still accepts.
    mounts = {n: [v for v in _mounts(COMPOSE["services"][n]) if "merge-authority" in v] for n in holders}
    path, target = "/var/lib/acthelm-merge-authority", "/run/stage-c-merge-authority"
    assert all(v == [f"{path}:{target}", f"{path}/host:{target}/host"] for v in mounts.values()) and len(mounts) == 2
    # No container of the service can be created without the directories; the short form would create them, with a wrong owner.
    assert all(v["bind"] == {"create_host_path": False} for n in holders for v in COMPOSE["services"][n]["volumes"]
               if "merge-authority" in repr(v))
    api = COMPOSE["services"]["company-api"]      # root with default capabilities: it owns the root:10004 0750 ledger
    assert not any(api.get(k) for k in ("user", "cap_drop", "read_only")) and not re.search(r"(?m)^USER ", _stage("api"))
    assert all(not s.get("env_file") for s in COMPOSE["services"].values())             # nothing gets the whole .env


def test_the_api_runs_as_one_process():
    """A revocation or a pause refuses the authorization requests that wait in the same process only (stage_c_merge_grant._REVOKED)."""
    command = re.findall(r"(?m)^CMD (.*)$", _stage("api"))
    assert command == ['["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]']      # no --workers
    api = COMPOSE["services"]["company-api"]
    assert not {"command", "entrypoint", "deploy", "scale"} & set(api) and "ENTRYPOINT" not in _stage("api")
    assert "WEB_CONCURRENCY" not in DOCKERFILE + repr(api)                                            # uvicorn reads it as --workers


def test_key_never_in_image_or_jobs():
    assert not re.search(r"(?i)\.pem|stage-c-merge-app|APP_KEY", DOCKERFILE)
    jobs = "/srv/company-coder/jobs"
    assert not KEY_TARGET.startswith(jobs)
    worker = COMPOSE["services"]["company-worker"]
    assert [m for m in _mounts(worker) if jobs in m] == [f"{jobs}:{jobs}"]                  # the one path shared with the launcher


def test_worker_not_root_no_privileges():
    assert re.search(r"(?m)^USER worker$", _stage("worker")) and "useradd --create-home --uid 10001 worker" in _stage("worker")
    worker = COMPOSE["services"]["company-worker"]
    assert worker["read_only"] is True and worker["cap_drop"] == ["ALL"] and "no-new-privileges:true" in worker["security_opt"]
    assert not worker.get("privileged") and worker.get("pid") is None and worker.get("user") in (None, "10001")


def test_coder_own_container_job_copy(tmp_path, L):
    assert re.search(r"(?m)^USER coder$", _stage("coder"))
    argv = L.docker_argv({"kind": "code", "provider": "claude", "timeout_s": 10}, CFG, tmp_path / "ws", "n")
    sources = [a.split("source=")[1].split(",")[0] for a in argv if a.startswith("type=bind")]
    assert sources == [str(tmp_path / "ws"), str(tmp_path / "ack")]                         # the job copy and the ack dir
    assert "--read-only" in argv and "--cap-drop=ALL" in argv and "--ipc=private" in argv
    assert not any(a in ("--privileged", "-v", "--pid") or a.startswith(("--pid=", "--volumes-from", "--volume")) for a in argv)
    assert not any("docker.sock" in a or "secrets" in a or "pem" in a.lower() for a in argv)
    env = [a for a in argv if a.startswith("--env=")]
    assert all(not re.search(r"(?i)merge|app_key|private", a) for a in env)


def test_an_unprepared_host_stops_the_deploy_before_anything_is_switched():
    """The first container of the new release has company-api's mounts: without the ledger directories it cannot be created."""
    driver = (ROOT / "scripts/deploy-company-os.sh").read_text()
    probe = driver.index("HEADS=$(run_compose run --rm --no-deps company-api alembic heads")
    stops = driver.index('abort_before_migration "could not read Alembic heads"', probe)
    assert probe < stops < driver.index("alembic upgrade head;", probe) < driver.index("up_services bound", probe)
    assert "run_compose up" not in driver[driver.index("phase BUILT"):probe]


def test_no_service_mounts_docker_socket():
    assert not any("docker.sock" in m for svc in COMPOSE["services"].values() for m in _mounts(svc))


def test_key_bytes_not_in_exceptions_or_logs(tmp_path, caplog, monkeypatch):
    from app import stage_c_merge_app as app
    from tests.test_c6_app import installed
    pem = tmp_path / "k.pem"
    pem.write_text("-----BEGIN PRIVATE KEY-----\nTOPSECRETKEYMATERIAL\n-----END PRIVATE KEY-----\n")
    installed(monkeypatch, pem)
    import pytest
    with pytest.raises(app.AppAuthError, match="cannot sign") as e:
        app.app_jwt("1", app.read_key(str(pem)), __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    assert "TOPSECRETKEYMATERIAL" not in str(e.value) and "TOPSECRETKEYMATERIAL" not in caplog.text
    assert e.value.__cause__ is None                                                         # raised `from None`


def test_merge_host_own_uid_and_pid_ns():
    """The token in the gh call's environment is readable only to the merge host's own uid: no other service (or the
    coder, uid 10001) runs as it, and no service shares a PID namespace with it."""
    svcs = COMPOSE["services"]
    merge = svcs["company-stage-c-merge"]
    assert merge["user"] == "10004:10004" and merge["environment"]["HOME"] == "/tmp" and merge.get("pid") is None
    assert all(str(s.get("user", "")).split(":")[0] != "10004" for n, s in svcs.items() if n != "company-stage-c-merge")
    assert all(not s.get("pid") for s in svcs.values())
    assert "10004" not in DOCKERFILE and "WORKER_UID = 10001" in (ROOT / "scripts/company-coder-launch").read_text()


def test_worker_not_on_the_review_network():
    """The merge host asks its reviewers over a network the worker cannot reach (blocker A)."""
    on = {n for n, svc in COMPOSE["services"].items() if "merge-review-net" in (svc.get("networks") or [])}
    assert on == {"company-reasoner", "company-stage-c-merge"}
    assert COMPOSE["networks"]["merge-review-net"]["internal"] is True


def test_the_merge_host_service_is_confined():
    host = COMPOSE["services"]["company-stage-c-merge"]
    assert host["networks"] == ["default", "merge-review-net"] and "ports" not in host and not host.get("privileged")
    assert host["read_only"] is True and host["cap_drop"] == ["ALL"] and host["security_opt"] == ["no-new-privileges:true"]
    ledger = [v for v in host["volumes"] if isinstance(v, dict)]
    assert [(v["source"], v["target"]) for v in ledger] == [
        ("/var/lib/acthelm-merge-authority", "/run/stage-c-merge-authority"),
        ("/var/lib/acthelm-merge-authority/host", "/run/stage-c-merge-authority/host")]
    assert all(v["type"] == "bind" and v["bind"] == {"create_host_path": False} for v in ledger)   # a missing one stops the start
    assert len(host["volumes"]) == 3                                                         # these and the key


def test_merge_call_gets_only_minimal_env(monkeypatch):
    from app import stage_c_merge_executor as ex
    monkeypatch.setenv("PATH", "/usr/local/bin:/usr/bin:/bin")
    for k, v in {"DATABASE_URL": "postgres://secret", "STAGE_C_MERGE_APP_KEY_FILE": KEY_TARGET, "GH_TOKEN": "worker-token",
                 "GH_PR_TOKEN": "pr-token", "STAGE_C_HANDOFF_RELEASE_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    seen = {}

    class Done:
        returncode = 0
    ex.gh_merge(1, "a" * 40, "installation-token", run=lambda argv, **kw: (seen.update(kw["env"]), Done())[1])
    assert seen["GH_TOKEN"] == "installation-token"
    assert set(seen) <= {"PATH", "HOME", "LANG", "GH_TOKEN", "GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "NO_COLOR"}
    assert "worker-token" not in repr(seen) and "postgres" not in repr(seen) and KEY_TARGET not in repr(seen)


def test_merge_host_and_api_know_their_release():
    """The host refuses an authorization signed under another release (stage_c_merge_grant.OTHER_RELEASE)."""
    for name in ("company-api", "company-stage-c-merge"):
        assert COMPOSE["services"][name]["environment"]["COMPANY_OS_GIT_SHA"] == "${COMPANY_OS_GIT_SHA:-}", name
