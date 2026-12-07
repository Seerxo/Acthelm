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
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import release_gateway as rg, release_gateway_service as svc, release_host as host

pytestmark = pytest.mark.skipif(not (shutil.which("ssh-keygen") and shutil.which("git")), reason="needs git, ssh-keygen")

ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
DRIVER = "ef" * 32


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def bound(sha: str) -> dict:
    """The four bound image IDs a build of `sha` produces, one per component, content addressed."""
    return {c: "sha256:" + hashlib.sha256(f"{sha}:{c}".encode()).hexdigest() for c in rg.BOUND}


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
            target.write_text("\n")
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
        self.osv_calls, self.osv_error, self.packets = [], None, []
        self.provenance_calls, self.provenance_error = [], None

    def report(self, last_sha, ok=True, pending=False, at=None, problem=None):
        """The host's identity verdict as root writes it; the gateway only reads it."""
        (self.tmp / "identity.json").write_text(json.dumps({
            "checked_at": (at or NOW).isoformat(), "ok": ok, "problem": problem, "last_sha": last_sha,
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
        """What root's `prepare` writes: a ready build record for exactly this commit's image inputs. Image IDs are
        addressed by those inputs, so two commits with the same tree name the same four images (as production does)."""
        try:
            digest = self.inputs_of(sha, repo)
        except (rg.Refused, subprocess.CalledProcessError):
            return None                       # an archive that would ship other bytes: no record, and no release
        (self.builds / f"{digest}.json").write_text(json.dumps({
            "inputs_digest": digest, "built_from_sha": sha, "repository": "seerxo/os", "recipe": "fixture",
            "bootstrap": False, "attempt": 1, "built_at": NOW.isoformat(), "status": "ready",
            "images": bound(digest)}))
        return digest

    def push(self, force=False):
        sh(self.work, "git", "push", "-q", *(["--force"] if force else []), "origin", "main")

    def checks(self, sha):
        self.check_calls.append(sha)
        return {"passed": self.checks_pass, "summary": "fixture"}

    def osv(self, facts, now):
        self.osv_calls.append(facts["sha"])
        if self.osv_error:
            raise self.osv_error
        return {"source": "api.osv.dev", "queried_at": now.isoformat(), "response_sha256": "ab" * 32,
                "vulnerable": {"a==0.9": ["GHSA-x"]}}

    def provenance(self, lock_text, now):
        """The gateway's PyPI check with every lock hash taken as published (provenance_evidence is tested offline in
        tests/test_verify_lock_hashes.py)."""
        self.provenance_calls.append(lock_text)
        if self.provenance_error:
            raise self.provenance_error
        hashes = [{"digests": {"sha256": h}} for _, hs in rg.parse_lock(lock_text) for h in hs]
        return svc.provenance_evidence(lock_text, now, lambda name, version: json.dumps({
            "info": {"name": name, "version": version}, "urls": hashes}).encode())

    def review(self, packet):
        self.review_calls.append(packet["nonce"])
        self.packets.append(packet)
        if self.review_error:
            raise self.review_error
        out = {"verdict": self.verdict, "fingerprint": packet["fingerprint"], "findings": []}
        att = rg.attestation("codex", packet, out, NOW.isoformat())
        return {"attestation": att, "signature": rg.sign(rg.canonical(att), self.keys[self.review_key][0], rg.NS_REVIEW)}

    def sync_observations(self):
        host.sync_dependency_observations(
            SimpleNamespace(
                ledger=self.cfg.ledger,
                inboxes=[self.cfg.outbox],
            ),
            self.keys["gateway"][1],
        )

    def tick(self, clock=None, now=NOW, auto_ack=True):
        def run():
            return svc.tick(
                self.cfg, now=now,
                clock=clock or (lambda: now),
                checks=self.checks, review=self.review,
                osv=self.osv, provenance=self.provenance,
            )

        if not auto_ack:
            return run()

        publish = svc.publish_dependency_observations

        def publish_and_sync(cfg, known):
            publish(cfg, known)
            self.sync_observations()

        with patch.object(
            svc,
            "publish_dependency_observations",
            publish_and_sync,
        ):
            return run()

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
                 "images_present": True, "anchored_images": True,
                 "requirements": {k: sh(self.work, "git", "show", f"{c}:requirements.txt") + "\n"
                                  for k, c in (("running", ledger["last_sha"]), ("release", m["sha"]))}}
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
    assert "dependencies" not in w.packets[0] and w.osv_calls == []   # unchanged recipe: running format, no OSV
    assert w.provenance_calls == []                                    # ...and no PyPI query (#112 itself, too)
    assert not w.cfg.founder_queue.exists()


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
    assert w.review_calls == [] and not w.cfg.outbox.exists()


@pytest.mark.parametrize("setup", [lambda w: setattr(w, "verdict", "REJECT"),
                                   lambda w: setattr(w, "review_key", "agent")])     # a forged reviewer signature
def test_a_rejected_or_forged_review_is_never_signed(w, setup):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    setup(w)
    assert w.tick()["outcome"] == "REVIEW_REFUSED"
    assert not w.cfg.outbox.exists()


def test_an_unreachable_reviewer_is_retried_a_bounded_number_of_times(w):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    w.review_error = svc.ReviewNotAsked("signer socket missing")      # the model was certainly not asked
    outcomes = [w.tick()["outcome"] for _ in range(svc.MAX_ATTEMPTS + 2)]
    assert outcomes == ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"] * 2
    assert len(w.review_calls) == svc.MAX_ATTEMPTS and not w.cfg.outbox.exists()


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
    out = svc.tick(w.cfg, now=NOW, clock=lambda: next(times), checks=w.checks, review=w.review)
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
    svc.tick(w.cfg, now=NOW, clock=lambda: NOW, checks=checks, review=w.review)
    assert held


@pytest.mark.parametrize("report, why", [
    (dict(ok=False, problem="worker: running image differs"), "not exactly the recorded release"),
    (dict(pending=True), "not exactly the recorded release"),
    (dict(at=NOW - timedelta(hours=1)), "stale"),
    (dict(at=NOW + timedelta(minutes=5)), "stale"),                         # future-dated
    (dict(at=NOW.replace(tzinfo=None)), "malformed"),                       # naive time
    ("missing", "not verified by the host"),
    ("other", "not exactly the recorded release"),
])
def test_the_gateway_prepares_nothing_unless_the_host_verified_production_identity(w, report, why):
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()
    if report == "missing":
        (w.tmp / "identity.json").unlink()
    elif report == "other":
        w.report("9" * 40)
    else:
        w.report(w.base, **report)
    out = w.tick()
    assert out["outcome"] == "WAITING" and why in out["reason"]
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
    packet = rg.review_packet("seerxo/os", w.base, w.base, "", "ab" * 16)
    expected = svc.ReviewNotAsked if kind == "not asked" else RuntimeError
    with pytest.raises(expected) as raised:
        svc.default_review(w.cfg, packet)
    assert isinstance(raised.value, svc.ReviewNotAsked) == (kind == "not asked")
    assert isinstance(raised.value, svc.SignerUnavailable) == (status == 503)   # only 503 waits uncounted


def test_a_missing_signer_socket_means_the_review_was_not_asked(w):
    packet = rg.review_packet("seerxo/os", w.base, w.base, "", "ab" * 16)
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


# --------------------------------------------------------------------------- dependency evidence (R-ev)

DOCKERFILE = "FROM python:3.12-slim AS api\nRUN pip install --no-compile --require-hashes -r requirements.txt\n"
HASH = " \\\n    --hash=sha256:" + "ab" * 32                  # a release lock must be hash-pinned (rg.parse_pins)


def running_lock(w):
    """Production runs a commit with a real lock and the evidenced install line (the fixture base has neither)."""
    sha = w.commit("lock", **{"requirements.txt": "a==0.9\n", "Dockerfile": DOCKERFILE})
    w.push()
    inputs = w.inputs_of(sha)
    w.cfg.ledger.write_text(json.dumps(json.loads(w.cfg.ledger.read_text()) | {
        "last_sha": sha, "bound_inputs": inputs, "bound_images": bound(inputs)}))
    state = rg.read_ledger(w.cfg.ledger)

    rg.history_path(w.cfg.ledger).write_bytes(
        rg.canonical({
            "event": "bootstrap",
            "sha": sha,
            "sequence": state["last_sequence"],
            "policy_version": state["min_policy_version"],
        }) + bytes([10])
    )

    w.report(sha)
    return sha


def bump(w, lock=f"a==1.0{HASH}\n", dockerfile=DOCKERFILE, packages=(("a", "1.0"), ("pip", "25.0.1"))):
    """A candidate that changes the lock; root measured `packages` in its api image (None: an old-bundle record)."""
    sha = w.commit("bump", **{"requirements.txt": lock, "Dockerfile": dockerfile})
    w.push()
    digest = w.inputs_of(sha)
    path = w.builds / f"{digest}.json"
    record = json.loads(path.read_text()) | {"recipe": "founder"}     # what a founder prepare writes
    if packages is not None:
        record["installed"] = {"image": record["images"]["api"], "packages": sorted(map(list, packages))}
    path.write_text(json.dumps(record))
    return sha


def test_deps_tick_ok(w):
    running = running_lock(w)
    sha = bump(w)
    out = w.tick()
    assert out["outcome"] == "FOUNDER_REQUIRED" and w.osv_calls == [sha]
    draft = json.loads(next(w.cfg.founder_queue.iterdir()).read_text())
    d = draft["evidence"]["dependencies"]
    assert w.packets[0]["dependencies"] == d and rg.valid_packet(w.packets[0])
    assert d["pins_changed"] == [["a", "0.9", "1.0"]] and d["installed"]["image"] == draft["images"]["api"]
    assert d["install"]["status"] == "ready" and "command" not in d["install"]
    raw = rg.canonical(draft)                       # the founder signs the queued draft; the host verifies it
    w.cfg.outbox.mkdir(exist_ok=True)
    (w.cfg.outbox / "x.json").write_bytes(raw)
    (w.cfg.outbox / "x.sig").write_text(rg.sign(raw, w.keys["founder"][0], rg.NS_RELEASE))
    assert w.host_verify("x")["sha"] == sha and running != sha


def test_deps_missing_foreign(w):
    """prepare is the only place that measures: a record with no inventory, or one built from another commit, is a
    FOUNDER_ACTION_REQUIRED naming `prepare --founder` (not counted, not final: after prepare the same commit goes on)."""
    running_lock(w)
    sha = bump(w, packages=None)
    path = w.builds / f"{w.inputs_of(sha)}.json"
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and f"prepare --founder {sha}" in out["reason"]
    assert w.check_calls == [] and w.osv_calls == [] and sha not in json.loads(w.cfg.state.read_text()).get("done", {})
    assert sha not in json.loads(w.cfg.state.read_text()).get("attempts", {})        # not counted
    record = json.loads(path.read_text())
    measured = {"installed": {"image": record["images"]["api"], "packages": [["a", "1.0"], ["pip", "25.0.1"]]}}
    path.write_text(json.dumps(record | measured | {"built_from_sha": "9" * 40}))
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and "another commit" in out["reason"] and w.check_calls == []
    path.write_text(json.dumps(record | measured))
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"                  # the record prepare wrote proceeds


def test_deps_failed_build(w):
    """r112fix4 rehearsal: a refused inventory stored only status failed and the gateway kept saying the host was
    preparing. A failed record is FOUNDER_ACTION_REQUIRED with its recorded reason (not counted, not final)."""
    running_lock(w)
    sha = bump(w, packages=None)
    path = w.builds / f"{w.inputs_of(sha)}.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"status": "failed",
                                                              "problem": "the api image inventory failed: .pth"}))
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and ".pth" in out["reason"]
    assert "prepare --retry" in out["reason"]
    assert w.check_calls == [] and sha not in json.loads(w.cfg.state.read_text()).get("done", {})


