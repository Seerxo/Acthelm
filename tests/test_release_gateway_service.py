"""Release gateway service (G3), end to end on real git repositories with throwaway keys: a low-risk commit on
main becomes a signed manifest the host verifier accepts; anything else stops with a recorded reason, and no
check or model call is repeated for the same content."""
import json
import hashlib
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import release_gateway as rg, release_gateway_service as svc

pytestmark = pytest.mark.skipif(not (shutil.which("ssh-keygen") and shutil.which("git")), reason="needs git, ssh-keygen")

ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
DRIVER = "ef" * 32


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def bound(sha: str) -> dict:
    """The four bound image IDs a build of `sha` produces, one per component, content addressed."""
    return {c: "sha256:" + hashlib.sha256(f"{sha}:{c}".encode()).hexdigest() for c in rg.BOUND}


def osv_answer(vulnerable: dict) -> dict:
    """What svc.osv_evidence returns: the gateway's OSV answer for one candidate."""
    return {"source": rg.OSV_SOURCE, "queried_at": NOW.isoformat(), "response_sha256": "d" * 64,
            "vulnerable": vulnerable}


def keypair(d: Path, name: str):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / name)], check=True)
    return d / name, (d / f"{name}.pub").read_text().strip()


def seed_required_paths(root: Path) -> None:
    """A placeholder for every required release path the fixture does not create itself: release_archive and
    payload_listing refuse a commit without one (as the deploy driver does), and every real release has them all."""
    for rel in rg.REQUIRED_DEPLOY_PATHS:
        target = root / rel
        if target.exists():
            continue
        if "." in target.name or target.name == "Dockerfile":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("demo==1\n" if rel == "requirements.txt" else "\n")   # every release has a lock
        else:
            target.mkdir(parents=True)
            (target / ".keep").write_text("")


class World:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.keys = {n: keypair(tmp, n) for n in ("founder", "gateway", "reviewer", "agent")}
        self.work = tmp / "work"
        sh(tmp, "git", "init", "-q", "-b", "main", str(self.work))
        for k, v in (("user.email", "a@b"), ("user.name", "a")):
            sh(self.work, "git", "config", k, v)
        (self.work / "docs").mkdir()
        (self.work / "app").mkdir()
        (self.work / "docs/HANDOFF.md").write_text("old\n")
        (self.work / "app/main.py").write_text("x = 1\n")
        seed_required_paths(self.work)
        self.builds = tmp / "builds"
        self.builds.mkdir()
        self.base = self.commit("base")
        self.base_inputs = self.inputs_of(self.base)
        self.bound = bound(self.base_inputs)      # images are addressed by the inputs they were built from
        self.origin = tmp / "origin.git"
        sh(tmp, "git", "clone", "-q", "--bare", str(self.work), str(self.origin))
        sh(self.work, "git", "remote", "add", "origin", str(self.origin))
        self.clone = tmp / "gateway-clone"
        sh(tmp, "git", "clone", "-q", str(self.origin), str(self.clone))
        policy = json.loads((ROOT / "agents/release_policy.json").read_text()) | {
            "gateway_key": self.keys["gateway"][1], "reviewer_keys": {"codex": self.keys["reviewer"][1]}}
        raw = rg.canonical(policy)
        (tmp / "policy.json").write_bytes(raw)
        (tmp / "policy.sig").write_text(rg.sign(raw, self.keys["founder"][0], rg.NS_POLICY))
        (tmp / "founder.pub").write_text(self.keys["founder"][1])
        (tmp / "ledger.json").write_text(json.dumps({"last_sha": self.base, "last_sequence": 6, "seen": [],
                                                     "min_policy_version": 1, "bound_images": self.bound,
                                                     "bound_inputs": self.base_inputs,
                                                     "bound_driver_sha256": DRIVER}))
        self.report(self.base)
        self.cfg = svc.Config({
            "repository": "seerxo/os", "branch": "main", "clone": str(self.clone), "fetch_url": str(self.origin),
            "policy": str(tmp / "policy.json"), "policy_sig": str(tmp / "policy.sig"),
            "founder_key": str(tmp / "founder.pub"), "gateway_key": str(self.keys["gateway"][0]),
            "ledger": str(tmp / "ledger.json"), "state": str(tmp / "state.json"), "outbox": str(tmp / "outbox"),
            "founder_queue": str(tmp / "queue"), "review_signer_socket": str(tmp / "signer.sock"),
            "builds": str(self.builds),
            "checks_command": ["true"], "identity_report": str(tmp / "identity.json")})
        self.check_calls, self.review_calls = [], []
        self.checks_pass, self.verdict, self.review_key, self.review_error = True, "APPROVE", "reviewer", None

    def report(self, last_sha, ok=True, pending=False, at=None, problem=None):
        """The host's identity verdict as root writes it; the gateway only reads it."""
        (self.tmp / "identity.json").write_text(json.dumps({
            "checked_at": (at or NOW).isoformat(), "host_id": "host-1", "ok": ok, "problem": problem, "last_sha": last_sha,
            "pending": pending}))

    def commit(self, message, **files):
        for path, text in files.items():
            p = self.work / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        sh(self.work, "git", "add", "-A")
        sh(self.work, "git", "commit", "-qm", message)
        sha = sh(self.work, "git", "rev-parse", "HEAD")
        self.prepare(sha)                     # the host built images for this commit before the gateway looked
        return sha

    def inputs_of(self, sha, repo=None):
        return rg.inputs_digest(rg.release_archive(repo or self.work, sha))

    def prepare(self, sha, repo=None):
        """What root's founder `prepare` writes: a ready build record for exactly this commit's image inputs, with the
        api image's measured inventory (here: exactly what the commit's lock installs; none when it has no usable
        lock). Image IDs are addressed by those inputs, so two commits with the same tree name the same four images
        (as production does)."""
        try:
            digest = self.inputs_of(sha, repo)
        except (rg.Refused, subprocess.CalledProcessError):
            return None                       # an archive that would ship other bytes: no record, and no release
        try:
            pins = rg.parse_pins(sh(repo or self.work, "git", "show", f"{sha}:requirements.txt"))
            measured = {"installed": {"image": bound(digest)["api"], "packages": sorted(
                [n, v] for n, v in rg.applicable_packages(pins).items())}}
        except (rg.Refused, subprocess.CalledProcessError):
            measured = {}
        (self.builds / f"{digest}.json").write_text(json.dumps({
            "inputs_digest": digest, "built_from_sha": sha, "repository": "seerxo/os", "recipe": "founder",
            "bootstrap": False, "attempt": 1, "built_at": NOW.isoformat(), "status": "ready",
            "images": bound(digest)} | measured))
        return digest

    def scope(self, sha):
        """The observation scope the host rebuilds for `sha` (rg.observation_scope) from the record and both locks."""
        record, _ = svc.read_build_record(self.builds, self.inputs_of(sha))
        running = json.loads(self.cfg.ledger.read_text())["last_sha"]
        return rg.observation_scope(record["installed"], self.inputs_of(sha),
                                    *(sh(self.work, "git", "show", f"{c}:requirements.txt") for c in (sha, running)))

    def push(self, force=False):
        sh(self.work, "git", "push", "-q", *(["--force"] if force else []), "origin", "main")

    def checks(self, sha):
        self.check_calls.append(sha)
        return {"passed": self.checks_pass, "summary": "fixture"}

    def review(self, packet):
        self.review_calls.append(packet["nonce"])
        if self.review_error:
            raise self.review_error
        out = {"verdict": self.verdict, "fingerprint": packet["fingerprint"], "findings": []}
        att = rg.attestation("codex", packet, out, NOW.isoformat())
        return {"attestation": att, "signature": rg.sign(rg.canonical(att), self.keys[self.review_key][0], rg.NS_REVIEW)}

    def tick(self, clock=None, checks=None):
        def tick_once():
            return svc.tick(self.cfg, now=NOW, clock=clock or (lambda: NOW), checks=checks or self.checks, review=self.review,
                            # not installed: as the host derives it (rg.check_known_vulnerabilities), admissible
                            collect_observations=lambda *args: osv_answer({"demo==0.9": ["GHSA-observed"]}))
        result = tick_once()
        if result.get("reason", "").startswith("dependency observations published"):
            path = self.cfg.outbox / result["observation"]
            policy = rg.load_policy(self.cfg.policy.read_bytes(), self.cfg.policy_sig.read_text(),
                                    self.keys["founder"][1])
            rg.import_dependency_observation_envelope(
                self.cfg.ledger, path.read_bytes(), gateway_key=policy["gateway_key"], host_id="host-1",
                repository=self.cfg.repository, branch=self.cfg.branch, now=NOW)
            result = tick_once()
        return result

    def host_verify(self, name):
        """What the production host does with the outbox entry, from its own clone (here: the work tree)."""
        raw = (self.cfg.outbox / f"{name}.json").read_bytes()
        sig = (self.cfg.outbox / f"{name}.sig").read_text()
        m = json.loads(raw)
        ledger = json.loads(self.cfg.ledger.read_text())
        policy = rg.load_policy(self.cfg.policy.read_bytes(), self.cfg.policy_sig.read_text(), self.keys["founder"][1])
        digest = self.inputs_of(m["sha"])
        record, _ = svc.read_build_record(self.builds, digest)
        facts = {"repository": "seerxo/os", "branch": "main", "sha": m["sha"],
                 "payload_digest": rg.payload_digest(rg.payload_listing(self.work, m["sha"])),
                 "changed_paths": rg.git_changed_paths(self.work, ledger["last_sha"], m["sha"]),
                 "ancestor_of_parent": True, "diff": rg.git_release_diff(self.work, ledger["last_sha"], m["sha"]),
                 "inputs_digest": digest, "build_record": record, "driver_bound": True, "driver_sha256": DRIVER,
                 "lock": sh(self.work, "git", "show", f"{m['sha']}:requirements.txt"),
                 "images_present": True, "anchored_images": True}
        return rg.verify_release(raw, sig, policy=policy, founder_key=self.keys["founder"][1], host_facts=facts,
                                 state=ledger, now=NOW)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_a_low_risk_commit_becomes_a_manifest_the_host_accepts(w):
    sha = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "SIGNED" and out["sha"] == sha
    assert w.host_verify(out["detail"])["sha"] == sha
    assert len(w.check_calls) == 1 and len(w.review_calls) == 1
    assert not w.cfg.founder_queue.exists()