def test_realistic_113_packet():
    """r112fix4 rehearsal: evidence can push a packet past company-reasoner's request limit. A #113-shaped packet
    (51 pins x 22 hashes as a lock diff, the measured evidence) is measured the way the signer sends it and fits with a
    wide margin (the real b644714..47b8461 request measured 125,456 bytes on 2026-12-03)."""
    from app import reasoner
    assert rg.REASONER_MAX_BODY == reasoner.MAX_BODY                    # the gateway measures against the real limit
    lock = "".join(f"pkg-{i}==1.0.{i} ; python_full_version < '3.14' and platform_machine == 'x86_64' \\\n"
                   + "".join(f"    --hash=sha256:{(f'{i:02d}{j:02d}' * 16)} \\\n" for j in range(21))
                   + f"    --hash=sha256:{'ab' * 32}\n" for i in range(51))
    diff = "diff --git a/requirements.txt b/requirements.txt\n"
    diff += "".join("+" + line + "\n" for line in lock.splitlines())
    pins = [row for row, _ in rg.parse_lock(lock, hashed=True)]
    deps = {"sha": "a" * 40, "inputs_digest": "b" * 64,
            "install": {"status": "ready", "recipe": "founder", "attempt": 1, "built_at": NOW.isoformat(),
                        "built_from_sha": "a" * 40},
            "installed": {"image": "sha256:" + "c" * 64,
                          "packages": sorted([r[0], r[1]] for r in pins) + [["pip", "25.0.1"]]},
            "pins": pins, "pins_changed": [["pkg-1", "1.0.0", "1.0.1"]],
            "osv": {"source": "api.osv.dev", "queried_at": NOW.isoformat(), "response_sha256": "d" * 64,
                    "vulnerable": {"pkg-1==1.0.0": ["GHSA-x"]}},
            "provenance": {"source": "pypi.org", "queried_at": NOW.isoformat(), "response_sha256": "e" * 64,
                           "pins": 51, "hashes": 51 * 22}}
    packet = rg.review_packet("seerxo/os", "1" * 40, "a" * 40, diff, "ab" * 16, deps)
    assert rg.valid_packet(packet)
    size = rg.reasoner_request_bytes(packet)
    assert 100_000 < size < (rg.REASONER_MAX_BODY - rg.REASONER_BODY_MARGIN) // 8, size