def test_dependency_observation_collection_uses_current_pins_and_base_image_packages(w, monkeypatch):
    digest = "a" * 64
    locks = {"candidate": f"pip=={rg.APPROVED_PIP_UPGRADE} --hash=sha256:{digest}\n"
                          f"demo==1 --hash=sha256:{digest}\n",
             "running": f"demo==0.9 --hash=sha256:{digest}\n"}
    monkeypatch.setattr(rg, "git_blob_text", lambda _repo, sha, _path, _cap: locks[sha])
    seen = {}

    def collect(facts, now):
        seen.update(facts)
        return {"vulnerable": {"demo==1": ["GHSA-a"]}}

    monkeypatch.setattr(svc, "osv_evidence", collect)
    assert svc.collect_dependency_observations(w.cfg, "candidate", "running", None, NOW) == {
        "vulnerable": {"demo==1": ["GHSA-a"]}}
    assert seen["installed"]["packages"] == [["pip", rg.APPROVED_PIP_UPGRADE]]
    assert seen["pins"] == [["pip", rg.APPROVED_PIP_UPGRADE, ""], ["demo", "1", ""]]
    assert seen["pins_changed"] == [["demo", "0.9", "1"], ["pip", None, rg.APPROVED_PIP_UPGRADE]]
    # A recipe change observes what its founder-prepared api image measurably installs.
    svc.collect_dependency_observations(w.cfg, "candidate", "running", [["demo", "1"], ["pip", "26.3"]], NOW)
    assert seen["installed"]["packages"] == [["demo", "1"], ["pip", "26.3"]]


def test_the_unhashed_production_lock_is_observed_through_the_real_osv_query(w, monkeypatch):
    """The baseline's requirements.txt has no hashes: observing it (and E12 against it) must not need them."""
    locks = {"candidate": "demo==1.0\nwinonly==2 ; sys_platform == 'win32'\n", "running": "demo==0.9\n"}
    monkeypatch.setattr(rg, "git_blob_text", lambda _repo, sha, _path, _cap: locks[sha])
    asked = []

    def fetch(path, body):
        asked.append(body)
        return json.dumps({"results": [{"vulns": [{"id": "GHSA-x", "modified": "m"}]} if q["version"] == "0.9"
                                       else {} for q in body["queries"]]}).encode()

    real = svc.osv_evidence                       # its fetch is a bound default: pass the fake, never the network
    monkeypatch.setattr(svc, "osv_evidence", lambda facts, now: real(facts, now, fetch=fetch))
    out = svc.collect_dependency_observations(w.cfg, "candidate", "running", None, NOW)
    assert out["vulnerable"] == {"demo==0.9": ["GHSA-x"]} and out["source"] == rg.OSV_SOURCE
    assert sorted((q["package"]["name"], q["version"]) for q in asked[0]["queries"]) == [
        ("demo", "0.9"), ("demo", "1.0"), ("pip", "25.0.1"), ("winonly", "2")]


def test_the_same_commit_is_never_checked_or_reviewed_twice(w):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.tick()
    for _ in range(3):
        assert w.tick()["outcome"] == "ALREADY_DECIDED"
    assert len(w.check_calls) == 1 and len(w.review_calls) == 1               # no repeated model call


@pytest.mark.parametrize("files", [{"app/main.py": "x = 2\n"}, {"migrations/versions/a.py": "rev = 1\n"},
                                   {".github/workflows/ci.yml": "on: push\n"}, {"app/api_auth/__init__.py": "\n"}])
def test_a_high_risk_commit_is_queued_for_the_founder_never_signed(w, files):
    sha = w.commit("risky", **files)
    w.push()
    out = w.tick()
    assert out["outcome"] == "FOUNDER_REQUIRED" and out["queued"] is True
    assert not w.cfg.outbox.exists() or not list(w.cfg.outbox.iterdir())
    draft = json.loads(next(w.cfg.founder_queue.iterdir()).read_text())
    assert draft["sha"] == sha and draft["approver"] == "founder"


def test_failing_checks_stop_before_any_model_call(w):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.checks_pass = False
    assert w.tick()["outcome"] == "CHECKS_FAILED"
    assert w.review_calls == [] and (not w.cfg.outbox.exists() or not list(w.cfg.outbox.iterdir()))


@pytest.mark.parametrize("setup", [lambda w: setattr(w, "verdict", "REJECT"),
                                   lambda w: setattr(w, "review_key", "agent")])     # a forged reviewer signature
def test_a_rejected_or_forged_review_is_never_signed(w, setup):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    setup(w)
    assert w.tick()["outcome"] == "REVIEW_REFUSED"
    assert not w.cfg.outbox.exists() or not list(w.cfg.outbox.iterdir())


def test_an_unreachable_reviewer_is_retried_a_bounded_number_of_times(w):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.review_error = svc.ReviewNotAsked("signer socket missing")      # the model was certainly not asked
    outcomes = [w.tick()["outcome"] for _ in range(svc.MAX_ATTEMPTS + 2)]
    assert outcomes == ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"] * 2
    assert len(w.review_calls) == svc.MAX_ATTEMPTS and (not w.cfg.outbox.exists() or not list(w.cfg.outbox.iterdir()))


def test_a_rewritten_main_is_refused(w):
    sh(w.work, "git", "reset", "-q", "--hard", "HEAD")
    sh(w.work, "git", "checkout", "-q", "--orphan", "other")
    (w.work / "docs/HANDOFF.md").write_text("rewritten\n")
    sh(w.work, "git", "add", "-A")
    sh(w.work, "git", "commit", "-qm", "unrelated history")
    sh(w.work, "git", "push", "-q", "--force", "origin", "other:main")
    out = w.tick()
    assert out["outcome"] == "REFUSED" and "descend" in out["detail"] and w.check_calls == []


@pytest.mark.parametrize("ledger, why", [({"last_sequence": 0, "seen": []}, "not bootstrapped"),
                                         ({"last_sha": "x", "pending": "abc"}, "pending")])
def test_without_an_applied_release_or_with_a_pending_one_nothing_happens(w, ledger, why):
    w.cfg.ledger.write_text(json.dumps(ledger))
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "WAITING" and why in out["reason"] and w.check_calls == []