def test_packet_too_large(w, monkeypatch):
    """r112fix4 rehearsal: a 413 before the model was asked became a final REVIEW_UNKNOWN that also sent later
    candidates on the same base to the founder. The gateway measures the request first (PACKET_TOO_LARGE, not sent),
    and a 413 from the signer/reasoner is the same explicit outcome; neither counts as a rejection."""
    running_lock(w)
    bump(w)
    monkeypatch.setattr(rg, "REASONER_MAX_BODY", 5_000)
    out = w.tick()
    assert out["outcome"] == "PACKET_TOO_LARGE" and w.review_calls == []
    assert not json.loads(w.cfg.state.read_text()).get("rejected_on")
    monkeypatch.undo()                                  # the real limit: the packet is sent, the signer answers 413
    (w.tmp / "b").mkdir()
    w2 = World(w.tmp / "b")
    running_lock(w2)
    bump(w2)
    w2.review_error = svc.PacketTooLarge("HTTP 413")
    out = w2.tick()
    assert out["outcome"] == "PACKET_TOO_LARGE" and len(w2.review_calls) == 1
    assert not json.loads(w2.cfg.state.read_text()).get("rejected_on")


def test_deps_refused(tmp_path):
    """No install line, a non-pin lock line, an extra package, or the base image's pip missing: refused, unchecked."""
    for i, (kw, why) in enumerate([
            ({"lock": "a>=1.0\n"}, "not an exact == pin"),
            ({"lock": "a==1.0\n"}, "without --hash"),                         # option C: the lock is hash-pinned
            ({"packages": (("a", "1.0"), ("pip", "25.0.1"), ("evil", "1"))}, "not exactly the lock"),
            ({"packages": (("a", "1.0"),)}, "not exactly the lock")]):
        (tmp_path / str(i)).mkdir()
        w = World(tmp_path / str(i))
        running_lock(w)
        bump(w, **kw)
        out = w.tick()
        assert out["outcome"] == "REFUSED" and why in out["detail"], out
        assert w.check_calls == [] and w.review_calls == []


@pytest.mark.parametrize("dockerfile", ["FROM scratch AS api\n", "RUN anything \\\n  at all\n"])
def test_deps_evidence_is_decided_by_measurement_not_dockerfile_text(tmp_path, dockerfile):
    """rev8 decision (I1): the gateway no longer analyses the Dockerfile; it is diff text for the reviewer. Whatever
    it says, evidence exists exactly when the host-measured inventory is the lock, and is refused when it is not."""
    w = World(tmp_path)
    running_lock(w)
    bump(w, dockerfile=dockerfile)
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED" and "dependencies" in w.packets[0]
    (tmp_path / "b").mkdir()
    w = World(tmp_path / "b")
    running_lock(w)
    bump(w, dockerfile=dockerfile, packages=(("a", "1.0"), ("pip", "25.0.1"), ("evil", "1")))
    out = w.tick()
    assert out["outcome"] == "REFUSED" and "not exactly the lock" in out["detail"] and w.review_calls == []


def test_deps_simulated_113_carries_full_evidence_including_provenance(w):
    """Transition: after #112 (no recipe change, old path above), the next recipe-changing release (simulated #113: a
    hashed lock bumping opentelemetry-api to 1.45.2) is reviewed with full evidence, PyPI provenance included, and
    the host verifies it from its own clone."""
    running_lock(w)
    h1, h2 = "1a" * 32, "2b" * 32
    lock = f"a==1.0{HASH}\nopentelemetry-api==1.45.2 \\\n    --hash=sha256:{h1} \\\n    --hash=sha256:{h2}\n"
    sha = bump(w, lock=lock,
               packages=(("a", "1.0"), ("opentelemetry-api", "1.45.2"), ("pip", "25.0.1")))
    out = w.tick()
    assert out["outcome"] == "FOUNDER_REQUIRED" and len(w.provenance_calls) == 1
    d = w.packets[0]["dependencies"]
    assert (d["provenance"]["source"], d["provenance"]["pins"], d["provenance"]["hashes"]) == ("pypi.org", 2, 3)
    assert ["opentelemetry-api", None, "1.45.2"] in d["pins_changed"]
    draft = json.loads(next(w.cfg.founder_queue.iterdir()).read_text())
    raw = rg.canonical(draft)
    w.cfg.outbox.mkdir(exist_ok=True)
    (w.cfg.outbox / "x.json").write_bytes(raw)
    (w.cfg.outbox / "x.sig").write_text(rg.sign(raw, w.keys["founder"][0], rg.NS_RELEASE))
    assert w.host_verify("x")["sha"] == sha