def test_nothing_new_is_idle(w):
    assert w.tick()["outcome"] == "IDLE" and w.check_calls == []


def test_a_tampered_policy_stops_the_gateway(w):
    w.cfg.policy.write_bytes(w.cfg.policy.read_bytes().replace(b'"auto_release":true', b'"auto_release":false'))
    with pytest.raises(rg.Refused, match="founder key"):
        w.tick()


def test_the_payload_listing_is_the_one_the_deploy_script_ships(w):
    deploy = (ROOT / "scripts/deploy-company-os.sh").read_text()
    line = next(l for l in deploy.splitlines() if l.startswith("PATHS="))
    assert tuple(line.split("=", 1)[1].strip('"').split()) == rg.DEPLOY_PATHS
    sha = w.commit("app", **{"app/main.py": "x = 3\n", "scripts/s.sh": "echo\n"})
    # The driver's own manifest loop, verbatim, over its own PATHS.
    loop = deploy[deploy.index("git -c core.quotePath=false ls-tree -r -z"):deploy.index('> "$TMP/main.sha256"')]
    shell = subprocess.run(["bash", "-c", f'set -euo pipefail; SHA="$1"; PATHS="{" ".join(rg.DEPLOY_PATHS)}"\n{loop}',
                            "_", sha], cwd=w.work, capture_output=True, text=True, check=True).stdout
    assert rg.payload_digest(shell) == rg.payload_digest(rg.payload_listing(w.work, sha))


def test_a_review_that_takes_longer_than_the_clock_skew_still_releases(w):
    # Review finding: `now` was fixed at the start of the tick, so a verdict issued 10 minutes later was "future-dated"
    # and the commit was refused for good.
    from datetime import timedelta
    later = NOW + timedelta(minutes=10)
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    real_review = w.review

    def slow_review(packet):
        out = {"verdict": "APPROVE", "fingerprint": packet["fingerprint"], "findings": []}
        att = rg.attestation("codex", packet, out, later.isoformat())
        w.review_calls.append(packet["nonce"])
        return {"attestation": att, "signature": rg.sign(rg.canonical(att), w.keys["reviewer"][0], rg.NS_REVIEW)}
    w.review = slow_review
    times = iter([later])
    out = w.tick(clock=lambda: next(times))
    assert out["outcome"] == "SIGNED"
    manifest = json.loads((w.cfg.outbox / f"{out['detail']}.json").read_text())
    assert manifest["issued_at"] == later.isoformat()


def test_after_a_rejection_the_next_candidate_on_the_same_base_goes_to_the_founder(w):
    # Review finding: a trivial new commit bought a fresh roll of the reviewer for the same diff.
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.verdict = "REJECT"
    assert w.tick()["outcome"] == "REVIEW_REFUSED"
    w.verdict = "APPROVE"
    w.commit("noop", **{"docs/other.md": "x\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "FOUNDER_REQUIRED" and "rejected" in out["detail"]
    assert not w.cfg.outbox.exists() or not list(w.cfg.outbox.iterdir())


@pytest.mark.parametrize("content", ["[]", "{not json", '{"done": []}'])
def test_a_malformed_state_file_refuses_instead_of_crashing(w, content):
    w.cfg.state.write_text(content)
    with pytest.raises(rg.Refused, match="state"):
        w.tick()


def test_ticks_are_serialised_by_a_lock(w):
    import fcntl
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    held = []

    def checks(sha):
        with open(w.cfg.state.with_name(w.cfg.state.name + ".lock"), "a") as other:
            with pytest.raises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.append(sha)
        return {"passed": True}
    w.tick(checks=checks)
    assert held


@pytest.mark.parametrize("report, why", [
    (dict(ok=False, problem="worker: running image differs"), "not exactly the recorded release"),
    (dict(pending=True), "not exactly the recorded release"),
    (dict(at=NOW - timedelta(hours=1)), "stale"),
    (dict(at=NOW + timedelta(minutes=5)), "stale"),                         # future-dated
    (dict(at=NOW.replace(tzinfo=None)), "malformed"),                       # naive time
    ("missing", "not verified by the host"),
    ("other", "not exactly the recorded release"),
    ("no-host", "names no host"),
], ids=["not-ok", "pending", "stale", "future", "naive-time", "missing", "other", "no-host"])
def test_no_prepare_unless_verified_prod(w, report, why):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    if report == "missing":
        (w.tmp / "identity.json").unlink()
    elif report == "other":
        w.report("9" * 40)
    elif report == "no-host":
        w.report(w.base)
        identity = json.loads((w.tmp / "identity.json").read_text())
        (w.tmp / "identity.json").write_text(json.dumps({k: v for k, v in identity.items() if k != "host_id"}))
    else:
        w.report(w.base, **report)
    out = w.tick()
    assert out["outcome"] == "WAITING" and why in out["reason"]
    state = w.tmp / "state.json"
    assert not state.exists() or not json.loads(state.read_text()).get("attempts")    # no attempt consumed
    assert w.check_calls == [] and w.review_calls == []
    assert json.loads((w.tmp / "identity.json").read_text()) if report != "missing" else True   # never rewritten


def test_a_docs_only_tip_on_top_of_unreleased_backend_changes_is_judged_on_the_whole_delta(w):
    w.commit("backend", **{"app/main.py": "x = 2\n"})
    w.commit("migration", **{"migrations/versions/a.py": "rev = 1\n"})
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})                         # the newest commit is docs-only
    w.push()
    out = w.tick()
    assert out["outcome"] == "FOUNDER_REQUIRED"
    draft = json.loads(next(w.cfg.founder_queue.iterdir()).read_text())
    assert draft["parent_sha"] == w.base                                       # from the verified baseline
    assert {"app/main.py", "migrations/versions/a.py", "docs/HANDOFF.md"} <= set(draft["changed_paths"])


@pytest.mark.parametrize("where", ["sign", "outbox", "founder_queue"])
def test_a_failure_after_the_review_is_bounded_and_never_reruns_the_model_unboundedly(w, monkeypatch, where):
    # Anything that fails after checks and review (signing, the outbox or founder-queue write) must count as an
    # attempt that was recorded BEFORE the model was asked, so it is bounded by MAX_ATTEMPTS.
    files = {"docs/HANDOFF.md": "new\n"} if where != "founder_queue" else {"app/main.py": "x = 2\n"}
    w.commit("change", **files)
    w.push()
    if where == "sign":
        real = rg.sign
        monkeypatch.setattr(svc.rg, "sign", lambda data, key, ns: (_ for _ in ()).throw(OSError("hsm gone"))
                            if ns == rg.NS_RELEASE else real(data, key, ns))
    else:
        getattr(w.cfg, where).parent.mkdir(parents=True, exist_ok=True)
        getattr(w.cfg, where).write_text("not a directory")
    outcomes = []
    for _ in range(svc.MAX_ATTEMPTS + 2):
        try:
            outcomes.append(w.tick()["outcome"])
        except Exception as error:                # an escaping error is acceptable only if it was counted first
            outcomes.append(type(error).__name__)
    assert len(w.review_calls) <= svc.MAX_ATTEMPTS, outcomes
    assert outcomes[-1] == "GIVEN_UP", outcomes
    assert json.loads(w.cfg.state.read_text())["attempts"]


def test_the_gateway_refuses_a_commit_whose_archive_differs_from_the_reviewed_bytes(w):
    sha = w.commit("subject becomes code", **{".gitattributes": "app/main.py export-subst\n",
                                              "app/main.py": "$Format:%s$\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "REFUSED" and "hashed payload" in out["detail"] and out["sha"] == sha
    assert w.check_calls == [] and w.review_calls == []                     # decided before any check or model call



@pytest.mark.parametrize("error", [TimeoutError("read timed out"), RuntimeError("review signer answered HTTP 502"),
                                   ConnectionResetError("reset after send")])
def test_an_unknown_review_outcome_counts_as_a_rejection_on_that_base(w, error):
    # The signer may have asked the model (and an answer may exist) before the transport failed: retrying would be a
    # fresh reviewer roll. The commit is decided, and later candidates on the same base go to the founder.
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.review_error = error
    assert w.tick()["outcome"] == "REVIEW_UNKNOWN"
    assert w.tick()["outcome"] == "ALREADY_DECIDED" and len(w.review_calls) == 1
    w.review_error = None
    w.commit("docs again", **{"docs/HANDOFF.md": "newer\n"})
    w.push()
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"


@pytest.mark.parametrize("status, kind", [(503, "not asked"), (400, "not asked"), (403, "not asked"),
                                          (409, "not asked"), (502, "unknown"), (500, "unknown")])
def test_signer_statuses_are_classified(monkeypatch, w, status, kind):
    class Resp:
        def __init__(self):
            self.status = status

        def read(self):
            return b"{}"

    class Conn:
        def __init__(self, *a, **k):
            pass

        def connect(self):
            pass

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return Resp()

        def close(self):
            pass
    monkeypatch.setattr(svc, "_UnixConnection", Conn)
    packet = rg.review_packet("seerxo/os", w.base, w.base, "", "ab" * 16, payload_digest="cd" * 32)
    expected = svc.ReviewNotAsked if kind == "not asked" else RuntimeError
    with pytest.raises(expected) as raised:
        svc.default_review(w.cfg, packet)
    assert (type(raised.value) is svc.ReviewNotAsked) == (kind == "not asked")


def test_a_missing_signer_socket_means_the_review_was_not_asked(w):
    packet = rg.review_packet("seerxo/os", w.base, w.base, "", "ab" * 16, payload_digest="cd" * 32)
    with pytest.raises(svc.ReviewNotAsked):
        svc.default_review(w.cfg, packet)                               # tmp/signer.sock does not exist


def test_gateway_state_is_fsynced_with_its_directory(w, monkeypatch):
    synced = []
    real = os.fsync

    def fsync(fd):
        synced.append(os.fstat(fd).st_mode)
        real(fd)
    monkeypatch.setattr(svc.os, "fsync", fsync)
    w.tick()
    import stat as st
    assert any(st.S_ISREG(m) for m in synced) and any(st.S_ISDIR(m) for m in synced)


# --------------------------------------------------------------------------- V1 integration: gateway seams

def test_the_gateway_verifies_acknowledgements_without_the_root_ledger_lock(w, monkeypatch):
    """The gateway user can neither open the root-only lock nor write the ledger: it only reads."""
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    first = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review,
                     collect_observations=lambda *args: osv_answer({}))
    path = w.cfg.outbox / first["observation"]
    policy = rg.load_policy(w.cfg.policy.read_bytes(), w.cfg.policy_sig.read_text(), w.keys["founder"][1])
    rg.import_dependency_observation_envelope(w.cfg.ledger, path.read_bytes(), gateway_key=policy["gateway_key"],
                                              host_id="host-1", repository="seerxo/os", branch="main", now=NOW)

    def root_only(_ledger):
        raise AssertionError("the gateway must not take the ledger lock")
    monkeypatch.setattr(rg, "_locked", root_only)
    out = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review)
    assert out["outcome"] == "SIGNED" and not path.exists()