def test_deps_a_lock_hash_pypi_does_not_publish_is_refused_and_never_reviewed(w):
    running_lock(w)
    bump(w)
    w.provenance_error = rg.Refused("the lock's hash sha256:ab… for a==1.0 is not published by PyPI")
    out = w.tick()
    assert out["outcome"] == "REFUSED" and "not published by PyPI" in out["detail"] and w.review_calls == []


def tick_at(w, when):
    """A tick at `when`, with the host's identity verdict refreshed the way the host timer does (the gateway only
    reads it, and a stale verdict is WAITING, not an evidence outcome)."""
    from app import release_gateway as rg
    w.report(rg.read_ledger(w.cfg.ledger)["last_sha"], at=when)
    return w.tick(now=when)


def test_deps_pypi_waits(w):
    """A PyPI outage is transient: the commit waits (never GIVEN_UP), the attempt is refunded, the reviewer is never
    asked, and it is retried at most hourly. Once PyPI answers, the commit proceeds to review as normal."""
    running_lock(w)
    bump(w)
    w.provenance_error = ConnectionError("pypi down")
    outcomes = [tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL).get("outcome") for i in range(svc.MAX_ATTEMPTS + 3)]
    assert outcomes == ["WAITING_FOR_EVIDENCE"] * (svc.MAX_ATTEMPTS + 3), outcomes
    assert w.review_calls == [] and set(svc._read_state(w.cfg.state).get("attempts", {}).values()) <= {0}   # refunded
    assert tick_at(w, NOW + svc.EVIDENCE_RETRY_INTERVAL / 2)["outcome"] == "WAITING_FOR_EVIDENCE"   # rate-limited
    late = tick_at(w, NOW + svc.EVIDENCE_ESCALATE_AFTER + svc.EVIDENCE_RETRY_INTERVAL)
    assert late["outcome"] == "WAITING_FOR_EVIDENCE" and late["founder_attention"] is True
    w.provenance_error = None
    recovered = tick_at(w, NOW + svc.EVIDENCE_ESCALATE_AFTER + 2 * svc.EVIDENCE_RETRY_INTERVAL)
    assert recovered["outcome"] != "GIVEN_UP" and len(w.review_calls) == 1


def test_deps_osv_waits(w):
    """An OSV outage waits like a PyPI outage: never GIVEN_UP, reviewer never asked, retried hourly; recovery proceeds."""
    running_lock(w)
    bump(w)
    w.osv_error = ConnectionError("osv down")
    outcomes = [tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL)["outcome"] for i in range(svc.MAX_ATTEMPTS + 3)]
    assert outcomes == ["WAITING_FOR_EVIDENCE"] * (svc.MAX_ATTEMPTS + 3), outcomes
    assert w.review_calls == [] and len(w.osv_calls) == svc.MAX_ATTEMPTS + 3
    w.osv_error = None
    assert tick_at(w, NOW + (svc.MAX_ATTEMPTS + 4) * svc.EVIDENCE_RETRY_INTERVAL)["outcome"] != "GIVEN_UP"
    assert len(w.review_calls) == 1


def test_deps_osv():
    calls = []
    facts = {"installed": {"packages": [["a", "1.0"], ["pip", "25.0.1"]]}, "pins": [["a", "1.0", ""]],
             "pins_changed": [["a", "0.9", "1.0"]]}

    def fetch(path, body=None):
        calls.append(path)
        assert [q["version"] for q in body["queries"]] == ["0.9", "1.0", "25.0.1"]
        return json.dumps({"results": [{"vulns": [{"id": "GHSA-x", "modified": "2026-01-01T00:00:00Z"}]}, {}, {}]}).encode()
    out = svc.osv_evidence(facts, NOW, fetch)
    assert out == {"source": rg.OSV_SOURCE, "queried_at": NOW.isoformat(), "response_sha256": out["response_sha256"],
                   "vulnerable": {"a==0.9": ["GHSA-x"]}}              # advisory IDs per pin; no detail, no fixed versions
    assert calls == ["querybatch"] and rg.digest_ok(out["response_sha256"])
    many = {"results": [{"vulns": [{"id": f"GHSA-{i}", "modified": "m"} for i in range(svc.MAX_OSV_VULNS + 1)]}, {}, {}]}
    for answer in ({"results": [{"vulns": [{"id": "GHSA-x"}]}, {}, {}]},                  # `modified` is part of the format
                   {"results": [{"vulns": [{"id": "GHSA-x", "modified": 1}]}, {}, {}]},
                   {"results": [{"vulns": [{"id": "GHSA-x", "modified": "m", "x": 1}]}, {}, {}]},
                   many, {"results": []}, {"results": [{"next_page_token": "t"}] * 3},   # too many, short, paginated
                   {"results": [{"vulns": [{"id": "../x", "modified": "m"}]}] * 3}):
        with pytest.raises(ValueError):
            svc.osv_evidence(facts, NOW, lambda path, body=None, a=answer: json.dumps(a).encode())


def _signer_answer(monkeypatch, status, body):
    """default_review against a signer that answers `status` with `body` (bytes)."""
    class Resp:
        def __init__(self):
            self.status = status

        def read(self):
            return body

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


OLD_400 = json.dumps(svc.OLD_SIGNER_REFUSAL).encode()
DEPS = {"sha": "", "inputs_digest": "ab" * 32}      # only its presence matters to the packet shape check below