@pytest.mark.parametrize("crash_at", ["save", "unlink", "dir-fsync"])
def test_crash_saving_ack_keeps_envelope(w, monkeypatch, crash_at):
    """The acknowledged envelope is the gateway's only receipt until the state holding it is saved. A crash at any
    boundary of the handoff (before the save, between save and unlink, after the unlink) restarts into the same
    receipt: no new observation, no reviewer call before it, and the signed evidence binds the original envelope."""
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    first = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review,
                     collect_observations=lambda *args: osv_answer({}))
    path = w.cfg.outbox / first["observation"]
    envelope_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    policy = rg.load_policy(w.cfg.policy.read_bytes(), w.cfg.policy_sig.read_text(), w.keys["founder"][1])
    rg.import_dependency_observation_envelope(w.cfg.ledger, path.read_bytes(), gateway_key=policy["gateway_key"],
                                              host_id="host-1", repository="seerxo/os", branch="main", now=NOW)
    real_write, real_unlink, real_open = svc._write_json, Path.unlink, os.open

    def write(target, data):
        if crash_at == "save" and isinstance(data, dict) and "observed_candidate" in data:
            raise OSError("crash")
        return real_write(target, data)

    def unlink(self, *args, **kwargs):
        if crash_at == "unlink" and self == path:
            raise OSError("crash")
        return real_unlink(self, *args, **kwargs)

    def open_(name, flags, *args, **kwargs):
        if crash_at == "dir-fsync" and Path(name) == path.parent and flags == os.O_RDONLY:
            raise OSError("crash")
        return real_open(name, flags, *args, **kwargs)
    monkeypatch.setattr(svc, "_write_json", write)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(svc.os, "open", open_)
    with pytest.raises(OSError):
        svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review)
    assert w.review_calls == []
    saved = json.loads(w.cfg.state.read_text()).get("observed_candidate")
    assert path.exists() == (crash_at != "dir-fsync")              # the receipt survives in the envelope or the state
    assert (saved is None) == (crash_at == "save")
    monkeypatch.setattr(svc, "_write_json", real_write)                # restart: the real calls again
    monkeypatch.setattr(Path, "unlink", real_unlink)
    monkeypatch.setattr(svc.os, "open", real_open)
    out = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review,
                   collect_observations=lambda *args: pytest.fail("no new observation after a crash"))
    assert out["outcome"] == "SIGNED" and not path.exists()
    final = json.loads(w.cfg.state.read_text())["observed_candidate"]
    assert final["envelope_sha256"] == envelope_sha256 and (saved is None or saved == final)   # same receipt
    m = json.loads((w.cfg.outbox / f"{out['detail']}.json").read_text())
    assert m["evidence"]["dependencies"]["envelope_sha256"] == envelope_sha256


def test_an_unfinished_host_write_makes_the_gateway_wait_not_fail(w):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    first = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review,
                     collect_observations=lambda *args: osv_answer({}))
    path = w.cfg.outbox / first["observation"]
    policy = rg.load_policy(w.cfg.policy.read_bytes(), w.cfg.policy_sig.read_text(), w.keys["founder"][1])
    rg.import_dependency_observation_envelope(w.cfg.ledger, path.read_bytes(), gateway_key=policy["gateway_key"],
                                              host_id="host-1", repository="seerxo/os", branch="main", now=NOW)
    rg._append_history(w.cfg.ledger, {"event": rg.OBSERVATION_EVENT, "phase": "prepare",
                                      "observations_sha256": "a" * 64})      # the host stopped after `prepare`
    out = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review)
    assert out["outcome"] == "WAITING" and path.exists() and w.review_calls == []


def test_an_oversized_review_request_is_decided_once_before_any_check_or_reviewer_call(w, monkeypatch):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n" * 2000})          # ~8 KB of diff
    w.push()
    asked, real = [], rg.reasoner_request_fits
    monkeypatch.setattr(rg, "MAX_REASONER_BODY", 4096)        # the real measurement, against a lower limit
    monkeypatch.setattr(rg, "reasoner_request_fits",
                        lambda packet, provider, timeout_s: asked.append((provider, timeout_s)) or real(
                            packet, provider, timeout_s))
    out = w.tick()
    assert out["outcome"] == "REFUSED" and "request limit" in out["detail"]
    assert asked == [(rg.REVIEW_PROVIDER, rg.REVIEW_TIMEOUT_S)]
    for _ in range(3):
        assert w.tick()["outcome"] == "ALREADY_DECIDED"
    assert w.review_calls == [] and w.check_calls == [] and not json.loads(w.cfg.state.read_text()).get("rejected_on")


def test_the_gateway_preflight_measures_the_signers_own_provider_and_timeout():
    from app import review_signer
    assert (review_signer.REVIEW_PROVIDER, review_signer.REVIEW_TIMEOUT_S) == (rg.REVIEW_PROVIDER, rg.REVIEW_TIMEOUT_S)
    assert svc.REVIEW_TIMEOUT_S == rg.REVIEW_TIMEOUT_S