@pytest.mark.parametrize("body, deps, valid, lagging", [
    (OLD_400, True, True, True),                                   # the older signer's exact refusal: lagging
    (json.dumps({**svc.OLD_SIGNER_REFUSAL, "packet_formats": ["release", "release+dependencies"]}).encode(), True,
     True, False),                                                 # a signer that knows the shape refused it: malformed
    (OLD_400, False, True, False),                                 # an evidence-free packet the old signer refused
    (OLD_400, True, False, False),                                 # a packet this gateway itself calls malformed
    (b'{"error": "something else"}', True, True, False), (b"not json", True, True, False),
], ids=["old-signer", "states-formats", "no-evidence", "invalid-packet", "other-error", "not-json"])
def test_explicit_old_signer(monkeypatch, w, body, deps, valid, lagging):
    """Founder addendum: a 400 is not version skew by its status alone. Lagging needs the older signer's exact refusal
    (no packet_formats), a packet with dependency evidence, and rg.valid_packet accepting the packet."""
    _signer_answer(monkeypatch, 400, body)
    packet = {"kind": "release", "dependencies": DEPS} if deps else {"kind": "release"}
    monkeypatch.setattr(rg, "valid_packet", lambda p: valid)
    with pytest.raises(svc.ReviewNotAsked) as raised:
        svc.default_review(w.cfg, packet)
    assert isinstance(raised.value, svc.SignerLagging) == lagging


def test_deps_lagging_signer(w):
    """#112 production review finding: a new gateway paired with the older signer spent its attempts on 400s and
    GAVE UP, so rebuilding the signer did not let the same commit proceed. Now: WAITING_FOR_SIGNER, attempts refunded,
    asked again at most every SIGNER_RETRY_INTERVAL; after the rebuild the same commit is reviewed and queued."""
    running = running_lock(w)
    sha = bump(w)

    def at(t):                                  # the host's identity report stays fresh while time passes
        w.report(running, at=t)
        return w.tick(now=t, clock=lambda: t)
    w.review_error = svc.SignerLagging("review signer declined before review: HTTP 400 from a signer that predates")
    first = w.tick()
    assert first["outcome"] == "WAITING_FOR_SIGNER" and first["declines"] == 1
    state = json.loads(w.cfg.state.read_text())
    assert state["attempts"].get(sha, 0) == 0 and sha not in state.get("done", {})
    assert at(NOW + timedelta(minutes=5))["outcome"] == "WAITING_FOR_SIGNER"            # not asked again yet
    assert len(w.review_calls) == 1
    for i in range(1, svc.MAX_ATTEMPTS + 3):                            # many retries: never GIVEN_UP by attempts
        out = at(NOW + i * svc.SIGNER_RETRY_INTERVAL)
        assert out["outcome"] == "WAITING_FOR_SIGNER" and out["declines"] == i + 1
    assert json.loads(w.cfg.state.read_text())["attempts"].get(sha, 0) == 0
    w.review_error = None                                               # the founder rebuilds the signer
    later = NOW + (svc.MAX_ATTEMPTS + 3) * svc.SIGNER_RETRY_INTERVAL
    assert at(later)["outcome"] == "FOUNDER_REQUIRED"
    assert "dependencies" in w.packets[-1] and any(w.cfg.founder_queue.iterdir())
    assert sha not in json.loads(w.cfg.state.read_text()).get("signer_wait", {})


def test_signer_decline_timed(w):
    """r112fix2 rehearsal: the decline was stamped with the tick's start, before checks and queries ran, so retries
    could be less than SIGNER_RETRY_INTERVAL apart and the window began early. It is stamped with clock() at the
    decline."""
    running_lock(w)
    sha = bump(w)
    w.review_error = svc.SignerLagging("lagging")
    decline = NOW + timedelta(minutes=20)                # checks and queries took 20 minutes
    w.tick(now=NOW, clock=lambda: decline)
    wait = json.loads(w.cfg.state.read_text())["signer_wait"][sha]
    assert wait["first"] == wait["last"] == decline.isoformat()


def test_deps_signer_catches_up(w):
    """A signer that keeps refusing (lagging forever, or a packet it can never accept) is not an unbounded wait: after
    SIGNER_WAIT_WINDOW from the first decline the commit is GIVEN_UP for the founder."""
    running = running_lock(w)
    bump(w)
    w.review_error = svc.SignerUnavailable("review signer unreachable: FileNotFoundError")
    assert w.tick()["outcome"] == "WAITING_FOR_SIGNER"
    late = NOW + svc.SIGNER_WAIT_WINDOW + timedelta(minutes=1)
    w.report(running, at=late)
    out = w.tick(now=late, clock=lambda: late)
    assert out["outcome"] == "GIVEN_UP" and "declined" in out["reason"] and len(w.review_calls) == 1


def test_malformed_request(w):
    """A 400 from a signer that states its packet_formats (or 403/409) is a malformed or refused request: counted toward
    MAX_ATTEMPTS, then GIVEN_UP; never a wait."""
    running_lock(w)
    bump(w)
    w.review_error = svc.ReviewNotAsked("review signer declined before review: HTTP 400")
    outcomes = [w.tick()["outcome"] for _ in range(svc.MAX_ATTEMPTS + 2)]
    assert outcomes == ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"] * 2
    assert len(w.review_calls) == svc.MAX_ATTEMPTS
    assert not list(w.cfg.outbox.glob("*.json"))
    assert not list(w.cfg.outbox.glob("*.sig"))
    assert not list(w.cfg.founder_queue.glob("*.json"))


@pytest.mark.parametrize("bad", [
    {"error": "rate limited"}, {"results": [{}, {}, {}], "error": "x"},            # an error, beside or instead
    {"results": [{"error": "timeout"}, {}, {}]}, {"results": [{"vulns": None}, {}, {}]},
    {"results": [{"vulns": [{"id": "GHSA-x", "extra": 1}]}, {}, {}]}, {"results": [{"vulns": [{}]}, {}, {}]},
    {"results": [{}, {}]}, {"results": [{}, {}, "clean"]}, [], {"results": None},
], ids=["err", "errbeside", "rowerr", "vnull", "vfield", "noid", "missing", "notobj", "list", "null"])
def test_osv_fails_closed_on_anything_but_a_clean_well_formed_answer(bad):
    """rev4 finding: a result without a truthy `vulns` used to read as clean. Now only `{}` (the API's documented
    empty answer) or `{"vulns": []}` is clean; anything else raises, which the gateway counts as infrastructure."""
    facts = {"installed": {"packages": [["a", "1.0"], ["pip", "25.0.1"]]}, "pins": [["a", "1.0", ""]],
             "pins_changed": [["a", "0.9", "1.0"]]}
    with pytest.raises(ValueError):
        svc.osv_evidence(facts, NOW, lambda path, body=None: json.dumps(bad).encode())
    clean = svc.osv_evidence(facts, NOW, lambda path, body=None: json.dumps(
        {"results": [{}, {"vulns": []}, {}]}).encode())
    assert clean["vulnerable"] == {}


def test_external_answers():
    """json.loads keeps the last duplicate silently: `{"vulns": [..], "vulns": []}` would read as clean. OSV and PyPI
    answers with a duplicate key anywhere raise (counted infrastructure), never evidence."""
    facts = {"installed": {"packages": [["a", "1.0"], ["pip", "25.0.1"]]}, "pins": [["a", "1.0", ""]],
             "pins_changed": [["a", "0.9", "1.0"]]}
    vuln = '{"id": "GHSA-x", "modified": "m"}'
    for raw in (f'{{"results": [{{"vulns": [{vuln}], "vulns": []}}, {{}}, {{}}]}}',
                '{"results": [{}, {}, {}], "results": [{}, {}, {}]}',
                '{"results": [{"vulns": [{"id": "GHSA-x", "id": "GHSA-y", "modified": "m"}]}, {}, {}]}'):
        with pytest.raises(ValueError, match="duplicate key"):
            svc.osv_evidence(facts, NOW, lambda path, body=None, r=raw: r.encode())
    lock = "x==1.0 --hash=sha256:" + "ab" * 32 + "\n"
    with pytest.raises(ValueError, match="duplicate key"):
        svc.provenance_evidence(lock, NOW, lambda name, version: b'{"info": {"name": "x"}, "urls": [], "urls": []}')


def test_dockerignore_change(w):
    """.dockerignore decides what a Dockerfile COPY sees: one rule (rg.recipe_paths_changed) makes it a recipe change
    for the gateway (dependency evidence is required, so the unhashed lock is refused) and for rg.recipe_changed."""
    parent = running_lock(w)
    sha = w.commit("ignore", **{".dockerignore": "node_modules\n"})
    w.push()
    assert rg.recipe_changed(w.work, parent, sha) and rg.recipe_paths_changed([".dockerignore"])
    out = w.tick()
    # the dependency path was entered: the running lock here is unhashed, which a recipe change refuses
    assert out["outcome"] == "REFUSED" and "without --hash" in out["detail"], out
    assert w.check_calls == [] and w.review_calls == []


def test_deps_malformed_counts(w):
    """Only transient access errors wait; a malformed or unverifiable answer is a verification failure and still spends
    the attempt budget, so it ends in GIVEN_UP like any other infrastructure failure."""
    running_lock(w)
    bump(w)
    w.osv_error = ValueError("malformed advisory answer")
    outcomes = [tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL)["outcome"] for i in range(svc.MAX_ATTEMPTS + 1)]
    assert outcomes == ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"] and w.review_calls == []


def test_deps_deadline_waits(w):
    """The evidence hard deadline (EvidenceTimeout) is a transient access timeout: it waits like any outage and never
    spends an attempt, so a slow PyPI or OSV cannot make a rollback commit GIVEN_UP."""
    running_lock(w)
    bump(w)
    assert issubclass(svc.EvidenceTimeout, TimeoutError)
    w.osv_error = svc.EvidenceTimeout("the dependency evidence took longer than 240 s")
    outcomes = [tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL)["outcome"] for i in range(svc.MAX_ATTEMPTS + 2)]
    assert outcomes == ["WAITING_FOR_EVIDENCE"] * (svc.MAX_ATTEMPTS + 2), outcomes
    assert w.review_calls == [] and set(svc._read_state(w.cfg.state).get("attempts", {}).values()) <= {0}