def test_a_re_prepared_recipe_build_is_observed_again_before_review(w):
    sha = w.commit("lock", **{"requirements.txt": f"demo==1.0 --hash=sha256:{'a' * 64}\n"})
    w.push()
    digest = w.inputs_of(sha)
    path = w.builds / f"{digest}.json"

    def founder_record(packages):
        record = json.loads(path.read_text()) | {"recipe": "founder", "installed": {
            "image": bound(digest)["api"], "packages": packages}}
        path.write_text(json.dumps(record))
    founder_record([["demo", "1.0"], ["pip", "25.0.1"]])
    observed = []

    def tick():
        return svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review,
                        collect_observations=lambda cfg, sha, running, installed, now: observed.append(installed)
                        or osv_answer({}))

    def acknowledge(out):
        policy = rg.load_policy(w.cfg.policy.read_bytes(), w.cfg.policy_sig.read_text(), w.keys["founder"][1])
        rg.import_dependency_observation_envelope(
            w.cfg.ledger, (w.cfg.outbox / out["observation"]).read_bytes(), gateway_key=policy["gateway_key"],
            host_id="host-1", repository="seerxo/os", branch="main", now=NOW)
    acknowledge(tick())
    founder_record([["demo", "1.0"], ["extra", "2"], ["pip", "25.0.1"]])     # the founder ran prepare --retry
    again = tick()
    assert again["reason"].startswith("dependency observations published") and w.review_calls == []
    assert observed == [[["demo", "1.0"], ["pip", "25.0.1"]], [["demo", "1.0"], ["extra", "2"], ["pip", "25.0.1"]]]


def test_an_expired_cached_observation_is_refreshed_before_any_check_or_review(w):
    """A recipe-neutral candidate's acknowledged OSV answer is reused only inside the freshness window: past it, the
    gateway publishes a new signed envelope instead of checking, reviewing or signing, and signs the refreshed one."""
    sha = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    policy = rg.load_policy(w.cfg.policy.read_bytes(), w.cfg.policy_sig.read_text(), w.keys["founder"][1])

    def observe(cfg, sha, running, installed, now):
        return {"source": rg.OSV_SOURCE, "queried_at": now.isoformat(), "response_sha256": "d" * 64,
                "vulnerable": {"old==1": ["GHSA-old"]} if now == NOW else {}}

    def step(at):
        def review(packet):
            out = {"verdict": "APPROVE", "fingerprint": packet["fingerprint"], "findings": []}
            att = rg.attestation("codex", packet, out, at.isoformat())
            w.review_calls.append(packet["nonce"])
            return {"attestation": att, "signature": rg.sign(rg.canonical(att), w.keys["reviewer"][0], rg.NS_REVIEW)}
        return svc.tick(w.cfg, now=at, clock=lambda: at, checks=w.checks, review=review, collect_observations=observe)

    def acknowledge(out, at):
        rg.import_dependency_observation_envelope(
            w.cfg.ledger, (w.cfg.outbox / out["observation"]).read_bytes(), gateway_key=policy["gateway_key"],
            host_id="host-1", repository=w.cfg.repository, branch=w.cfg.branch, now=at)

    acknowledge(step(NOW), NOW)                       # observed and acknowledged, then nothing ran for a day
    later = NOW + timedelta(seconds=rg.MAX_LIFETIME_S + 60)
    w.report(w.base, at=later)
    out = step(later)
    assert out["reason"].startswith("dependency observations published")
    assert w.check_calls == [] and w.review_calls == []
    acknowledge(out, later)
    signed = step(later)
    assert signed["outcome"] == "SIGNED" and len(w.review_calls) == 1
    evidence = json.loads((w.cfg.outbox / f"{signed['detail']}.json").read_text())["evidence"]["dependencies"]
    assert evidence["queried_at"] == later.isoformat()
    assert rg.verify_observation_receipt(w.cfg.ledger, sha, evidence, later, w.scope(sha))["queried_at"] \
        == later.isoformat()
    assert rg.committed_dependency_observations(w.cfg.ledger) == {"old==1": ["GHSA-old"]}   # cumulative
    with pytest.raises(rg.Refused, match="stale or future-dated"):
        rg.verify_observation_receipt(w.cfg.ledger, sha, evidence, later + timedelta(seconds=rg.MAX_LIFETIME_S + 60),
                                      w.scope(sha))


def test_osv_scope_is_measured(w, monkeypatch):
    """E12: a recipe-neutral candidate reusing the running images is observed over what the api image measurably
    installs (its founder record), every pin and replaced versions; the signed envelope names that exact scope."""
    sha = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})   # same image inputs: the running images are reused
    w.push()
    record_path = w.builds / f"{w.base_inputs}.json"
    record = json.loads(record_path.read_text())
    record["installed"]["packages"] = sorted([*record["installed"]["packages"], ["measured-only", "3"]])
    record_path.write_text(json.dumps(record))
    asked = []

    def fetch(path, body):
        asked.extend((q["package"]["name"], q["version"]) for q in body["queries"])
        return json.dumps({"results": [{} for _ in body["queries"]]}).encode()
    real = svc.osv_evidence
    monkeypatch.setattr(svc, "osv_evidence", lambda facts, now: real(facts, now, fetch=fetch))
    out = svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=w.checks, review=w.review)
    assert out["reason"].startswith("dependency observations published")
    assert asked == [("demo", "1"), ("measured-only", "3"), ("pip", "25.0.1")]
    statement, _ = rg._observation_envelope_file((w.cfg.outbox / out["observation"]).read_bytes())
    envelope = json.loads(statement)
    assert {k: envelope[k] for k in rg.OBSERVATION_SCOPE_FIELDS} == {
        "image": w.bound["api"], "inputs_digest": w.base_inputs,
        "queries_sha256": hashlib.sha256(rg.canonical(asked)).hexdigest()}
    assert sha == envelope["candidate_sha"]