@pytest.mark.parametrize("known_affected, malformed", [
    (False, None),
    (True, None),
    (False, "osv"),
    (False, "pypi"),
])
def test_historical_rollback_outage_e2e(w, known_affected, malformed):
    running = running_lock(w)
    ledger = rg.read_ledger(w.cfg.ledger)
    config_id = "ef" * 32

    ledger["images"] = {
        c: ledger["bound_images"][c]
        for c in rg.COMPONENTS
    }
    ledger["configs"] = {
        c: config_id for c in rg.COMPONENTS
    }

    w.cfg.ledger.write_bytes(rg.canonical(ledger))

    rg.history_path(w.cfg.ledger).write_bytes(
        rg.canonical({
            "event": "bootstrap",
            "sha": running,
            "sequence": ledger["last_sequence"],
            "policy_version": 1,
        }) + bytes([10])
    )

    observed = {
        c: {
            "image": ledger["bound_images"][c],
            "config": config_id,
            "git_sha": running,
        }
        for c in rg.BOUND
    }

    founder_key = w.keys["founder"][1]
    policy_bytes = w.cfg.policy.read_bytes()
    policy_sig = w.cfg.policy_sig.read_text()

    policy = rg.load_policy(
        policy_bytes, policy_sig, founder_key
    )

    def draft_for(sha):
        path = next(w.cfg.founder_queue.glob(f"*-{sha}.json"))
        return json.loads(path.read_text())

    def apply_draft(m):
        state = rg.read_ledger(w.cfg.ledger)
        sha = m["sha"]
        inputs = w.inputs_of(sha)
        build, problem = svc.read_build_record(w.builds, inputs)

        assert problem is None

        host = {
            "repository": w.cfg.repository,
            "branch": w.cfg.branch,
            "sha": sha,
            "payload_digest": rg.payload_digest(
                rg.payload_listing(w.work, sha)
            ),
            "changed_paths": rg.git_changed_paths(
                w.work, state["last_sha"], sha
            ),
            "ancestor_of_parent": True,
            "diff": rg.git_release_diff(
                w.work, state["last_sha"], sha
            ),
            "inputs_digest": inputs,
            "build_record": build,
            "driver_bound": True,
            "driver_sha256": DRIVER,
            "images_present": True,
            "anchored_images": True,
            "requirements": {
                k: sh(w.work, "git", "show",
                      f"{c}:requirements.txt") + "\n"
                for k, c in (
                    ("running", state["last_sha"]),
                    ("release", sha),
                )
            },
        }

        deps = m["evidence"]["dependencies"]

        if "historical_source" in deps:
            verified = rg.find_applied_dependency_evidence(
                w.cfg.ledger, state,
                inputs=inputs, images=m["images"],
                policy=policy, founder_key=founder_key,
            )
            assert verified is not None
            host["historical_dependency_evidence"] = verified
            rg.check_known_dependency_vulnerabilities(
                w.cfg.ledger, deps
            )


            if "historical_source" in deps:
                rg.check_archived_vulnerabilities(
                    w.cfg.ledger, state, verified[0], deps,
                    policy=policy, founder_key=founder_key,
                )

        def apply(manifest):
            for c in rg.BOUND:
                observed[c] = {
                    "image": manifest["images"][c],
                    "config": config_id,
                    "git_sha": manifest["sha"],
                }

        raw = rg.canonical(m)

        rg.release_transaction(
            w.cfg.ledger, raw,
            rg.sign(raw, w.keys["founder"][0], rg.NS_RELEASE),
            policy_bytes=policy_bytes,
            policy_sig=policy_sig,
            founder_key=founder_key,
            host_facts=host,
            now=rg._ts(m["issued_at"]),
            apply=apply,
            observe=lambda: observed,
        )

        w.report(sha)

    first = bump(w)
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"

    original = draft_for(first)
    apply_draft(original)

    second = bump(
        w,
        lock=f"a==2.0{HASH}\n",
        packages=(("a", "2.0"), ("pip", "25.0.1")),
    )

    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"
    apply_draft(draft_for(second))

    if known_affected:
        rejected = bump(
            w,
            lock=f"a==1.0{HASH}" + chr(10),
            dockerfile=DOCKERFILE + "# different build" + chr(10),
        )

        original_osv = w.osv

        def affected_osv(facts, now):
            return original_osv(facts, now) | {
                "vulnerable": {"a==1.0": ["GHSA-test"]}
            }

        w.osv = affected_osv
        w.verdict = "REJECT"

        review_count = len(w.review_calls)
        assert w.inputs_of(rejected) != w.inputs_of(first)

        out = w.tick()
        assert out["outcome"] == "REFUSED", out
        assert "known vulnerable" in out["detail"]
        assert len(w.review_calls) == review_count

        assert "a==1.0" in svc._read_state(
            w.cfg.state
        )["known_vulnerable"]

        assert rg.read_ledger(w.cfg.ledger)["last_sha"] == second

        w.osv = original_osv
        w.verdict = "APPROVE"

    # Restore the exact prior tree as a new forward commit.
    # Do not overwrite the original host build record.
    sh(w.work, "git", "restore", "--source", first,
       "--staged", "--worktree", ".")
    sh(w.work, "git", "commit", "-qm", "forward revert")
    revert = sh(w.work, "git", "rev-parse", "HEAD")
    w.push()

    assert revert != first
    assert w.inputs_of(revert) == w.inputs_of(first)

    w.osv_error = ConnectionError("OSV unavailable")
    w.provenance_error = ConnectionError("PyPI unavailable")

    review_count = len(w.review_calls)

    if malformed:
        if malformed == "osv":
            w.osv_error = ValueError("malformed OSV answer")
        else:
            w.osv_error = None
            w.provenance_error = ValueError("malformed PyPI answer")

        outcomes = [
            tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL)["outcome"]
            for i in range(svc.MAX_ATTEMPTS + 1)
        ]

        assert outcomes == (
            ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"]
        )
        assert len(w.review_calls) == review_count
        assert rg.read_ledger(w.cfg.ledger)["last_sha"] == second
        assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json"))
        return

    out = w.tick()

    if known_affected:
        # Known-vulnerable rollback target: final refusal from the protected
        # record, even during the outage, without review or draft.
        assert out["outcome"] == "REFUSED", out
        assert "known vulnerable" in out["detail"]
        assert len(w.review_calls) == review_count
        assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json"))
        assert rg.read_ledger(w.cfg.ledger)["last_sha"] == second
        assert w.tick()["outcome"] != "FOUNDER_REQUIRED"
        return

    assert out["outcome"] == "WAITING_FOR_EVIDENCE", out
    assert len(w.review_calls) == review_count
    assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json"))
    assert rg.read_ledger(w.cfg.ledger)["last_sha"] == second

    # OSV recovers, but unavailable PyPI must still block review.
    w.osv_error = None
    later = NOW + svc.EVIDENCE_RETRY_INTERVAL

    out = tick_at(w, later)

    assert out["outcome"] == "WAITING_FOR_EVIDENCE", out
    assert len(w.review_calls) == review_count
    assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json"))

    # Both services recover. Only current evidence may be reviewed.
    w.provenance_error = None
    later += svc.EVIDENCE_RETRY_INTERVAL
    out = tick_at(w, later)

    assert out["outcome"] == "FOUNDER_REQUIRED", out

    rollback = draft_for(revert)
    evidence = rollback["evidence"]["dependencies"]

    assert rollback["approver"] == "founder"
    assert rollback["images"] == original["images"]
    assert evidence["historical_source"]["sha"] == first
    assert evidence["historical_source"]["osv_reused"] is False
    assert evidence["osv"]["queried_at"] == later.isoformat()
    assert evidence["osv"] != original["evidence"]["dependencies"]["osv"]
    assert evidence["provenance"]["queried_at"] == later.isoformat()
    assert evidence["provenance"] != original["evidence"]["dependencies"]["provenance"]
    assert w.packets[-1]["dependencies"] == evidence

    apply_draft(rollback)

    assert rg.read_ledger(w.cfg.ledger)["last_sha"] == revert
    assert not rg.read_ledger(w.cfg.ledger).get("pending")


def test_transient_evidence_error_classification():
    import ssl
    import urllib.error

    for status in (408, 429, 500, 502, 503, 504):
        error = urllib.error.HTTPError(
            "https://pypi.org", status, "error", {}, None
        )
        assert svc.transient_evidence_error(error)

    for status in (301, 302, 400, 401, 403, 404, 410):
        error = urllib.error.HTTPError(
            "https://pypi.org", status, "error", {}, None
        )
        assert not svc.transient_evidence_error(error)

    assert svc.transient_evidence_error(TimeoutError())
    assert svc.transient_evidence_error(ConnectionRefusedError())

    assert not svc.transient_evidence_error(PermissionError())
    assert not svc.transient_evidence_error(ValueError())
    assert not svc.transient_evidence_error(ssl.SSLError())

    assert not svc.transient_evidence_error(
        urllib.error.URLError(ssl.SSLCertVerificationError())
    )

    # Mid-stream connection loss is an outage, not a TLS failure (C9).
    import http.client
    assert svc.transient_evidence_error(ssl.SSLEOFError())
    assert svc.transient_evidence_error(ssl.SSLZeroReturnError())
    assert svc.transient_evidence_error(http.client.IncompleteRead(b""))
    assert svc.transient_evidence_error(urllib.error.URLError(ssl.SSLEOFError()))


def test_observation_ack_required_before_review(w):
    running_lock(w)
    bump(w)

    result = w.tick(auto_ack=False)

    assert result["outcome"] == "WAITING_FOR_OBSERVATIONS", result
    assert not w.review_calls
    assert not w.check_calls
    assert rg.read_dependency_observations(w.cfg.ledger) is None

    w.sync_observations()
    assert rg.read_dependency_observations(w.cfg.ledger) == {}

    result = w.tick(auto_ack=False)
    assert result["outcome"] == "WAITING_FOR_EVIDENCE", result
    assert not w.review_calls

    w.sync_observations()
    assert rg.read_dependency_observations(w.cfg.ledger) == {
        "a==0.9": ["GHSA-x"]
    }

    result = tick_at(w, NOW + svc.EVIDENCE_RETRY_INTERVAL)
    assert result["outcome"] == "FOUNDER_REQUIRED", result
    assert len(w.review_calls) == 1


def test_observation_record_is_monotonic(w):
    svc.publish_dependency_observations(
        w.cfg, {"a==1.0": ["GHSA-test"]}
    )
    w.sync_observations()

    svc.publish_dependency_observations(w.cfg, {})
    w.sync_observations()

    assert rg.read_dependency_observations(w.cfg.ledger) == {
        "a==1.0": ["GHSA-test"]
    }

    w.cfg.state.unlink(missing_ok=True)
    (w.cfg.outbox / rg.dependency_observation_inbox(w.keys["gateway"][1])).unlink()

    assert rg.read_dependency_observations(w.cfg.ledger) == {
        "a==1.0": ["GHSA-test"]
    }


def test_observation_signature_tampering_refused(w):
    svc.publish_dependency_observations(
        w.cfg, {"a==1.0": ["GHSA-test"]}
    )

    path = w.cfg.outbox / rg.dependency_observation_inbox(w.keys["gateway"][1])
    doc = json.loads(path.read_text())
    doc["observations"] = {}
    path.write_text(json.dumps(doc))

    problems = host.sync_dependency_observations(
        SimpleNamespace(ledger=w.cfg.ledger, inboxes=[w.cfg.outbox]),
        w.keys["gateway"][1],
    )

    # Reported, never imported (class U); the authentic envelope is imported.
    assert len(problems) == 1 and "signature" in problems[0], problems
    assert rg.read_dependency_observations(w.cfg.ledger) is None

    svc.publish_dependency_observations(w.cfg, {"a==1.0": ["GHSA-test"]})
    w.sync_observations()
    assert rg.read_dependency_observations(w.cfg.ledger) == {"a==1.0": ["GHSA-test"]}


@pytest.mark.parametrize("source", ["osv", "provenance"])
@pytest.mark.parametrize("failure", [
    "http404",
    "http403",
    "tls",
    "wrapped_tls",
    "local_io",
])
def test_permanent_dependency_errors_spend_attempts(w, source, failure):
    import ssl
    import urllib.error

    errors = {
        "http404": urllib.error.HTTPError(
            "https://example.invalid", 404, "not found", {}, None
        ),
        "http403": urllib.error.HTTPError(
            "https://example.invalid", 403, "forbidden", {}, None
        ),
        "tls": ssl.SSLCertVerificationError(),
        "wrapped_tls": urllib.error.URLError(
            ssl.SSLCertVerificationError()
        ),
        "local_io": OSError("local persistence failure"),
    }

    running_lock(w)
    sha = bump(w)

    setattr(w, source + "_error", errors[failure])

    outcomes = [
        tick_at(
            w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL
        )["outcome"]
        for i in range(svc.MAX_ATTEMPTS + 1)
    ]

    assert outcomes == (
        ["RETRY_LATER"] * svc.MAX_ATTEMPTS + ["GIVEN_UP"]
    )

    assert not w.review_calls
    assert not list(w.cfg.founder_queue.glob(f"*-{sha}.json"))


@pytest.mark.parametrize("source", ["osv", "provenance"])
def test_http503_refunds_dependency_attempt(w, source):
    import urllib.error

    running_lock(w)
    sha = bump(w)

    setattr(
        w, source + "_error",
        urllib.error.HTTPError(
            "https://example.invalid", 503, "unavailable", {}, None
        ),
    )

    assert w.tick()["outcome"] == "WAITING_FOR_EVIDENCE"
    assert svc._read_state(w.cfg.state)["attempts"][sha] == 0
    assert not w.review_calls

    setattr(w, source + "_error", None)

    out = tick_at(w, NOW + svc.EVIDENCE_RETRY_INTERVAL)

    assert out["outcome"] == "FOUNDER_REQUIRED", out
    assert len(w.review_calls) == 1