def test_reuse_needs_inventory(w):
    """Reused running images without the founder's measured inventory: wait, no attempt, check, review or envelope."""
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    record_path = w.builds / f"{w.base_inputs}.json"
    record_path.write_text(json.dumps({k: v for k, v in json.loads(record_path.read_text()).items() if k != "installed"}))
    out = w.tick()
    assert out["outcome"] == "WAITING" and "measured inventory" in out["reason"]
    assert w.check_calls == [] and w.review_calls == [] and not list(w.cfg.outbox.glob("*.observation.json"))
    assert "attempts" not in json.loads(w.cfg.state.read_text())


# --------------------------------------------------------------------------- one outstanding release at a time

def test_a_signed_release_holds_later_candidates_until_the_host_can_no_longer_admit_it(w):
    m = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    name = w.tick()["detail"]
    n = w.commit("docs 2", **{"docs/HANDOFF.md": "newer\n"})
    w.push()
    held = w.tick()
    assert held["outcome"] == "WAITING" and f"a signed release ({name}.json) for {m}" in held["reason"]
    assert not list(w.cfg.outbox.glob("*.observation.json")) and n not in json.loads(w.cfg.state.read_text())["attempts"]
    ledger, state, path = json.loads(w.cfg.ledger.read_text()), svc._read_state(w.cfg.state), w.cfg.outbox / f"{name}.json"

    def wait(now=NOW, ledger=ledger, head=n):
        return svc._outstanding(w.cfg, state, ledger, head, now)[0]
    end = NOW + svc.MANIFEST_LIFETIME + timedelta(seconds=rg.CLOCK_SKEW_S)
    assert wait(end - timedelta(seconds=1)) and wait(end) is None                    # expired, skew included
    assert wait(head=m) is None                                                       # its own commit never waits
    assert wait(ledger=ledger | {"last_sequence": 7}) is None     # applied, or reconciled (every outcome lifts the floor)
    assert wait(ledger=ledger | {"last_sha": "f" * 40}) is None                       # recovered or rebased elsewhere
    raw = path.read_bytes()
    path.unlink()                                                                     # rejected: moved out of the outbox
    assert wait() is None
    path.write_bytes(b"{")
    assert "unreadable queued release" in wait()                                    # fail closed, the file named
    path.write_bytes(raw)
    assert wait()
    rg.write_dependency_observations(w.cfg.ledger, {"other==9": ["GHSA-x"]})        # its receipt can never verify again
    assert wait() is None


def test_a_founder_draft_holds_later_candidates_until_its_receipt_goes_stale(w):
    m = w.commit("risky", **{"app/main.py": "x = 2\n"})
    w.push()
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"
    state = svc._read_state(w.cfg.state)
    entry, = state["awaiting"]
    assert entry["sha"] == m and entry["approver"] == "founder"
    n = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    ledger, draft = json.loads(w.cfg.ledger.read_text()), next(w.cfg.founder_queue.iterdir())
    end = rg._ts(entry["queried_at"]) + timedelta(seconds=rg.MAX_LIFETIME_S + rg.CLOCK_SKEW_S)
    assert rg._ts(json.loads(draft.read_text())["expires_at"]) < end    # a re-dated founder copy still cannot outlive it
    raw = draft.read_bytes()
    draft.unlink()
    assert "a founder draft for" in svc._outstanding(w.cfg, state, ledger, n, end - timedelta(seconds=1))[0]
    assert svc._outstanding(w.cfg, state, ledger, n, end) == (None, [])              # stale: resolved and pruned
    draft.write_bytes(raw)                                                            # state written before this change
    assert "a founder draft (" in svc._outstanding(w.cfg, {}, ledger, n, NOW)[0]
    assert svc._outstanding(w.cfg, state | {"awaiting": [{"sha": n}]}, ledger, m, NOW) == (None, [])  # inadmissible
    reviews, held = len(w.review_calls), w.tick()
    assert held["outcome"] == "WAITING" and "a founder draft" in held["reason"] and len(w.review_calls) == reviews


def test_a_recipe_change_that_cannot_change_the_images_is_refused_before_it_is_observed(w):
    sha = w.commit("in only", **{"requirements.in": "demo\n"})
    w.push()
    out = w.tick()
    assert out["outcome"] == "REFUSED" and out["detail"] == rg.RECIPE_REUSE
    assert w.check_calls == w.review_calls == [] and not list(w.cfg.outbox.glob("*.observation.json"))
    assert "attempts" not in json.loads(w.cfg.state.read_text()) and w.tick()["outcome"] == "ALREADY_DECIDED"
    assert w.inputs_of(sha) == w.base_inputs


def test_old_or_vanished_queue_entries_never_wedge_the_gateway(w, monkeypatch):
    """Drafts are never deleted: one of an older shape, or one with no usable receipt, can never be admitted and does
    not hold N. An entry the host moves away while the gateway scans is skipped, as the host skips it."""
    n = w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    ledger = json.loads(w.cfg.ledger.read_text())
    w.cfg.founder_queue.mkdir()
    old = {"sha": "a" * 40, "parent_sha": "b" * 40, "sequence": 3, "approver": "founder",
           "evidence": {"dependencies": {"envelope_sha256": "c" * 64}}}
    (w.cfg.founder_queue / "000003-old.json").write_text(json.dumps(old))
    (w.cfg.founder_queue / "000007-noreceipt.json").write_text(json.dumps(
        old | {"sequence": 7, "parent_sha": w.base, "expires_at": "x"}))
    assert svc._outstanding(w.cfg, {}, ledger, n, NOW) == (None, [])
    real = os.lstat
    monkeypatch.setattr(svc.os, "lstat", lambda p, *a: (_ for _ in ()).throw(FileNotFoundError(p))
                        if str(p).endswith("old.json") else real(p, *a))
    assert svc._outstanding(w.cfg, {}, ledger, n, NOW) == (None, [])
