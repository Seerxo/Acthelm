"""Independent release gateway: every attack in docs/security/RELEASE_GATEWAY.md is refused, with real ssh-keygen
signatures from throwaway keys (no real credential is used or needed)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import release_gateway as rg

pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen not installed")

ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
PARENT, SHA, OTHER = "1" * 40, "2" * 40, "3" * 40
DIGEST = rg.payload_digest("aa  docs/HANDOFF.md\nbb  docs/runbooks/x.md\n")
LOW = ["docs/HANDOFF.md", "docs/runbooks/x.md"]
DIFF = "diff --git a/docs/HANDOFF.md b/docs/HANDOFF.md\n--- a/docs/HANDOFF.md\n+++ b/docs/HANDOFF.md\n@@ -1 +1 @@\n-old\n+new\n"
NONCE = "ab" * 16
INPUTS = "cd" * 32                      # what this release's image build consumes (rg.inputs_digest)
DRIVER = "ef" * 32                      # sha256 of the deploy driver the host holds for the release
KEYS = {}


def keypair(directory: Path, name: str) -> tuple[Path, str]:
    key = directory / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key, (directory / f"{name}.pub").read_text().strip()


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    d = tmp_path_factory.mktemp("keys")
    KEYS.update({name: keypair(d, name) for name in ("founder", "gateway", "agent", "reviewer")})
    return KEYS


@pytest.fixture(autouse=True)
def _keys(keys):
    return keys


def signed_review(*, reviewer="codex", key="reviewer", diff=DIFF, nonce=NONCE, sha=SHA, base=PARENT,
                  output=None, issued=NOW, att_over=None, deps=None):
    """What company-reasoner returns for one release review: an attestation signed with its reviewer key."""
    packet = rg.review_packet("seerxo/os", base, sha, diff, nonce, deps)
    out = output or {"verdict": "APPROVE", "fingerprint": packet["fingerprint"], "findings": []}
    att = rg.attestation(reviewer, packet, out, issued.isoformat()) | (att_over or {})
    return {"nonce": nonce, "attestation": att, "signature": rg.sign(rg.canonical(att), KEYS[key][0], rg.NS_REVIEW)}


def policy_doc(keys, **over):
    doc = json.loads((ROOT / "agents/release_policy.json").read_text())
    return doc | {"gateway_key": keys["gateway"][1], "reviewer_keys": {"codex": keys["reviewer"][1]}} | over


def signed_policy(keys, signer="founder", **over):
    raw = rg.canonical(policy_doc(keys, **over))
    return raw, rg.sign(raw, keys[signer][0], rg.NS_POLICY)


@pytest.fixture
def policy(keys):
    raw, sig = signed_policy(keys)
    return rg.load_policy(raw, sig, keys["founder"][1])


def manifest(**over):
    m = {"version": rg.MANIFEST_VERSION, "repository": "seerxo/os", "branch": "main", "sha": SHA,
         "parent_sha": PARENT, "payload_digest": DIGEST, "changed_paths": LOW, "sequence": 7,
         "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=2)).isoformat(), "policy_version": 1,
         "migration_to": "", "approver": "gateway", "images": bound(PARENT),
         "evidence": {"trusted_checks": {"runner": "gateway", "sha": SHA, "payload_digest": DIGEST, "passed": True},
                      "review": signed_review()}}
    return m | over


def facts(**over):
    return {"repository": "seerxo/os", "branch": "main", "sha": SHA, "payload_digest": DIGEST, "changed_paths": LOW,
            "ancestor_of_parent": True, "diff": DIFF, "inputs_digest": INPUTS, "driver_bound": True,
            "driver_sha256": DRIVER, "images_present": True, "anchored_images": True,
            "migration_heads": {"abc123def456"}, "parent_migration_heads": {"abc123def456"}} | over


def image(component: str, sha: str) -> str:
    return "sha256:" + __import__("hashlib").sha256(f"{component}@{sha}".encode()).hexdigest()


def images(sha: str) -> dict:
    """The three-component identity, as every bootstrap, recovery and reconcile statement carries it."""
    return {c: image(c, sha) for c in rg.COMPONENTS}


def bound(sha: str) -> dict:
    """The four bound image IDs the driver builds, starts and verifies (identity stays three-component)."""
    return {c: image(c, sha) for c in rg.BOUND}


def config(component: str) -> str:
    return __import__("hashlib").sha256(f"compose:{component}".encode()).hexdigest()


def configs() -> dict:
    return {c: config(c) for c in rg.COMPONENTS}


class Production:
    """What root reads from Docker on the host: per component, the content-addressed image ID and the running SHA."""

    def __init__(self, sha=PARENT):
        self.running = {c: {"image": image(c, sha), "config": config(c), "git_sha": sha} for c in rg.BOUND}

    def observe(self):
        return json.loads(json.dumps(self.running))

    def deploy(self, sha, images=None):
        """Put a release on production: its source SHA, its configuration, and exactly the image IDs it bound (a
        release that changes no image input keeps the images that already run, so the SHA alone cannot name them)."""
        ids = images or bound(sha)
        self.running = {c: {"image": ids[c], "config": config(c), "git_sha": sha} for c in rg.BOUND}

    @classmethod
    def from_state(cls, state):
        """Production as the ledger says it should be: the images it recorded, its configuration and its source SHA."""
        prod = cls(PARENT)
        if not isinstance(state, dict) or not state.get("last_sha"):
            return prod
        ids = state.get("bound_images") or bound(state["last_sha"])
        recorded = state.get("configs") or configs()
        for c in rg.BOUND:
            prod.running[c] = {"image": ids[c], "config": recorded.get(c, config(c)), "git_sha": state["last_sha"]}
        return prod


STATE = {"last_sequence": 6, "last_sha": PARENT, "seen": [], "images": images(PARENT), "configs": configs(),
         "bound_images": bound(PARENT), "bound_inputs": INPUTS, "bound_driver_sha256": DRIVER}


def seed(ledger: Path, state: dict) -> None:
    """A ledger with the history it would have on a real host: one baseline event that agrees on what runs and on
    the floors (the host refuses a ledger without history, or one that disagrees with it)."""
    ledger.write_text(json.dumps(state))
    rg.history_path(ledger).write_bytes(rg.canonical({
        "event": "bootstrap", "sha": state.get("last_sha"), "sequence": state.get("last_sequence", 0),
        "policy_version": state.get("min_policy_version", 1), "images": state.get("images"),
        "configs": state.get("configs"), "at": NOW.isoformat()}) + b"\n")


def transact(keys, ledger, m, signer="gateway", *, policy_over=None, min_version=None, apply=lambda m: None,
             host=None, prod=None):
    raw = rg.canonical(m)
    praw, psig = signed_policy(keys, **(policy_over or {}))
    prod = prod or Production.from_state(
        json.loads(ledger.read_text()) if ledger.exists() and ledger.read_text().startswith("{\"") else {})

    def deploy(manifest):
        apply(manifest)                    # the driver; raising leaves production unchanged and the ledger pending
        prod.deploy(manifest["sha"], manifest["images"])
    return rg.release_transaction(ledger, raw, rg.sign(raw, keys[signer][0], rg.NS_RELEASE), policy_bytes=praw,
                                  policy_sig=psig, founder_key=keys["founder"][1], host_facts=host or facts(),
                                  now=NOW, apply=deploy, observe=prod.observe)


def release(keys, policy, m, signer="gateway", *, host=None, state=None, namespace=rg.NS_RELEASE, raw=None):
    raw = raw if raw is not None else rg.canonical(m)
    sig = rg.sign(raw, keys[signer][0], namespace)
    return rg.verify_release(raw, sig, policy=policy, founder_key=keys["founder"][1], host_facts=host or facts(),
                             state=STATE if state is None else state, now=NOW)


def refused(match, fn, *args, **kwargs):
    with pytest.raises(rg.Refused, match=match):
        fn(*args, **kwargs)


# --------------------------------------------------------------------------- the autonomous path works

def test_a_low_risk_release_signed_by_the_gateway_is_accepted_and_recorded(keys, policy, tmp_path):
    m = manifest()
    rg.gateway_approve(m, policy, now=NOW, diff=DIFF)
    assert release(keys, policy, m)["sha"] == SHA
    ledger, applied = tmp_path / "ledger.json", []
    seed(ledger, STATE)
    transact(keys, ledger, m, apply=applied.append)
    state = json.loads(ledger.read_text())
    assert applied == [m] and "pending" not in state
    assert state["last_sequence"] == 7 and state["last_sha"] == SHA and len(state["seen"]) == 1


def test_a_high_risk_or_migration_release_signed_by_the_founder_is_accepted(keys, policy):
    paths = ["migrations/versions/x.py", ".github/workflows/ci.yml"]
    m = manifest(changed_paths=paths, migration_to="abcdef012345", approver="founder")
    assert release(keys, policy, m, "founder", host=facts(changed_paths=paths))["migration_to"] == "abcdef012345"


# --------------------------------------------------------------------------- replay and ordering

def test_replaying_an_applied_manifest_is_refused(keys, policy, tmp_path):
    m = manifest()
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    transact(keys, ledger, m)
    state = json.loads(ledger.read_text()) | {"last_sha": PARENT, "last_sequence": 6}   # even if sequence is reset
    refused("replay", release, keys, policy, m, state=state)
    refused("replay", transact, keys, ledger, m)


@pytest.mark.parametrize("sequence", [6, 5, 1])
def test_a_sequence_at_or_below_the_last_release_is_refused(keys, policy, sequence):
    refused("sequence", release, keys, policy, manifest(sequence=sequence))


def test_a_release_that_does_not_continue_from_the_applied_one_is_refused(keys, policy):
    refused("does not continue", release, keys, policy, manifest(parent_sha=OTHER))
    refused("does not descend", release, keys, policy, manifest(), host=facts(ancestor_of_parent=False))


# --------------------------------------------------------------------------- tampering and wrong content

def test_a_manifest_changed_after_signing_is_refused(keys, policy):
    m = manifest()
    raw = rg.canonical(m)
    sig = rg.sign(raw, keys["gateway"][0], rg.NS_RELEASE)
    forged = rg.canonical(m | {"sha": OTHER})
    refused("not signed", rg.verify_release, forged, sig, policy=policy, founder_key=keys["founder"][1],
            host_facts=facts(sha=OTHER), state=STATE, now=NOW)


def test_a_non_canonical_encoding_is_refused(keys, policy):
    refused("canonical", release, keys, policy, manifest(), raw=json.dumps(manifest(), indent=1).encode())


def test_the_host_recomputes_content_and_refuses_any_mismatch(keys, policy):
    refused("different commit", release, keys, policy, manifest(), host=facts(sha=OTHER))
    refused("payload digest", release, keys, policy, manifest(), host=facts(payload_digest="0" * 64))
    refused("another repository", release, keys, policy, manifest(), host=facts(repository="evil/os"))


def test_understating_the_changed_paths_cannot_hide_a_high_risk_change(keys, policy):
    # The manifest lists only harmless paths; the host's own diff also touches the deploy workflow.
    refused("changed paths differ", release, keys, policy, manifest(),
            host=facts(changed_paths=[*LOW, ".github/workflows/ci.yml"]))


# --------------------------------------------------------------------------- who may approve what

@pytest.mark.parametrize("path", ["app/api_auth/__init__.py", "app/__init__.py", "app/models.py",
                                  "app/api_auth.cpython-312-x86_64-linux-gnu.so", "skills/x/SKILL.md", "tests/conftest.py",
                                  "desk/src/App.tsx", "app/static/desk.html", "docs/security/RELEASE_GATEWAY.md",
                                  "docs/../scripts/x.sh", "./docs/x.md", "docs/\u00e9.md", '"docs/x.md"', "docs//x.md",
                                  ".github/workflows/ci.yml", "agents/release_policy.json", "scripts/deploy-company-os.sh",
                                  "app/release_gateway.py", "app/stage_c_worker.py", "migrations/versions/x.py",
                                  "docker-compose.yml", "requirements.txt", "CLAUDE.md", "app/api_auth.py"], ids=['auth-package', 'app-init', 'models', 'native-auth', 'skill', 'test-config', 'desk-src', 'desk-static', 'gateway-doc', 'parent-path', 'dot-path', 'unicode', 'quoted', 'empty-part', 'ci', 'policy', 'deploy', 'gateway-code', 'stagec-worker', 'migration', 'compose', 'requirements', 'claude', 'flat-auth'])
def test_the_gateway_cannot_release_a_high_risk_path(keys, policy, path):
    paths = [*LOW, path]
    m = manifest(changed_paths=paths)
    refused("founder", rg.gateway_approve, m, policy, now=NOW, diff=DIFF)
    refused("high-risk", release, keys, policy, m, host=facts(changed_paths=paths))   # even with a stolen gateway key


def test_the_gateway_cannot_authorize_a_migration(keys, policy):
    m = manifest(migration_to="abcdef012345")
    refused("founder", rg.gateway_approve, m, policy, now=NOW, diff=DIFF)
    refused("migration", release, keys, policy, m)


def test_an_agent_key_or_the_wrong_role_key_is_refused(keys, policy):
    refused("not signed by the gateway", release, keys, policy, manifest(), "agent")
    refused("not signed by the founder", release, keys, policy, manifest(approver="founder"), "gateway")


def test_a_signature_from_another_namespace_is_refused(keys, policy):
    # A founder policy signature must never double as a release approval.
    refused("not signed", release, keys, policy, manifest(approver="founder"), "founder", namespace=rg.NS_POLICY)


def test_turning_off_automatic_release_leaves_only_founder_releases(keys):
    raw, sig = signed_policy(keys, auto_release=False)
    policy = rg.load_policy(raw, sig, keys["founder"][1])
    refused("switched off", rg.gateway_approve, manifest(), policy, now=NOW, diff=DIFF)
    refused("switched off", release, keys, policy, manifest())
    assert release(keys, policy, manifest(approver="founder"), "founder")


# --------------------------------------------------------------------------- evidence

@pytest.mark.parametrize("checks", [
    None,
    {"runner": "github-actions", "sha": SHA, "payload_digest": DIGEST, "passed": True},   # agent-editable CI
    {"runner": "gateway", "sha": OTHER, "payload_digest": DIGEST, "passed": True},
    {"runner": "gateway", "sha": SHA, "payload_digest": "0" * 64, "passed": True},
    {"runner": "gateway", "sha": SHA, "payload_digest": DIGEST, "passed": False},
])
def test_without_passing_trusted_checks_for_this_exact_payload_nothing_ships(keys, policy, checks):
    m = manifest()
    m["evidence"] = m["evidence"] | {"trusted_checks": checks}
    refused("trusted checks", rg.gateway_approve, m, policy, now=NOW, diff=DIFF)
    refused("trusted checks", release, keys, policy, m)


@pytest.mark.parametrize("review, why", [
    (lambda: None, "independent review missing"),
    (lambda: ["x"], "independent review missing"),
    (lambda: signed_review() | {"nonce": "zz"}, "independent review missing"),
    (lambda: signed_review(key="agent"), "not signed by the enrolled reviewer"),          # the worker forging it
    (lambda: signed_review(key="founder"), "not signed by the enrolled reviewer"),
    (lambda: signed_review(reviewer="claude"), "not signed by a reviewer identity enrolled"),
    (lambda: signed_review(reviewer="Codex "), "not signed by a reviewer identity enrolled"),
    (lambda: signed_review(nonce="cd" * 16) | {"nonce": NONCE}, "another diff"),         # reused for another request
    (lambda: signed_review(diff=DIFF + "+sneaked in\n"), "another diff"),                  # reviewed a different diff
    (lambda: signed_review(sha=OTHER), "another diff"),
    (lambda: signed_review(base=OTHER), "another diff"),
    (lambda: signed_review(output={"verdict": "REJECT", "fingerprint": rg.review_packet(
        "seerxo/os", PARENT, SHA, DIFF, NONCE)["fingerprint"], "findings": ["no"]}), "does not approve"),
    (lambda: signed_review(output={"verdict": "APPROVE", "fingerprint": "f" * 64, "findings": []}), "does not approve"),
    (lambda: signed_review(att_over={"prompt_sha256": "0" * 64}), "other instructions"),
    (lambda: signed_review(issued=NOW - timedelta(days=2)), "stale"),
    (lambda: signed_review(issued=NOW + timedelta(hours=1)), "future"),
    (lambda: signed_review(att_over={"extra": 1}), "fields"),
], ids=['missing', 'list', 'nonce-shape', 'agent-key', 'founder-key', 'reviewer', 'reviewer-case', 'nonce', 'diff', 'sha', 'base', 'reject', 'fingerprint', 'prompt', 'stale', 'future', 'extra'])
def test_a_signed_independent_review_of_this_exact_diff_is_required(keys, policy, review, why):
    m = manifest()
    m["evidence"] = m["evidence"] | {"review": review()}
    refused(why, rg.gateway_approve, m, policy, now=NOW, diff=DIFF)
    refused(why, release, keys, policy, m)


def test_a_signed_review_cannot_be_moved_onto_a_tampered_signature(keys, policy):
    review = signed_review()
    review["attestation"] = review["attestation"] | {"verdict": "APPROVE", "issued_at": NOW.isoformat()}
    review["signature"] = signed_review(output={"verdict": "REJECT", "fingerprint": "x", "findings": []})["signature"]
    m = manifest()
    m["evidence"] = m["evidence"] | {"review": review}
    refused("not signed by the enrolled reviewer", release, keys, policy, m)


def test_the_host_reviews_its_own_diff_not_the_gateways(keys, policy):
    # The gateway (or a stolen gateway key) cannot pair a harmless reviewed diff with different shipped content.
    refused("another diff", release, keys, policy, manifest(), host=facts(diff=DIFF.replace("+new", "+evil")))
    refused("could not compute", release, keys, policy, manifest(), host=facts(diff=None))


def test_even_a_founder_signed_release_needs_the_independent_review(keys, policy):
    m = manifest(approver="founder")
    m["evidence"] = m["evidence"] | {"review": signed_review(key="founder")}
    refused("not signed by the enrolled reviewer", release, keys, policy, m, "founder")


# --------------------------------------------------------------------------- time and policy binding

@pytest.mark.parametrize("over, why", [
    ({"expires_at": (NOW - timedelta(seconds=1)).isoformat()}, "expired"),
    ({"issued_at": (NOW + timedelta(hours=1)).isoformat()}, "future"),
    ({"issued_at": (NOW - timedelta(days=2)).isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()},
     "lifetime"),
    ({"expires_at": "2026-10-17T14:00:00"}, "timezone"),
    ({"policy_version": 2}, "policy version"),
])
def test_stale_future_or_other_policy_manifests_are_refused(keys, policy, over, why):
    refused(why, release, keys, policy, manifest(**over))


def test_only_a_founder_signed_policy_counts(keys):
    raw, sig = signed_policy(keys, signer="gateway")
    refused("founder key", rg.load_policy, raw, sig, keys["founder"][1])
    raw, sig = signed_policy(keys)
    tampered = rg.canonical(json.loads(raw) | {"auto_release": True, "high_risk_paths": []})
    refused("founder key", rg.load_policy, tampered, sig, keys["founder"][1])


@pytest.mark.parametrize("over, why", [
    ({"require_trusted_checks": False}, "switch off"),
    ({"require_independent_review": False}, "switch off"),
    ({"extra": 1}, "fields"),
    ({"auto_release": "false"}, "true or false"),
    ({"high_risk_paths": []}, "malformed"),
    ({"require_trusted_checks": "yes"}, "switch off"),
    ({"max_changed_paths": "40"}, "positive integer"),
    ({"max_changed_paths": 0}, "positive integer"),
    ({"gateway_key": None}, "non-empty strings"),
    ({"reviewer_keys": {}}, "disjoint"),
    ({"coders": ["codex"]}, "disjoint"),
    ({"reviewer_keys": {"founder": "ssh-ed25519 AAAA"}}, "disjoint"),
    ({"reviewer_keys": {"codex": ""}}, "disjoint"),
])
def test_even_a_founder_signed_policy_cannot_remove_the_floor(keys, over, why):
    raw, sig = signed_policy(keys, **over)
    refused(why, rg.load_policy, raw, sig, keys["founder"][1])


def test_the_gateway_key_cannot_be_the_founder_key(keys):
    raw, sig = signed_policy(keys, gateway_key=keys["founder"][1])
    refused("must differ", rg.load_policy, raw, sig, keys["founder"][1])


@pytest.mark.parametrize("over, why", [
    ({"sha": "ABC"}, "40 lowercase"), ({"migration_to": "zz"}, "12 lowercase"), ({"sequence": 0}, "positive"),
    ({"approver": "agent"}, "approver"), ({"version": 3}, "version"), ({"payload_digest": "x"}, "sha256"),
    ({"sequence": True}, "positive"), ({"policy_version": True}, "integer"), ({"repository": ["seerxo/os"]}, "strings"),
    ({"issued_at": 5}, "ISO-8601"), ({"issued_at": "yesterday"}, "ISO-8601"), ({"evidence": ["x"]}, "object"),
])
def test_malformed_manifests_are_refused_before_any_signature_work(keys, policy, over, why):
    refused(why, release, keys, policy, manifest(**over))


def test_classification_fails_closed(policy):
    assert rg.classify(LOW, policy) == "low"
    assert rg.classify([], policy) == "high"                                          # unknown change set
    assert rg.classify([f"desk/{i}.ts" for i in range(policy["max_changed_paths"] + 1)], policy) == "high"


def test_verify_never_raises_on_garbage(keys):
    assert rg.verify(b"x", "not a signature", keys["gateway"][1], rg.NS_RELEASE) is False
    assert rg.verify(b"x", "", "not-a-key", rg.NS_RELEASE) is False


# --------------------------------------------------------------------------- first release, lost ledger, crashes

def test_without_a_bootstrapped_baseline_nothing_is_released_not_even_by_the_founder(keys, policy, tmp_path):
    for state in ({}, {"last_sequence": 0}):
        refused("not bootstrapped", release, keys, policy, manifest(), state=state)
        refused("not bootstrapped", release, keys, policy, manifest(approver="founder"), "founder", state=state)


def test_deleting_the_ledger_does_not_reopen_automatic_release(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    transact(keys, ledger, manifest())
    ledger.unlink()
    refused("not bootstrapped", transact, keys, ledger, manifest(sequence=8, parent_sha=SHA))
    refused("not bootstrapped", transact, keys, ledger, manifest(sequence=8, parent_sha=SHA, approver="founder"),
            "founder")


def test_an_unreadable_ledger_refuses_everything(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text("{not json")
    refused("unreadable", transact, keys, ledger, manifest(approver="founder"), "founder")


def test_a_crash_or_failure_during_apply_fails_closed(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)

    def boom(m):
        raise RuntimeError("deploy driver died")

    with pytest.raises(RuntimeError):
        transact(keys, ledger, manifest(), apply=boom)
    assert json.loads(ledger.read_text())["pending"]
    refused("reconcile", transact, keys, ledger, manifest())                          # not even a retry of itself
    refused("reconcile", transact, keys, ledger, manifest(sequence=9, approver="founder"), "founder")


def test_an_older_founder_signed_policy_cannot_be_replayed(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    transact(keys, ledger, manifest(policy_version=2), policy_over={"version": 2})
    assert json.loads(ledger.read_text())["min_policy_version"] == 2
    refused("older than the newest", transact, keys, ledger, manifest(sequence=8, parent_sha=SHA))


def test_the_transaction_holds_one_lock_for_verify_apply_and_record(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    seen = []

    def apply(m):
        # While this release is applying, a second process cannot even read the ledger to verify.
        import fcntl
        with open(ledger.with_name(ledger.name + ".lock"), "a") as other:
            with pytest.raises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        seen.append(m["sha"])

    transact(keys, ledger, manifest(), apply=apply)
    assert seen == [SHA]


# --------------------------------------------------------------------------- the host's own diff

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def test_the_host_diff_lists_both_sides_of_a_rename_and_never_quotes_a_path(tmp_path, policy):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    (repo / "scripts").mkdir()
    (repo / "scripts/deploy.sh").write_text("echo deploy\n")
    (repo / "docs").mkdir()
    (repo / "docs/a.md").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "scripts/deploy.sh", "docs/deploy.md")                  # hide a high-risk file by renaming it
    (repo / "docs/\u00e9.md").write_text("x\n")                               # a name git would C-quote
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    paths = rg.git_changed_paths(repo, base, git(repo, "rev-parse", "HEAD"))
    assert "scripts/deploy.sh" in paths and "docs/deploy.md" in paths and "docs/\u00e9.md" in paths
    assert rg.classify(paths, policy) == "high"
    assert rg.classify(["docs/deploy.md"], policy) == "low"                 # the rename alone would have looked low


@pytest.mark.parametrize("who", ["founder", "gateway"])
def test_a_reviewer_key_cannot_be_the_founder_or_gateway_key(keys, who):
    raw, sig = signed_policy(keys, reviewer_keys={"codex": keys[who][1]})
    refused("must differ", rg.load_policy, raw, sig, keys["founder"][1])


# --------------------------------------------------------------------------- production identity (host, under the lock)

def bootstrapped(tmp_path, sha=PARENT):
    ledger = tmp_path / "ledger.json"
    seed(ledger, {**STATE, "last_sha": sha, "images": images(sha)})
    return ledger


@pytest.mark.parametrize("drift", [
    lambda p: p.running["worker"].update(git_sha=OTHER),                       # components disagree on the SHA
    lambda p: p.running["reasoner"].update(image=image("reasoner", OTHER)),  # one image swapped
    lambda p: p.deploy(OTHER),                                                 # legacy CI/SSH deploy happened
    lambda p: p.running.pop("reasoner"),                                       # a component not observable
    lambda p: p.running["api"].update(image="company-os-api:latest"),         # a tag is not identity
])
def test_production_that_is_not_exactly_the_recorded_release_blocks_everything(keys, tmp_path, drift):
    ledger, prod = bootstrapped(tmp_path), Production(PARENT)
    drift(prod)
    before = ledger.read_text()
    refused("BLOCKED", transact, keys, ledger, manifest(), prod=prod)
    refused("BLOCKED", transact, keys, ledger, manifest(approver="founder"), "founder", prod=prod)
    assert ledger.read_text() == before and [e["event"] for e in rg.read_history(ledger)] == ["bootstrap"]   # nothing written


def test_a_ledger_without_recorded_image_identity_blocks(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({k: v for k, v in STATE.items() if k != "images"}))
    refused("no trusted image identity", transact, keys, ledger, manifest())


def test_production_must_run_exactly_the_release_after_apply_or_the_ledger_stays_pending(keys, tmp_path):
    ledger, prod = bootstrapped(tmp_path), Production(PARENT)

    def half_deployed(m):
        prod.deploy(m["sha"])
        prod.running["reasoner"] = {"image": image("reasoner", PARENT), "git_sha": PARENT}   # one did not switch
    with pytest.raises(RuntimeError, match="does not run the release after apply"):
        rg.release_transaction(ledger, rg.canonical(manifest()), rg.sign(rg.canonical(manifest()),
                               keys["gateway"][0], rg.NS_RELEASE), policy_bytes=signed_policy(keys)[0],
                               policy_sig=signed_policy(keys)[1], founder_key=keys["founder"][1],
                               host_facts=facts(), now=NOW, apply=half_deployed, observe=prod.observe)
    assert json.loads(ledger.read_text())["pending"] and [e["event"] for e in rg.read_history(ledger)] == ["bootstrap"]


def test_an_applied_release_records_the_new_image_identity(keys, tmp_path):
    ledger, prod = bootstrapped(tmp_path), Production(PARENT)
    transact(keys, ledger, manifest(), prod=prod)
    state = json.loads(ledger.read_text())
    assert state["last_sha"] == SHA and state["images"] == images(PARENT)      # no image input changed
    assert state["bound_images"] == bound(PARENT) and state["bound_inputs"] == INPUTS
    assert [e["event"] for e in rg.read_history(ledger)] == ["bootstrap", "applied"]


# --------------------------------------------------------------------------- founder bootstrap

HOST = "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def statement(keys, kind="bootstrap", *, signer="founder", namespace=None, **over):
    praw = signed_policy(keys)[0]
    base = {"kind": kind, "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "cd" * 16,
            "images": images(PARENT), "configs": configs(), "issued_at": NOW.isoformat(),
            "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    if kind == "bootstrap":
        base |= {"policy_sha256": __import__("hashlib").sha256(praw).hexdigest(), "release_sha": PARENT}
    raw = rg.canonical(base | over)
    ns = namespace or (rg.NS_BOOTSTRAP if kind == "bootstrap" else rg.NS_RECOVERY)
    return raw, rg.sign(raw, keys[signer][0], ns)


def do_bootstrap(keys, ledger, raw_sig, prod=None, host=HOST):
    praw, psig = signed_policy(keys)
    return rg.bootstrap(ledger, raw_sig[0], raw_sig[1], founder_key=keys["founder"][1], policy_bytes=praw,
                        policy_sig=psig, host_id=host, observe=(prod or Production(PARENT)).observe, now=NOW)


def test_a_founder_signed_bootstrap_matching_production_establishes_the_baseline(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    state = do_bootstrap(keys, ledger, statement(keys))
    assert state["last_sha"] == PARENT and state["images"] == images(PARENT) and state["last_sequence"] == 0
    assert "bound_images" not in state                                   # the old verifier never bound an image
    assert [e["event"] for e in rg.read_history(ledger)] == ["bootstrap"]
    refused("no bound release runs on this host", transact, keys, ledger, manifest(sequence=1))
    record = {"status": "ready", "inputs_digest": INPUTS, "images": bound(PARENT)}
    assert transact(keys, ledger, manifest(sequence=1, approver="founder"), "founder",
                    host=facts(build_record=record))["sha"] == SHA      # the first release binds the images
    after = manifest(sequence=2, parent_sha=SHA,
                     evidence={"trusted_checks": {"runner": "gateway", "sha": SHA, "payload_digest": DIGEST,
                                                  "passed": True},
                               "review": signed_review(base=SHA)})
    assert transact(keys, ledger, after)["sha"] == SHA                  # the gateway may now release


@pytest.mark.parametrize("make, why", [
    (lambda k: statement(k, signer="gateway"), "not signed by the pinned founder"),
    (lambda k: statement(k, namespace=rg.NS_POLICY), "not signed by the pinned founder"),
    (lambda k: statement(k, namespace=rg.NS_RECOVERY), "not signed by the pinned founder"),
    (lambda k: statement(k, host_id="ffff" * 8), "another host"),
    (lambda k: statement(k, repository="evil/os"), "another repository"),
    (lambda k: statement(k, policy_sha256="0" * 64), "different policy"),
    (lambda k: statement(k, expires_at=(NOW - timedelta(seconds=1)).isoformat()), "expired"),
    (lambda k: statement(k, issued_at=(NOW + timedelta(hours=1)).isoformat()), "future"),
    (lambda k: statement(k, release_sha=OTHER), "does not match the bootstrap"),       # production runs PARENT
    (lambda k: statement(k, images=images(OTHER)), "does not match the bootstrap"),
    (lambda k: statement(k, images={"api": image("api", PARENT)}), "image ID"),
    (lambda k: statement(k, nonce="1"), "nonce"),
    (lambda k: statement(k, extra=1), "shape"),
], ids=['gateway-key', 'policy-ns', 'recovery-ns', 'host', 'repo', 'policy', 'expired', 'future', 'sha', 'images', 'image-shape', 'nonce', 'extra'])
def test_an_invalid_bootstrap_is_refused_and_writes_nothing(keys, tmp_path, make, why):
    ledger = tmp_path / "ledger.json"
    refused(why, do_bootstrap, keys, ledger, make(keys))
    assert not ledger.exists() and not rg.history_path(ledger).exists()


def test_bootstrap_without_a_host_identity_is_refused(keys, tmp_path):
    refused("machine-id", do_bootstrap, keys, tmp_path / "ledger.json", statement(keys), host="")


def test_bootstrap_cannot_run_twice_or_reset_a_ledger(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    st = statement(keys)
    do_bootstrap(keys, ledger, st)
    refused("cannot reset", do_bootstrap, keys, ledger, st)                          # replay
    ledger.unlink()                                                                  # "reset" by deletion
    refused("cannot reset", do_bootstrap, keys, ledger, statement(keys, nonce="ef" * 16))
    refused("not bootstrapped", transact, keys, ledger, manifest(sequence=1))         # and nothing auto-releases


# --------------------------------------------------------------------------- founder recovery of a lost ledger

def lose_ledger_after_one_release(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    do_bootstrap(keys, ledger, statement(keys))
    m = manifest(sequence=1, approver="founder")
    prod = Production(PARENT)
    record = {"status": "ready", "inputs_digest": INPUTS, "images": bound(PARENT)}
    transact(keys, ledger, m, "founder", host=facts(build_record=record), prod=prod)
    ledger.unlink()
    return ledger, m, prod


def recovery(keys, ledger, prod, **over):
    digest = __import__("hashlib").sha256(rg.history_path(ledger).read_bytes()).hexdigest()
    running = {c: prod.running[c]["image"] for c in rg.COMPONENTS}       # what production runs now
    raw_sig = statement(keys, "recovery", **({"history_sha256": digest, "last_sha": SHA, "last_sequence": 1,
                                              "images": running} | over))
    praw, psig = signed_policy(keys)
    return raw_sig, lambda: rg.recover(ledger, raw_sig[0], raw_sig[1], founder_key=keys["founder"][1],
                                       policy_bytes=praw, policy_sig=psig, host_id=HOST, observe=prod.observe,
                                       now=NOW)


def test_recovery_rebuilds_seen_and_the_sequence_floor_so_nothing_replays(keys, tmp_path):
    ledger, m, prod = lose_ledger_after_one_release(keys, tmp_path)
    _, run = recovery(keys, ledger, prod)
    state = run()
    assert state["last_sha"] == SHA and state["last_sequence"] == 1 and state["images"] == images(PARENT)
    assert state["bound_images"] == bound(PARENT) and state["bound_inputs"] == INPUTS
    refused("replay", transact, keys, ledger, m, "founder", prod=prod)                # the applied manifest stays used
    assert [e["event"] for e in rg.read_history(ledger)] == ["bootstrap", "applied", "recovery"]


@pytest.mark.parametrize("over, why", [
    ({"history_sha256": "0" * 64}, "different release history"),
    ({"last_sequence": 0}, "lower the release sequence"),
    ({"last_sha": PARENT}, "does not match the recovery"),   # production runs SHA
    ({"host_id": "ffff" * 8}, "another host"),
])
def test_an_invalid_recovery_is_refused(keys, tmp_path, over, why):
    ledger, _, prod = lose_ledger_after_one_release(keys, tmp_path)
    _, run = recovery(keys, ledger, prod, **over)
    refused(why, run)
    assert not ledger.exists()


def test_recovery_needs_its_own_founder_authorization_and_is_single_use(keys, tmp_path):
    ledger, _, prod = lose_ledger_after_one_release(keys, tmp_path)
    digest = __import__("hashlib").sha256(rg.history_path(ledger).read_bytes()).hexdigest()
    body = {"history_sha256": digest, "last_sha": SHA, "last_sequence": 1,
            "images": {c: prod.running[c]["image"] for c in rg.COMPONENTS}}
    raw, sig = statement(keys, "recovery", namespace=rg.NS_BOOTSTRAP, **body)       # bootstrap authority is not enough
    praw, psig = signed_policy(keys)
    args = dict(founder_key=keys["founder"][1], policy_bytes=praw, policy_sig=psig, host_id=HOST,
                observe=prod.observe, now=NOW)
    refused("not signed by the pinned founder", rg.recover, ledger, raw, sig, **args)
    (raw, sig), run = recovery(keys, ledger, prod)
    run()
    refused("intact", rg.recover, ledger, raw, sig, **args)                          # not over an intact ledger
    ledger.write_text("{corrupt")
    refused("different release history", rg.recover, ledger, raw, sig, **args)       # history moved on: no replay


def test_bootstrap_or_recovery_cannot_run_on_unreadable_history(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    rg.history_path(ledger).write_text("not json\n")
    refused("cannot reset", do_bootstrap, keys, ledger, statement(keys))
    _, run = recovery(keys, ledger, Production(SHA))
    refused("unreadable", run)


# --------------------------------------------------------------------------- S1 mutation survivors (2026-10-17)

def test_identity_needs_a_recorded_image_for_every_component():
    prod = Production(PARENT)
    partial = {c: v for c, v in images(PARENT).items() if c != "reasoner"}
    assert "no trusted image identity" in rg.identity_problem(prod.observe(), PARENT, partial, configs())
    assert "no trusted image identity" in rg.identity_problem(prod.observe(), PARENT, None, configs())


def test_identity_refuses_a_tag_or_malformed_image_even_if_it_matches_the_record():
    observed = {c: {"image": "company-os-api:latest", "config": config(c), "git_sha": PARENT} for c in rg.COMPONENTS}
    recorded = {c: "company-os-api:latest" for c in rg.COMPONENTS}
    assert "identity unavailable" in rg.identity_problem(observed, PARENT, recorded, configs())


def test_bootstrap_refuses_a_host_that_has_a_ledger_even_without_history(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text("{}")
    refused("cannot reset", do_bootstrap, keys, ledger, statement(keys))
    assert not rg.history_path(ledger).exists()


def test_bootstrap_needs_a_full_release_sha_even_if_production_reports_the_same_string(keys, tmp_path):
    prod = Production(PARENT)
    for c in rg.COMPONENTS:
        prod.running[c]["git_sha"] = "main"
    ledger = tmp_path / "ledger.json"
    refused("40-hex", do_bootstrap, keys, ledger, statement(keys, release_sha="main"), prod=prod)
    assert not ledger.exists()


def test_bootstrap_needs_the_founder_signed_policy(keys, tmp_path):
    praw, _ = signed_policy(keys)
    ledger = tmp_path / "ledger.json"
    with pytest.raises(rg.Refused, match="release policy is not signed"):
        rg.bootstrap(ledger, *statement(keys), founder_key=keys["founder"][1], policy_bytes=praw,
                     policy_sig=rg.sign(praw, keys["gateway"][0], rg.NS_POLICY), host_id=HOST,
                     observe=Production(PARENT).observe, now=NOW)
    assert not ledger.exists() and not rg.history_path(ledger).exists()


def test_a_bootstrap_statement_must_say_bootstrap_and_be_canonical(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    body = json.loads(statement(keys)[0])
    for raw, why in ((rg.canonical(body | {"kind": "recovery"}), "wrong shape"),
                     (json.dumps(body, indent=1).encode(), "not canonical")):       # same content, other bytes
        refused(why, do_bootstrap, keys, ledger, (raw, rg.sign(raw, keys["founder"][0], rg.NS_BOOTSTRAP)))
    assert not ledger.exists() and not rg.history_path(ledger).exists()


def test_a_statement_valid_for_longer_than_the_maximum_is_refused(keys, tmp_path):
    over = {"issued_at": (NOW - timedelta(days=2)).isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    refused("too long-lived", do_bootstrap, keys, tmp_path / "ledger.json", statement(keys, **over))


def test_a_statement_must_name_well_formed_image_ids(keys, tmp_path):
    refused("image ID", do_bootstrap, keys, tmp_path / "ledger.json",
            statement(keys, images={c: f"company-os-{c}:latest" for c in rg.COMPONENTS}))


def test_recovery_without_any_history_is_refused_cleanly(keys, tmp_path):
    praw, psig = signed_policy(keys)
    raw, sig = statement(keys, "recovery", history_sha256="0" * 64, last_sha=SHA, last_sequence=1,
                         images=images(SHA))
    refused("no release history", rg.recover, tmp_path / "ledger.json", raw, sig, founder_key=keys["founder"][1],
            policy_bytes=praw, policy_sig=psig, host_id=HOST, observe=Production(SHA).observe, now=NOW)


def test_recovery_keeps_every_applied_digest_and_the_policy_floor_from_history(keys, tmp_path):
    ledger, m, prod = lose_ledger_after_one_release(keys, tmp_path)
    path = rg.history_path(ledger)
    events = rg.read_history(ledger)
    path.write_bytes(b"".join(rg.canonical(e | {"policy_version": 2}) + b"\n" for e in events))   # floor is now 2
    _, run = recovery(keys, ledger, prod)
    refused("older than the newest", run)                                           # a v1 policy cannot recover
    path.write_bytes(b"".join(rg.canonical(e) + b"\n" for e in events))
    _, run = recovery(keys, ledger, prod)
    state = run()
    assert __import__("hashlib").sha256(rg.canonical(m)).hexdigest() in state["seen"]


def test_recovery_needs_a_full_release_sha_even_if_production_reports_the_same_string(keys, tmp_path):
    ledger, _, prod = lose_ledger_after_one_release(keys, tmp_path)
    for c in rg.COMPONENTS:
        prod.running[c]["git_sha"] = "main"
    _, run = recovery(keys, ledger, prod, last_sha="main")
    refused("40-hex", run)
    assert not ledger.exists()


def test_nothing_the_release_ships_is_low_risk_under_the_proposed_policy():
    # The gateway may sign only what never reaches a running image or the host: every shipped path (DEPLOY_PATHS,
    # the deploy script's PATHS) must classify HIGH, so widening low_risk_paths into them fails here first.
    policy = json.loads((Path(__file__).parents[1] / "agents/release_policy.json").read_text())
    directories = {"app", "migrations", "scripts", "agents", "skills", "tests"}
    assert directories < set(rg.DEPLOY_PATHS)
    for root in rg.DEPLOY_PATHS:
        inside = (f"{root}/x.py", f"{root}/sub/README.md", f"{root}/__init__.py") if root in directories else ()
        for path in (root, *inside):
            assert rg.classify([path], policy) == "high", path
    assert rg.classify(["docs/HANDOFF.md"], policy) == "low"


# --------------------------------------------------------------------------- P1-3: the reviewer judges, policy classifies

HIGH = ["migrations/versions/x.py", "app/api_auth.py", "scripts/deploy-company-os.sh"]
REJECTED = {"verdict": "REJECT", "fingerprint": rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE)["fingerprint"],
            "findings": ["drops a column without a backup"]}


def test_the_reviewer_is_told_to_judge_the_diff_not_its_category_or_its_approval():
    prompt = rg.RELEASE_REVIEW_PROMPT.lower()
    assert "reject auth, billing" not in prompt                         # no category veto: HIGH can be approved
    assert "migration" in prompt and "rollback" in prompt               # ...but named for extra care
    assert "signature" in prompt and "never a reason to approve" in prompt
    assert rg.REVIEW_PROMPT_SHA256 == __import__("hashlib").sha256(rg.RELEASE_REVIEW_PROMPT.encode()).hexdigest()
    # The packet carries no approval or risk state the reviewer could lean on.
    assert rg.PACKET_FIELDS == {"kind", "repository", "base", "sha", "nonce", "fingerprint", "diff", "dependencies"}
    # Additive: the dependency evidence is named as gateway/host-produced; the diff's own text stays a claim.
    assert '"dependencies" field' in rg.RELEASE_REVIEW_PROMPT and "remain claims" in rg.RELEASE_REVIEW_PROMPT


def test_high_risk_with_founder_signature_and_reviewer_approve_is_accepted(keys, policy):
    m = manifest(changed_paths=HIGH, migration_to="abcdef012345", approver="founder")
    assert rg.classify(HIGH, policy) == "high"                          # deterministic, by policy, never the model
    assert release(keys, policy, m, "founder", host=facts(changed_paths=HIGH))["sha"] == SHA


def test_high_risk_without_the_founder_signature_is_refused(keys, policy):
    refused("founder signature required", release, keys, policy, manifest(changed_paths=HIGH),
            host=facts(changed_paths=HIGH))
    refused("not signed by the founder", release, keys, policy, manifest(changed_paths=HIGH, approver="founder"),
            "gateway", host=facts(changed_paths=HIGH))


@pytest.mark.parametrize("review, why", [
    (lambda: signed_review(output=REJECTED), "does not approve"),       # a founder signature never overrides REJECT
    (lambda: signed_review(key="agent"), "not signed by the enrolled reviewer"),
    (lambda: signed_review(key="founder"), "not signed by the enrolled reviewer"),
    (lambda: signed_review(diff=DIFF + "+more\n"), "another diff"),
    (lambda: signed_review(att_over={"prompt_sha256": "0" * 64}), "other instructions"),
    (lambda: None, "independent review missing"),
])
def test_high_risk_founder_signed_but_without_a_valid_approving_review_is_refused(keys, policy, review, why):
    m = manifest(changed_paths=HIGH, migration_to="abcdef012345", approver="founder")
    m["evidence"] = m["evidence"] | {"review": review()}
    refused(why, release, keys, policy, m, "founder", host=facts(changed_paths=HIGH))


def test_a_rollback_to_an_older_commit_is_refused_even_founder_signed(keys, policy):
    target = OTHER                                                      # not a descendant of the applied release
    # Rolling back is a new reviewed commit that descends from the applied release (a revert). Pointing production
    # at an older tree directly, trusted history or not, never verifies: no emergency bypass.
    m = manifest(sha=target, approver="founder")
    refused("descend|different commit|continue", release, keys, policy, m, "founder",
            host=facts(sha=target, ancestor_of_parent=False))


# --------------------------------------------------------------------------- P2-4: configuration is identity

@pytest.mark.parametrize("recorded", [None, {"api": "0" * 64}, {c: "not-a-digest" for c in rg.COMPONENTS}])
def test_identity_needs_a_recorded_configuration_for_every_component(recorded):
    assert "no trusted container configuration" in rg.identity_problem(Production(PARENT).observe(), PARENT,
                                                                       images(PARENT), recorded)


def test_the_same_image_with_another_configuration_is_blocked(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    prod = Production(PARENT)
    prod.running["worker"]["config"] = "f" * 64                     # e.g. recreated privileged or with docker.sock
    refused("BLOCKED: worker: container configuration", transact, keys, ledger, manifest(), prod=prod)
    assert "pending" not in json.loads(ledger.read_text())


def test_the_configuration_after_apply_is_recorded_from_observation(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    transact(keys, ledger, manifest())
    state = json.loads(ledger.read_text())
    assert state["configs"] == configs() and rg.read_history(ledger)[-1]["configs"] == configs()


def test_bootstrap_records_the_observed_configuration(keys, tmp_path):
    state = do_bootstrap(keys, tmp_path / "ledger.json", statement(keys))
    assert state["configs"] == configs()


# --------------------------------------------------------------------------- V3-3: the founder attests configuration

@pytest.mark.parametrize("bad, why", [
    ({"api": "0" * 64}, "configuration digest"),                               # the statement itself is checked
    ({c: "not-hex" for c in rg.COMPONENTS}, "configuration digest"),
    ({**configs(), "worker": "f" * 64}, "does not match the bootstrap"),       # production runs another config
])
def test_the_bootstrap_statement_must_name_the_running_configuration(keys, tmp_path, bad, why):
    ledger = tmp_path / "ledger.json"
    refused(why, do_bootstrap, keys, ledger, statement(keys, configs=bad))
    assert not ledger.exists()


def test_the_recovery_statement_must_name_the_running_configuration(keys, tmp_path):
    ledger, _, prod = lose_ledger_after_one_release(keys, tmp_path)
    _, run = recovery(keys, ledger, prod, configs={**configs(), "api": "e" * 64})
    refused("does not match the recovery", run)
    assert not ledger.exists()


# --------------------------------------------------------------------------- V3-11: history file handling

def test_history_is_never_written_through_a_link(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    victim = tmp_path / "victim"
    rg.history_path(ledger).symlink_to(victim)                     # dangling: exists() is False
    with pytest.raises(OSError):
        do_bootstrap(keys, ledger, statement(keys))
    assert not victim.exists() and not ledger.exists()


def test_history_takes_the_shared_mode_and_the_directory_group(tmp_path):
    other = next((g for g in os.getgroups() if g != os.stat(tmp_path).st_gid), None)
    ledger = tmp_path / "ledger.json"
    path = rg.history_path(ledger)
    path.write_text("")
    path.chmod(0o644)                                              # an older, wider file
    if other is not None:
        os.chown(tmp_path, -1, other)                              # the directory's group is the gateway's group
    rg._append_history(ledger, {"event": "x"})
    assert path.stat().st_mode & 0o777 == 0o640
    if other is not None:
        assert path.stat().st_gid == other


# --------------------------------------------------------------------------- F4: founder reconcile of `pending`

def pending_after_failed_apply(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, {**STATE, "last_sequence": 0, "seen": []})              # a bound release already runs
    m = manifest(sequence=1)
    prod = Production(PARENT)

    def fail(_):
        raise RuntimeError("driver exited 1")
    with pytest.raises(RuntimeError):
        transact(keys, ledger, m, apply=fail, prod=prod)
    digest = __import__("hashlib").sha256(rg.canonical(m)).hexdigest()
    assert json.loads(ledger.read_text())["pending"] == digest
    return ledger, m, digest, prod


def reconcile_statement(keys, digest, *, outcome="failed", release_sha=PARENT, namespace=None, **over):
    body = {"kind": "reconcile", "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "ef" * 16,
            "pending_digest": digest, "outcome": outcome, "release_sha": release_sha, "images": images(release_sha),
            "configs": configs(), "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(body | over)
    return raw, rg.sign(raw, keys["founder"][0], namespace or rg.NS_RECONCILE)


def do_reconcile(keys, ledger, raw_sig, prod):
    praw, psig = signed_policy(keys)
    return rg.reconcile(ledger, raw_sig[0], raw_sig[1], founder_key=keys["founder"][1], policy_bytes=praw,
                        policy_sig=psig, host_id=HOST, observe=prod.observe, now=NOW)


@pytest.mark.parametrize("outcome", ["failed", "abandoned"])
def test_reconcile_a_failed_release_keeps_the_old_release_and_burns_the_manifest(keys, tmp_path, outcome):
    ledger, m, digest, prod = pending_after_failed_apply(keys, tmp_path)
    state = do_reconcile(keys, ledger, reconcile_statement(keys, digest, outcome=outcome), prod)
    assert "pending" not in state and state["last_sha"] == PARENT and state["last_sequence"] == 1
    assert digest in state["seen"] and state["images"] == images(PARENT) and state["configs"] == configs()
    assert rg.read_history(ledger)[-1]["event"] == "reconcile" and rg.read_history(ledger)[-1]["outcome"] == outcome
    refused("replay|sequence", transact, keys, ledger, m, prod=prod)            # the same manifest never applies


def test_reconcile_an_applied_release_records_what_runs(keys, tmp_path):
    ledger, m, digest, prod = pending_after_failed_apply(keys, tmp_path)
    prod.deploy(SHA, bound(PARENT))                                       # it did switch, the record failed
    state = do_reconcile(keys, ledger, reconcile_statement(keys, digest, outcome="applied", release_sha=SHA,
                                                           images=images(PARENT)), prod)
    assert state["last_sha"] == SHA and state["last_sequence"] == 1 and state["images"] == images(PARENT)
    assert state["bound_images"] == bound(PARENT) and state["bound_inputs"] == INPUTS


@pytest.mark.parametrize("make, why", [
    (lambda k, d: reconcile_statement(k, d, namespace=rg.NS_RECOVERY), "not signed by the pinned founder"),
    (lambda k, d: reconcile_statement(k, d, namespace=rg.NS_BOOTSTRAP), "not signed by the pinned founder"),
    (lambda k, d: reconcile_statement(k, "0" * 64), "another pending"),
    (lambda k, d: reconcile_statement(k, d, outcome="ok"), "outcome"),
    (lambda k, d: reconcile_statement(k, d, outcome="applied"), "pending release"),        # PARENT is not the manifest
    (lambda k, d: reconcile_statement(k, d, outcome="applied", release_sha=SHA), "does not match"),  # still PARENT
    (lambda k, d: reconcile_statement(k, d, release_sha=SHA), "previously recorded"),
    (lambda k, d: reconcile_statement(k, d, configs={**configs(), "api": "e" * 64}), "does not match"),
    (lambda k, d: reconcile_statement(k, d, host_id="ffff" * 8), "another host"),
    (lambda k, d: reconcile_statement(k, d, expires_at=(NOW - timedelta(seconds=1)).isoformat()), "expired"),
])
def test_an_invalid_reconcile_is_refused_and_changes_nothing(keys, tmp_path, make, why):
    ledger, _, digest, prod = pending_after_failed_apply(keys, tmp_path)
    before = ledger.read_text()
    refused(why, do_reconcile, keys, ledger, make(keys, digest), prod)
    assert ledger.read_text() == before


def test_reconcile_is_single_use_and_needs_a_pending_release(keys, tmp_path):
    ledger, _, digest, prod = pending_after_failed_apply(keys, tmp_path)
    st = reconcile_statement(keys, digest)
    do_reconcile(keys, ledger, st, prod)
    refused("nothing is pending", do_reconcile, keys, ledger, st, prod)


@pytest.mark.parametrize("current_policy_version", [2, 3])
def test_applied_reconcile_keeps_the_verified_pending_policy_floor(keys, tmp_path, current_policy_version):
    ledger = tmp_path / "ledger.json"
    seed(ledger, {**STATE, "min_policy_version": 1})
    prod = Production(PARENT)
    m = manifest(sequence=7, policy_version=2, approver="founder")

    def switch_then_fail(_):
        prod.deploy(SHA, bound(PARENT))
        raise RuntimeError("record failed after switch")
    with pytest.raises(RuntimeError):
        transact(keys, ledger, m, "founder", policy_over={"version": 2, "auto_release": False},
                 prod=prod, apply=switch_then_fail)
    digest = __import__("hashlib").sha256(rg.canonical(m)).hexdigest()
    raw, signature = reconcile_statement(keys, digest, outcome="applied", release_sha=SHA, images=images(PARENT))
    policy_raw, policy_signature = signed_policy(keys, version=current_policy_version, auto_release=False)
    state = rg.reconcile(ledger, raw, signature, founder_key=keys["founder"][1], policy_bytes=policy_raw,
                         policy_sig=policy_signature, host_id=HOST, observe=prod.observe, now=NOW)
    assert state["min_policy_version"] == 2
    assert rg.read_history(ledger)[-1]["policy_version"] == 2
    old, old_signature = signed_policy(keys, version=1, auto_release=True)
    refused("policy is older", rg.load_policy, old, old_signature, keys["founder"][1],
            min_version=state["min_policy_version"])


@pytest.mark.parametrize("missing", [None, True, 0])
def test_applied_reconcile_refuses_an_unknown_pending_policy_floor(keys, tmp_path, missing):
    ledger, _, digest, prod = pending_after_failed_apply(keys, tmp_path)
    state = json.loads(ledger.read_text())
    state["pending_policy_version"] = missing
    ledger.write_text(json.dumps(state))
    before = ledger.read_bytes()
    prod.deploy(SHA, bound(PARENT))
    refused("pending policy", do_reconcile, keys, ledger,
            reconcile_statement(keys, digest, outcome="applied", release_sha=SHA, images=images(PARENT)), prod)
    assert ledger.read_bytes() == before


# --------------------------------------------------------------------------- V3-1: the ledger lock

def _lock(ledger):
    return ledger.with_name(ledger.name + ".lock")


def test_the_lock_is_created_root_only_and_corrected_if_wider(tmp_path):
    ledger = tmp_path / "ledger.json"
    with rg._locked(ledger):
        assert _lock(ledger).stat().st_mode & 0o777 == 0o600            # never 0644
    _lock(ledger).chmod(0o644)
    with rg._locked(ledger):
        assert _lock(ledger).stat().st_mode & 0o777 == 0o600


def test_a_symlinked_or_hard_linked_lock_is_refused_and_its_target_untouched(tmp_path):
    ledger = tmp_path / "ledger.json"
    victim = tmp_path / "victim"
    victim.write_text("x")
    victim.chmod(0o644)
    _lock(ledger).symlink_to(victim)
    with pytest.raises((OSError, rg.Refused)):
        with rg._locked(ledger):
            pass
    _lock(ledger).unlink()
    os.link(victim, _lock(ledger))
    with pytest.raises(rg.Refused, match="lock"):
        with rg._locked(ledger):
            pass
    assert victim.stat().st_mode & 0o777 == 0o644 and victim.read_text() == "x"


def test_a_lock_owned_by_someone_else_or_in_a_writable_directory_is_refused(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.json"
    with rg._locked(ledger):
        pass
    monkeypatch.setattr(rg.os, "geteuid", lambda: 4242)                # the lock now belongs to "the gateway"
    with pytest.raises(rg.Refused, match="lock"):
        with rg._locked(ledger):
            pass
    monkeypatch.undo()
    tmp_path.chmod(0o770)                                              # group-writable directory: swappable lock
    try:
        with pytest.raises(rg.Refused, match="lock"):
            with rg._locked(ledger):
                pass
    finally:
        tmp_path.chmod(0o700)


def test_a_held_lock_is_a_bounded_clean_refusal_with_nothing_written(keys, tmp_path, monkeypatch):
    import fcntl
    import time
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    before = ledger.read_text()
    with rg._locked(ledger):
        pass
    holder = os.open(_lock(ledger), os.O_RDONLY)                       # someone holds it (another open file)
    fcntl.flock(holder, fcntl.LOCK_EX)
    monkeypatch.setattr(rg, "LOCK_TIMEOUT_S", 0.3)
    applied = []
    started = time.monotonic()
    try:
        refused("lock is busy", transact, keys, ledger, manifest(), apply=applied.append)
    finally:
        os.close(holder)
    assert time.monotonic() - started < 5 and applied == [] and ledger.read_text() == before
    assert [e["event"] for e in rg.read_history(ledger)] == ["bootstrap"]          # nothing appended
    assert rg.LOCK_TIMEOUT_S > 0                                        # production value is finite as well


# --------------------------------------------------------------------------- G4: a declared rollback (founder 2026-10-19)

def applied_event(sha=OTHER, **over):
    """What release_transaction records for an applied release: the trusted evidence a rollback is checked against."""
    return {"event": "applied", "digest": "d" * 64, "sha": sha, "sequence": 3, "payload_digest": DIGEST,
            "images": images(sha), "configs": configs(), "bound_images": bound(sha), "inputs_digest": INPUTS,
            "driver_sha256": DRIVER, "policy_version": 1, "at": NOW.isoformat()} | over


def rollback(keys, policy, history, signer="founder", images=None, host=None, **over):
    m = manifest(approver=signer, rollback_to=OTHER, images=bound(OTHER) if images is None else images) | over
    raw = rg.canonical(m)
    return rg.verify_release(raw, rg.sign(raw, keys[signer][0], rg.NS_RELEASE), policy=policy,
                             founder_key=keys["founder"][1], host_facts=host or facts(), state=STATE, now=NOW,
                             history=history)


def test_a_declared_rollback_is_disabled_even_with_full_evidence(keys, policy):
    # The target's own applied record names the four bound IDs, its image-input digest and its payload, and it is
    # founder-signed and reviewed: still refused, because configuration identity can never match (next test).
    events = [applied_event(), applied_event(PARENT, payload_digest="e" * 64)]
    refused("declared rollback is disabled", rollback, keys, policy, lambda: events)
    refused("declared rollback is disabled", rollback, keys, policy, None)


def test_configuration_identity_differs_for_every_release(keys, policy):
    # Why: the environment digest includes COMPANY_OS_GIT_SHA, which the driver sets per release, so the same
    # container configuration from two releases never has the same identity.
    from app.release_identity import security_config
    info = lambda sha: {"Config": {"Env": ["A=1", f"COMPANY_OS_GIT_SHA={sha}"]}, "HostConfig": {}}
    assert security_config(info("aaaaaaa")) != security_config(info("bbbbbbb"))


def test_a_rollback_needs_the_founder_and_the_reviewer(keys, policy):
    refused("rollback needs the founder", rollback, keys, policy, lambda: [applied_event()], signer="gateway")
    refused("rollback needs the founder", rg.gateway_approve, manifest(rollback_to=OTHER), policy, now=NOW,
            diff=DIFF)
    evidence = manifest()["evidence"] | {"review": signed_review(output={"verdict": "REJECT", "fingerprint": rg.review_packet(
        "seerxo/os", PARENT, SHA, DIFF, NONCE)["fingerprint"], "findings": ["no"]})}
    refused("does not approve", rollback, keys, policy, lambda: [applied_event()], evidence=evidence)


def test_a_malformed_rollback_target_is_refused(keys, policy):
    refused("rollback_to", rollback, keys, policy, lambda: [applied_event()], rollback_to="main")


def test_an_applied_release_records_its_bound_images_for_later_rollbacks(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    transact(keys, ledger, manifest())
    _, event = rg.read_history(ledger)
    assert event["event"] == "applied" and event["sha"] == SHA and event["payload_digest"] == DIGEST
    assert event["bound_images"] == bound(PARENT) and event["inputs_digest"] == INPUTS
    assert event["driver_sha256"] == DRIVER


# --------------------------------------------------------------------------- founder rebase onto a new repository

NEW_REPO, BASE = "seerxo/seerxo-os", "4" * 40


def rebase_policy(keys, version=2, repository=NEW_REPO):
    return signed_policy(keys, version=version, repository=repository)


def applied_once(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    do_bootstrap(keys, ledger, statement(keys))
    prod = Production(PARENT)
    record = {"status": "ready", "inputs_digest": INPUTS, "images": bound(PARENT)}
    transact(keys, ledger, manifest(sequence=1, approver="founder"), "founder", host=facts(build_record=record),
             prod=prod)                                          # production runs SHA (payload DIGEST), sequence 1
    return ledger, prod


def provenance(**over):
    return lambda base, old: {"old_repository": "seerxo/os", "base_on_branch": True, "old_in_new": True,
                              "old_payload_digest": DIGEST} | over


def rebase_statement(keys, ledger, *, signer="founder", namespace=rg.NS_REBASE, policy=None, **over):
    praw = (policy or rebase_policy(keys))[0]
    history = rg.history_path(ledger)
    body = {"kind": "rebase", "host_id": HOST, "repository": NEW_REPO, "branch": "main", "nonce": "ee" * 16,
            "old_repository": "seerxo/os", "old_last_sha": SHA, "old_last_sequence": 1, "old_payload_digest": DIGEST,
            "history_sha256": __import__("hashlib").sha256(history.read_bytes()).hexdigest(), "base_sha": BASE,
            "policy_sha256": __import__("hashlib").sha256(praw).hexdigest(),
            "images": images(PARENT), "configs": configs(), "issued_at": NOW.isoformat(),
            "expires_at": (NOW + timedelta(hours=1)).isoformat()} | over
    raw = rg.canonical(body)
    return raw, rg.sign(raw, keys[signer][0], namespace)


def do_rebase(keys, ledger, prod, raw_sig, *, policy=None, facts_over=None):
    praw, psig = policy or rebase_policy(keys)
    return rg.rebase(ledger, raw_sig[0], raw_sig[1], founder_key=keys["founder"][1], policy_bytes=praw,
                     policy_sig=psig, host_id=HOST, observe=prod.observe, provenance=provenance(**(facts_over or {})),
                     now=NOW)


def new_chain_manifest(keys, sha=OTHER, approver="founder"):
    """A release from the new repository: its parent is the rebase base, its review covers the host's diff."""
    packet = rg.review_packet(NEW_REPO, SHA, sha, DIFF, NONCE)            # the diff starts from what runs (SHA)
    att = rg.attestation("codex", packet, {"verdict": "APPROVE", "fingerprint": packet["fingerprint"],
                                           "findings": []}, NOW.isoformat())
    m = manifest(repository=NEW_REPO, parent_sha=BASE, sha=sha, sequence=2, policy_version=2, approver=approver)
    m["evidence"] = {"trusted_checks": {"runner": "gateway", "sha": sha, "payload_digest": DIGEST, "passed": True},
                     "review": {"nonce": NONCE, "attestation": att,
                                "signature": rg.sign(rg.canonical(att), keys["reviewer"][0], rg.NS_REVIEW)}}
    return m


def test_a_rebase_moves_the_chain_without_deploying_and_only_the_founder_continues_it(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    before, snapshot = json.loads(ledger.read_text()), prod.observe()
    state = do_rebase(keys, ledger, prod, rebase_statement(keys, ledger))
    assert state["last_sha"] == SHA and state["last_sequence"] == 1 and state["chain_base"] == BASE
    assert state["min_policy_version"] == 2 and set(before["seen"]) < set(state["seen"])
    copy, = ledger.parent.glob("ledger.json.pre-rebase-1-*")
    assert json.loads(copy.read_text()) == before
    event = rg.read_history(ledger)[-1]
    assert event["event"] == "rebase" and event["old_payload_digest"] == DIGEST and event["base_sha"] == BASE
    assert prod.observe() == snapshot                                                     # nothing deployed

    v2 = {"version": 2, "repository": NEW_REPO}
    old = manifest(sequence=2, parent_sha=SHA, sha=OTHER)
    refused("older than the newest", transact, keys, ledger, old, prod=prod)            # old policy below the floor
    refused("does not continue", transact, keys, ledger,
            old | {"repository": NEW_REPO, "policy_version": 2, "approver": "founder"},
            "founder", prod=prod, policy_over=v2)                                       # old chain closed
    host = facts(repository=NEW_REPO, sha=OTHER)
    refused("needs the founder", transact, keys, ledger, new_chain_manifest(keys, approver="gateway"), prod=prod,
            host=host, policy_over=v2)                                                  # no automatic first release
    assert transact(keys, ledger, new_chain_manifest(keys), "founder", prod=prod, host=host,
                    policy_over=v2)["sha"] == OTHER
    after = json.loads(ledger.read_text())
    assert after["last_sha"] == OTHER and "chain_base" not in after and after["last_sequence"] == 2


@pytest.mark.parametrize("make, why", [
    (lambda k, l: rebase_statement(k, l, namespace=rg.NS_RECOVERY), "not signed by the pinned founder"),
    (lambda k, l: rebase_statement(k, l, namespace=rg.NS_RELEASE), "not signed by the pinned founder"),
    (lambda k, l: rebase_statement(k, l, namespace=rg.NS_BOOTSTRAP), "not signed by the pinned founder"),
    (lambda k, l: rebase_statement(k, l, signer="gateway"), "not signed by the pinned founder"),
    (lambda k, l: rebase_statement(k, l, kind="recovery"), "wrong shape"),
    (lambda k, l: rebase_statement(k, l, base_tree="5" * 40), "wrong shape"),             # no extra fields
    (lambda k, l: rebase_statement(k, l, repository="seerxo/os"), "another repository"),   # not the new policy's
    (lambda k, l: rebase_statement(k, l, policy_sha256="0" * 64), "different policy"),
    (lambda k, l: rebase_statement(k, l, old_last_sha=PARENT), "another applied release"),
    (lambda k, l: rebase_statement(k, l, old_last_sequence=0), "another applied release"),
    (lambda k, l: rebase_statement(k, l, old_last_sequence=True), "another applied release"),
    (lambda k, l: rebase_statement(k, l, history_sha256="0" * 64), "different release history"),
    (lambda k, l: rebase_statement(k, l, images=images(OTHER)), "does not match the rebase"),
    (lambda k, l: rebase_statement(k, l, old_payload_digest="0" * 64), "payload the host recorded"),
    (lambda k, l: rebase_statement(k, l, old_repository="evil/os"), "another old repository"),
    (lambda k, l: rebase_statement(k, l, base_sha="main"), "40-hex"),
    (lambda k, l: rebase_statement(k, l, expires_at=(NOW - timedelta(seconds=1)).isoformat()), "expired"),
    (lambda k, l: rebase_statement(k, l, host_id="ffff" * 8), "another host"),
], ids=['recovery-ns', 'release-ns', 'bootstrap-ns', 'gateway-key', 'kind', 'extra', 'repo', 'policy', 'old-sha', 'sequence', 'bool-sequence', 'history', 'images', 'payload', 'old-repo', 'base-sha', 'expired', 'host'])
def test_an_invalid_rebase_is_refused_and_writes_nothing(keys, tmp_path, make, why):
    ledger, prod = applied_once(keys, tmp_path)
    before, history = ledger.read_text(), rg.history_path(ledger).read_text()
    refused(why, do_rebase, keys, ledger, prod, make(keys, ledger))
    assert ledger.read_text() == before and rg.history_path(ledger).read_text() == history
    assert not list(ledger.parent.glob("ledger.json.pre-rebase-*"))


@pytest.mark.parametrize("facts_over, why", [
    ({"base_on_branch": False}, "not on main"),
    ({"old_in_new": False}, "not in the new clone"),                     # the next diff could not start from it
    ({"old_payload_digest": "0" * 64}, "old clone's payload"),           # old clone drifted from what was recorded
    ({"old_payload_digest": None}, "old clone's payload"),
    ({"old_repository": "evil/os"}, "another old repository"),
])
def test_the_host_git_evidence_must_bind_the_running_release_and_the_new_chain(keys, tmp_path, facts_over, why):
    ledger, prod = applied_once(keys, tmp_path)
    refused(why, do_rebase, keys, ledger, prod, rebase_statement(keys, ledger), facts_over=facts_over)
    assert "chain_base" not in json.loads(ledger.read_text())


def test_a_running_release_recorded_under_the_previous_path_list_can_still_rebase(keys, tmp_path):
    """A release applied by tooling before desk/ and .dockerignore shipped has its payload recorded under the old
    list; once the new tooling is installed the host recomputes it under both lists and one must match exactly."""
    ledger, prod = applied_once(keys, tmp_path)
    state = do_rebase(keys, ledger, prod, rebase_statement(keys, ledger),
                      facts_over={"old_payload_digest": "1" * 64, "old_payload_digests": ["1" * 64, DIGEST]})
    assert state["chain_base"] == BASE and rg.read_history(ledger)[-1]["old_payload_digest"] == DIGEST


def test_neither_path_list_reproducing_the_recorded_payload_refuses_the_rebase(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    refused("old clone's payload", do_rebase, keys, ledger, prod, rebase_statement(keys, ledger),
            facts_over={"old_payload_digest": DIGEST, "old_payload_digests": ["1" * 64, "2" * 64]})
    assert "chain_base" not in json.loads(ledger.read_text())


def test_the_previous_path_list_is_the_one_releases_were_recorded_under():
    assert rg.PREVIOUS_DEPLOY_PATHS == ("app", "migrations", "scripts", "agents", "skills", "tests", "alembic.ini",
                                        "requirements.txt", "Dockerfile", "docker-compose.yml",
                                        "docs/PERMANENT_FACTS.md")


def test_a_rebase_needs_a_newer_policy_a_settled_ledger_and_matching_production(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    same = rebase_policy(keys, version=1)
    refused("older than the newest", do_rebase, keys, ledger, prod, rebase_statement(keys, ledger, policy=same),
            policy=same)                                                     # same policy version: no new authority
    refused("different policy", do_rebase, keys, ledger, prod, rebase_statement(keys, ledger),
            policy=rebase_policy(keys, version=3))                          # signed for v2, host holds v3
    drifted = Production(PARENT)
    drifted.running["api"]["image"] = image("api", OTHER)
    refused("does not match the rebase", do_rebase, keys, ledger, drifted, rebase_statement(keys, ledger))
    state = json.loads(ledger.read_text())
    ledger.write_text(json.dumps(state | {"pending": "ab" * 32}))
    refused("pending", do_rebase, keys, ledger, prod, rebase_statement(keys, ledger))


def test_a_rebase_needs_a_recorded_payload_for_the_running_release(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    do_bootstrap(keys, ledger, statement(keys))                              # a bootstrap records no payload digest
    st = rebase_statement(keys, ledger, old_last_sha=PARENT, old_last_sequence=0, images=images(PARENT))
    refused("payload the host recorded", do_rebase, keys, ledger, Production(PARENT), st)


def test_a_rebase_statement_is_single_use_and_a_rebase_back_needs_a_still_newer_policy(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    st = rebase_statement(keys, ledger)
    do_rebase(keys, ledger, prod, st)
    refused("older than the newest|replay|different release history", do_rebase, keys, ledger, prod, st)
    v3 = rebase_policy(keys, version=3, repository="seerxo/os")
    back = rebase_statement(keys, ledger, policy=v3, repository="seerxo/os", base_sha=SHA, nonce="ff" * 16,
                            old_repository=NEW_REPO)
    state = do_rebase(keys, ledger, prod, back, policy=v3, facts_over={"old_repository": NEW_REPO})
    assert state["chain_base"] == SHA and state["min_policy_version"] == 3
    assert [e["event"] for e in rg.read_history(ledger)][-2:] == ["rebase", "rebase"]
    assert len(list(ledger.parent.glob("ledger.json.pre-rebase-1-*"))) == 2              # one copy per rebase


def test_a_failed_first_release_after_a_rebase_keeps_the_new_chain(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    do_rebase(keys, ledger, prod, rebase_statement(keys, ledger))
    state = json.loads(ledger.read_text())
    ledger.write_text(json.dumps(state | {"pending": "ab" * 32, "pending_sha": OTHER, "pending_sequence": 2,
                                          "pending_policy_version": 2}))
    praw, psig = rebase_policy(keys)
    body = {"kind": "reconcile", "host_id": HOST, "repository": NEW_REPO, "branch": "main", "nonce": "dd" * 16,
            "pending_digest": "ab" * 32, "outcome": "failed", "release_sha": SHA, "images": images(PARENT),
            "configs": configs(), "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(body)
    new = rg.reconcile(ledger, raw, rg.sign(raw, keys["founder"][0], rg.NS_RECONCILE), founder_key=keys["founder"][1],
                       policy_bytes=praw, policy_sig=psig, host_id=HOST, observe=prod.observe, now=NOW)
    assert new["chain_base"] == BASE and new["last_sha"] == SHA and new["last_sequence"] == 2


def test_recovering_a_lost_ledger_right_after_a_rebase_keeps_the_new_chain(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    do_rebase(keys, ledger, prod, rebase_statement(keys, ledger))
    ledger.unlink()
    digest = __import__("hashlib").sha256(rg.history_path(ledger).read_bytes()).hexdigest()
    raw, sig = statement(keys, "recovery", history_sha256=digest, last_sha=SHA, last_sequence=1, images=images(PARENT),
                         repository=NEW_REPO)
    praw, psig = rebase_policy(keys)
    state = rg.recover(ledger, raw, sig, founder_key=keys["founder"][1], policy_bytes=praw, policy_sig=psig,
                       host_id=HOST, observe=prod.observe, now=NOW)
    assert state["chain_base"] == BASE and state["last_sha"] == SHA and state["min_policy_version"] == 2


def test_recovery_after_a_release_on_the_new_chain_has_no_chain_base(keys, tmp_path):
    ledger, m, prod = lose_ledger_after_one_release(keys, tmp_path)
    _, run = recovery(keys, ledger, prod)
    assert "chain_base" not in run()


def test_the_diff_scope_is_the_payload_only_across_histories():
    assert rg.diff_scope({"last_sha": SHA}) == ()
    assert rg.diff_scope({"last_sha": SHA, "chain_base": BASE}) == ("--", *rg.DEPLOY_PATHS)


def test_a_ledger_behind_its_own_history_cannot_be_rebased(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    state = json.loads(ledger.read_text())
    history = rg.history_path(ledger)
    events = rg.read_history(ledger)
    history.write_bytes(b"".join(rg.canonical(e | {"policy_version": 5}) + b"\n" for e in events))   # e.g. an old copy
    ledger.write_text(json.dumps(state))                                                            # restored over it
    refused("behind its own history", do_rebase, keys, ledger, prod, rebase_statement(keys, ledger))


def test_a_release_recorded_by_an_applied_reconcile_can_still_be_rebased(keys, tmp_path):
    """The deploy succeeded but the record failed: the founder reconciles it as applied. Its verified payload digest
    travels through `pending` into the reconcile event, so a later rebase can bind what runs."""
    ledger, prod = applied_once(keys, tmp_path)
    m = manifest(sequence=2, parent_sha=SHA, sha=OTHER, approver="founder")
    m["evidence"]["trusted_checks"]["sha"] = OTHER
    packet = rg.review_packet("seerxo/os", SHA, OTHER, DIFF, NONCE)
    att = rg.attestation("codex", packet, {"verdict": "APPROVE", "fingerprint": packet["fingerprint"],
                                           "findings": []}, NOW.isoformat())
    m["evidence"]["review"] = {"nonce": NONCE, "attestation": att,
                               "signature": rg.sign(rg.canonical(att), keys["reviewer"][0], rg.NS_REVIEW)}

    def record_fails(manifest):
        prod.deploy(manifest["sha"], manifest["images"])
        raise RuntimeError("the record failed after the switch")
    with pytest.raises(RuntimeError):
        transact(keys, ledger, m, "founder", prod=prod, apply=lambda x: record_fails(x),
                 host=facts(sha=OTHER))
    pending = json.loads(ledger.read_text())
    assert pending["pending_payload_digest"] == DIGEST
    praw, psig = signed_policy(keys)
    body = {"kind": "reconcile", "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "dd" * 16,
            "pending_digest": pending["pending"], "outcome": "applied", "release_sha": OTHER,
            "images": images(PARENT), "configs": configs(), "issued_at": NOW.isoformat(),
            "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(body)
    rg.reconcile(ledger, raw, rg.sign(raw, keys["founder"][0], rg.NS_RECONCILE), founder_key=keys["founder"][1],
                 policy_bytes=praw, policy_sig=psig, host_id=HOST, observe=prod.observe, now=NOW)
    assert rg.read_history(ledger)[-1]["payload_digest"] == DIGEST
    st = rebase_statement(keys, ledger, old_last_sha=OTHER, old_last_sequence=2, images=images(PARENT))
    assert do_rebase(keys, ledger, prod, st)["chain_base"] == BASE


@pytest.mark.parametrize("tamper, why", [
    (lambda events: events[:-1], "differs from its history"),                       # history restored one step back
    (lambda events: [], "history is missing"),                                      # history lost, ledger intact
])
def test_a_history_behind_its_ledger_blocks_every_release(keys, tmp_path, tamper, why):
    ledger, prod = applied_once(keys, tmp_path)
    events = rg.read_history(ledger)
    rg.history_path(ledger).write_bytes(b"".join(rg.canonical(e) + b"\n" for e in tamper(events)))
    refused(why, transact, keys, ledger, manifest(sequence=2, parent_sha=SHA, sha=OTHER), prod=prod,
            host=facts(sha=OTHER))
    refused(why, do_rebase, keys, ledger, prod, rebase_statement(keys, ledger))


def test_a_history_restored_to_before_a_same_floor_recovery_blocks_releases(keys, tmp_path):
    """A recovery keeps the sequence, policy floor and running SHA but appends its digest. Restoring the history to
    the copy from before it must be noticed (else a later recovery from that history could replay the statement)."""
    ledger, m, prod = lose_ledger_after_one_release(keys, tmp_path)
    before_recovery = rg.history_path(ledger).read_bytes()
    _, run = recovery(keys, ledger, prod)
    run()
    rg.history_path(ledger).write_bytes(before_recovery)
    refused("lost digests", transact, keys, ledger, manifest(sequence=2, parent_sha=SHA, sha=OTHER), prod=prod,
            host=facts(sha=OTHER))


def test_a_reconcile_statement_already_in_history_is_refused_even_if_the_ledger_write_was_lost(keys, tmp_path):
    ledger, prod = applied_once(keys, tmp_path)
    state = json.loads(ledger.read_text())
    pending = state | {"pending": "ab" * 32, "pending_sha": OTHER, "pending_sequence": 2, "pending_policy_version": 1}
    ledger.write_text(json.dumps(pending))
    praw, psig = signed_policy(keys)
    body = {"kind": "reconcile", "host_id": HOST, "repository": "seerxo/os", "branch": "main", "nonce": "dd" * 16,
            "pending_digest": "ab" * 32, "outcome": "failed", "release_sha": SHA, "images": images(PARENT),
            "configs": configs(), "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(hours=1)).isoformat()}
    raw = rg.canonical(body)
    sig = rg.sign(raw, keys["founder"][0], rg.NS_RECONCILE)
    args = dict(founder_key=keys["founder"][1], policy_bytes=praw, policy_sig=psig, host_id=HOST,
                observe=prod.observe, now=NOW)
    rg.reconcile(ledger, raw, sig, **args)
    ledger.write_text(json.dumps(pending))                                # the ledger write "was lost"
    refused("already in the release history", rg.reconcile, ledger, raw, sig, **args)


# --------------------------------------------------------------------------- dependency evidence (R-ev)

H = "--hash=sha256:" + "ab" * 32
LOCK = (f"# lock\na==1.0 \\\n    {H} \\\n    {H.replace('ab', 'cd')}\n"          # uv's hashed format
        f"b_x==2.0 ; sys_platform == 'win32' {H}\nc==3 ; python_version < '3.14' \\\n    {H}\n")
RUNNING_LOCK = "a==0.9\nb_x==2.0 ; sys_platform == 'win32'\nc==3 ; python_version < '3.14'\n"
GOOD = [["a", "1.0"], ["c", "3"], ["pip", "25.0.1"]]
PINS = rg.parse_pins(LOCK)
RECIPE = ["requirements.txt"]


def deps(**over):
    return {"sha": SHA, "inputs_digest": INPUTS,
            "install": {"status": "ready", "recipe": "founder", "attempt": 1, "built_at": NOW.isoformat(),
                        "built_from_sha": SHA},
            "installed": {"image": bound(PARENT)["api"], "packages": GOOD},
            "pins": PINS, "pins_changed": [["a", "0.9", "1.0"]],
            "osv": {"source": "api.osv.dev", "queried_at": NOW.isoformat(), "response_sha256": "ab" * 32,
                    "vulnerable": {"a==0.9": ["GHSA-x"]}},
            "provenance": {"source": "pypi.org", "queried_at": NOW.isoformat(), "response_sha256": "cd" * 32,
                           "pins": 3, "hashes": 4}} | over


def dep_release(keys, policy, d, *, reviewed="same", paths=RECIPE, record=None, **host):
    """A founder-signed release whose review saw `reviewed` (default: `d`) and whose manifest carries `d`."""
    seen = d if reviewed == "same" else reviewed
    m = manifest(changed_paths=paths, approver="founder")
    m["evidence"] |= {"review": signed_review(deps=seen), "dependencies": d}
    installed = (d or deps())["installed"]
    rec = {"inputs_digest": INPUTS, **deps()["install"],
           "installed": installed} if record is None else record
    lock = {"running": RUNNING_LOCK, "release": LOCK}
    return release(keys, policy, m, "founder",
                   host=facts(changed_paths=paths, build_record=rec, requirements=lock) | host)


def test_deps_pins():
    assert PINS[:2] == [["a", "1.0", ""], ["b-x", "2.0", "sys_platform == 'win32'"]]
    assert rg.pins_changed(PINS, rg.parse_pins("a==1.0\nc==3\n")) == [         # a marker-only edit is a change
        ["b-x", "2.0 ; sys_platform == 'win32'", None], ["c", "3 ; python_version < '3.14'", "3"]]
    for text in ("a>=1\n", "a==1\n-r x.txt\n", "-e .\n", "a[x]==1\n", "a==1\nA==2\n", "# c\n", "a==1 junk\n",
                 "a==1 \\\n"):
        refused("not an exact == pin|pins a name twice|ends inside", rg.parse_pins, text)


def test_parse_pins_reads_the_hashed_lock_and_nothing_else():
    """Option C: the lock is uv's hash-pinned format (continuation lines of --hash=sha256 options, markers). The
    gateway and host read it as the same [name, version, marker] rows; every other option, a malformed hash, a
    comment or blank line inside a continuation, or a dangling continuation is refused; a release lock must carry a
    hash on every pin (hashed=True)."""
    assert rg.parse_pins(LOCK, hashed=True) == PINS == rg.parse_pins(LOCK.replace(" \\\n    ", " "))
    assert PINS[0] == ["a", "1.0", ""] and PINS[2] == ["c", "3", "python_version < '3.14'"]
    assert [len(h) for _, h in rg.parse_lock(LOCK)] == [2, 1, 1]
    assert len(rg.parse_pins((ROOT / "requirements.txt").read_text())) == 51     # the running format still reads
    for text in (f"a==1 \\\n    --hash=md5:{'ab' * 16}\n", f"a==1 \\\n    --hash=sha256:{'ab' * 31}\n",
                 f"a==1 {H} --index-url https://x\n", f"a==1 ; python_version >= '3' --index-url x {H}\n",
                 f"a==1 \\\n    # c\n    {H}\n", f"a==1 \\\n\n    {H}\n", f"a==1 # c \\\n    {H}\n",
                 f"a==1 \\\n    {H} \\\n", f"{H}\n", f"a==1 {H}\nA==2 {H}\n",
                 f"a==1 {H}\nb==2 \\\n",                                           # a dangling last pin
                 f"a==1 \\\n    ; python_version >= '3' # c\n"):                      # a comment in a continuation
        refused("not an exact == pin|pins a name twice|continu", rg.parse_pins, text)
    refused("without --hash", rg.parse_pins, f"a==1 {H}\nb==2\n", hashed=True)
    assert rg.parse_pins(f"a==1 {H}\nb==2\n") == [["a", "1", ""], ["b", "2", ""]]     # the running lock may predate


def _wheel(directory, name, version, requires=()):
    """A minimal valid wheel built offline; returns its path and sha256."""
    import base64
    import hashlib
    import zipfile
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    meta += "".join(f"Requires-Dist: {r}\n" for r in requires)
    files = {f"{name}/__init__.py": b"", f"{name}-{version}.dist-info/METADATA": meta.encode(),
             f"{name}-{version}.dist-info/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
                                                    b"Tag: py3-none-any\n"}
    def digest(d):
        return base64.urlsafe_b64encode(hashlib.sha256(d).digest()).rstrip(b"=").decode()
    record = "".join(f"{n},sha256={digest(d)},{len(d)}\n" for n, d in files.items())
    record += f"{name}-{version}.dist-info/RECORD,,\n"
    path = directory / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
        z.writestr(f"{name}-{version}.dist-info/RECORD", record)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_pip_hash_checking_refuses_a_changed_artifact_and_an_unlocked_dependency(tmp_path):
    """Option C, what pip itself enforces with the install line's options (offline, local wheels): the locked
    artifact installs; one whose bytes differ from the locked hash is refused; a dependency the lock does not pin
    (with a hash) is refused instead of being resolved."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    _, good = _wheel(wheels, "alpha", "1.0")
    _, beta = _wheel(wheels, "beta", "1.0", requires=["gamma==1.0"])
    _wheel(wheels, "gamma", "1.0")

    def install(lock):
        (tmp_path / "req.txt").write_text(lock)
        return subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--find-links", str(wheels),
                               "--disable-pip-version-check", "--no-cache-dir", "--no-compile", "--require-hashes",
                               "--only-binary=:all:", "--target", str(tmp_path / f"t{len(lock)}"), "-r",
                               str(tmp_path / "req.txt")], capture_output=True, text=True, timeout=120)
    assert install(f"alpha==1.0 \\\n    --hash=sha256:{good}\n").returncode == 0
    bad = install(f"alpha==1.0 \\\n    --hash=sha256:{'0' * 64}\n")
    assert bad.returncode != 0 and "DO NOT MATCH THE HASHES" in bad.stderr.upper()
    unlocked = install(f"beta==1.0 \\\n    --hash=sha256:{beta}\n")
    assert unlocked.returncode != 0 and "gamma" in unlocked.stderr.lower()
    assert rg.parse_pins(f"alpha==1.0 --hash=sha256:{good}\n", hashed=True) == [["alpha", "1.0", ""]]


def test_deps_inventory():
    """Exactly the pins whose markers hold on the target plus the base image's own packages, nothing else."""
    for packages, ok in [(GOOD, True),
                         (GOOD + [["b-x", "2.0"]], False),                   # its marker is false: not installed
                         ([["a", "1.0"], ["pip", "25.0.1"]], False),          # its marker is true: must be there
                         (GOOD + [["evil", "1"]], False), ([["a", "1.1"], ["c", "3"], ["pip", "25.0.1"]], False),
                         ([["a", "1.0"], ["c", "3"]], False), ([["a", "1.0"], ["c", "3"], ["pip", "24.0"]], False)]:
        assert (rg.inventory_problem(packages, PINS) is None) is ok, packages
    for marker in ("python_version in '3.12'", "extra == 'x'", "platform_machine == 'x86_64'", "os_name == 'posix' and",
                   "(os_name == 'posix'", "sys_platform < 'linux'", "python_version < '3.x'", "'linux' == sys_platform"):
        refused("environment marker", rg.inventory_problem, GOOD, rg.parse_pins(f"a==1.0 ; {marker}\n"))
    assert rg.marker_holds("(python_full_version < '3.14' and platform_machine == 'AMD64') or (python_full_version "
                           "< '3.14' and platform_machine == 'x86_64') or (python_full_version < '3.14' and "
                           "platform_machine == 'aarch64')")
    assert not rg.marker_holds("platform_python_implementation != 'PyPy' and sys_platform == 'cygwin'")


def _big():
    return deps(osv=deps()["osv"] | {"vulnerable": {"x": ["y" * (rg.MAX_DEPENDENCIES + 1)]}})


def test_a_false_marker_never_drops_a_base_package():
    """rev11 finding 1: a lock pin of a base package (pip) with a marker false on the target used to remove the base's
    pip from the expected set, so an image without pip passed. The base packages are always expected."""
    pins = [["a", "1.0", ""], ["pip", "99", "sys_platform == 'win32'"]]
    assert rg.inventory_problem([["a", "1.0"]], pins) is not None                          # no pip: refused
    assert rg.inventory_problem([["a", "1.0"], ["pip", "99"]], pins) is not None           # the false pin: refused
    assert rg.inventory_problem([["a", "1.0"], ["pip", "25.0.1"]], pins) is None
    assert rg.inventory_problem([["a", "1.0"], ["pip", "26.0"]], [["a", "1.0", ""], ["pip", "26.0", ""]]) is not None


def test_an_applicable_pin_cannot_override_a_base_package():
    """47fcb6f REJECT (signer findings log): an applicable pip pin overrode BASE_PACKAGES, so an image with pip 26.0
    passed while the reviewer was told pip is 25.0.1. The base version is fixed for any applicable pin."""
    pins = [["a", "1.0", ""], ["pip", "26.0", ""]]
    assert "base package" in rg.inventory_problem([["a", "1.0"], ["pip", "26.0"]], pins)
    assert rg.inventory_problem([["a", "1.0"], ["pip", "25.0.1"]], [["a", "1.0", ""], ["pip", "25.0.1", ""]]) is None


def test_pathological_lock_line():
    """r112fix4 rehearsal: a malformed line with a long whitespace run made the hash-splitting regex backtrack
    quadratically while the gateway holds its tick lock. Lines are capped (MAX_LOCK_LINE) and split by a linear token
    scan: a 60 KiB whitespace line is refused in milliseconds, a longer one before any parsing."""
    import time
    started = time.monotonic()
    for line in ("a==1" + " " * 60_000 + "x", "a==1 ;" + " " * 60_000 + "x --y",
                 " " * 60_000 + "--hash=sha256:" + "ab" * 32, "a==1" + " \t" * 30_000 + "--hash=sha256:zz"):
        with pytest.raises(rg.Refused):
            rg.parse_pins(line + "\n")
    assert time.monotonic() - started < 0.5
    refused("longer than", rg.parse_pins, "a==1" + " " * (rg.MAX_LOCK_LINE + 1) + "\n")


def test_lock_larger_cap_read():
    """Sibling sweep: requirements.txt is read whole from git; one larger than MAX_LOCK_BYTES is refused."""
    refused("larger than", rg.parse_pins, "a==1\n" + "#" * rg.MAX_LOCK_BYTES)


def test_marker_nested_too_deep():
    """r112fix rehearsal: a deeply nested marker raised RecursionError out of dependency_facts (no decision, no
    attempt recorded). It is refused like any marker the parser does not support."""
    refused("unsupported environment marker", rg.marker_holds, "(" * 5000 + "os_name == 'posix'" + ")" * 5000)


def test_deps_packet():
    for d in [deps(sha=OTHER), deps() | {"extra": 1}, {k: v for k, v in deps().items() if k != "osv"},
              deps(pins="a==1"), deps(pins=[]), deps(pins_changed=[["a", 1, "2"]]),
              deps(install=deps()["install"] | {"command": "RUN pip install -r requirements.txt"}),   # unknown field
              deps(install=deps()["install"] | {"status": "building"}),
              deps(installed={"image": "latest", "packages": []}), deps(inputs_digest="x"),
              deps(osv=deps()["osv"] | {"source": "elsewhere"}), deps(osv={}), _big(),
              deps(osv=deps()["osv"] | {"fixed": {"GHSA-x": {"a": ["1.0"]}}}),             # advisory-detail hints are gone
              deps(provenance={}), deps(provenance=deps()["provenance"] | {"source": "elsewhere"}),
              deps(provenance=deps()["provenance"] | {"hashes": 0}),
              deps(provenance=deps()["provenance"] | {"pins": True}),
              {k: v for k, v in deps().items() if k != "provenance"}]:
        assert not rg.valid_packet(rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE, d)), d
    assert rg.valid_packet(rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE, deps()))
    old = rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE)
    # Evidence-free: the running (pre-dependency) shape stays valid; an explicit null is neither format.
    assert rg.valid_packet(old) and set(old) == rg.PACKET_FIELDS_V1 and not rg.valid_packet(old | {"dependencies": None})


def test_deps_signer_takes_the_running_gateways_request(keys, tmp_path):
    """Transition: the NEW signer answers the RUNNING gateway's old-format request with the running instructions, so
    its attestation carries the running prompt digest an old host verifier expects (cutover note)."""
    from app import review_signer
    key = tmp_path / "key"
    key.write_bytes(keys["reviewer"][0].read_bytes())
    key.chmod(0o600)
    asked = []

    def ask(body):
        asked.append(body)
        return {"provider": review_signer.REVIEW_PROVIDER, "health": "AVAILABLE", "output": {
            "verdict": "APPROVE", "fingerprint": old["fingerprint"], "findings": []}}
    signer = review_signer.Signer(str(key), keys["gateway"][1], ask=ask, clock=lambda: NOW)
    old = rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE)
    sig = rg.sign(rg.review_request(old, NOW.isoformat()), keys["gateway"][0], rg.NS_REVIEW_REQUEST)
    status, answer = signer.handle({"packet": old, "issued_at": NOW.isoformat(), "request_signature": sig})
    assert status == 200 and asked[0]["prompt"] == rg.review_model_prompt(old)
    assert asked[0]["prompt"].startswith(rg.RELEASE_REVIEW_PROMPT_V1 + '{"kind"')
    assert answer["attestation"]["prompt_sha256"] == PROD_PROMPT_SHA256


def test_deps_host_ok(keys, policy):
    assert dep_release(keys, policy, deps())["sha"] == SHA


def test_deps_host_refusals(keys, policy):
    for kw, why in [
        ({"d": None}, "no dependency evidence"),
        ({"d": deps(), "paths": HIGH}, "does not change the image recipe"),
        ({"d": deps(sha=OTHER)}, "malformed or about another commit"),
        ({"d": deps(inputs_digest="ee" * 32), "record": {"inputs_digest": "ee" * 32, "installed": deps()["installed"]}},
         "other image inputs"),
        ({"d": deps(), "record": {"inputs_digest": INPUTS, "installed": None}}, "build record inventory"),
        ({"d": deps(), "build_record": None}, "build record inventory"),
        # prepare's own record for exactly this commit and inputs, ready and measured, or nothing proceeds
        *[({"d": deps(), "record": {"inputs_digest": INPUTS, "status": "ready", "installed": deps()["installed"]}
            | over}, "build record inventory") for over in ({}, {"built_from_sha": OTHER},
                                                              {"built_from_sha": SHA, "status": "failed"},
                                                              {"built_from_sha": SHA, "status": "building"},
                                                              {"built_from_sha": SHA, "installed": None})],
        ({"d": deps(installed={"image": bound(SHA)["api"], "packages": GOOD})},
         "another api image"),
        ({"d": deps(installed=deps()["installed"] | {"packages": GOOD + [["evil", "1"]]})}, "not exactly the lock"),
        ({"d": deps(), "requirements": {"running": RUNNING_LOCK, "release": f"a==1.1 {H}\n"}}, "host's own clone"),
        ({"d": deps(), "requirements": {"running": "a==0.8\n", "release": LOCK}}, "host's own clone"),
        ({"d": deps(), "requirements": None}, "cannot read the lock"),
        ({"d": deps(provenance=deps()["provenance"] | {"hashes": 3})}, "provenance check counted other"),
        ({"d": deps(provenance=deps()["provenance"] | {"pins": 2})}, "provenance check counted other"),
        ({"d": deps(), "requirements": {"running": RUNNING_LOCK, "release": RUNNING_LOCK.replace("0.9", "1.0")}},
         "without --hash"),                                                       # option C: release lock unhashed
        ({"d": deps(pins_changed=[]), "reviewed": deps()}, "another diff, commit or nonce"),   # changed after review
        ({"d": None, "reviewed": deps()}, "another diff, commit or nonce"),                    # stripped after review
    ]:
        refused(why, dep_release, keys, policy, **kw)


PROD_PROMPT_SHA256 = "ce99da189a9dcf20331a3d1fb068e65366441cf22a8d9881fd9aad8d4732598d"   # running signer/verifier


def _signed(packet, prompt_sha256, keys, reviewer="codex"):
    """An APPROVE attestation as a signer built it, with the given prompt digest (old signer: PROD_PROMPT_SHA256) and
    identity: the new signer signs `codex`; the pre-change signer in main (6f6bd9a) signed `claude-reviewer`."""
    att = {"version": 1, "reviewer": reviewer, "packet_sha256": __import__("hashlib").sha256(
        rg.canonical(packet)).hexdigest(), "prompt_sha256": prompt_sha256, "verdict": "APPROVE",
        "fingerprint": packet["fingerprint"], "issued_at": NOW.isoformat()}
    return {"nonce": packet["nonce"], "attestation": att,
            "signature": rg.sign(rg.canonical(att), keys["reviewer"][0], rg.NS_REVIEW)}


def test_deps_cutover_old_to_new_transition(keys, policy):
    """r-ev finding: the packet/prompt switch must not deadlock. An evidence-free packet keeps the running format
    byte for byte (old fields, old instructions ce99da18…), so (1) this transition release, reviewed by the running
    gateway and signer, passes the NEW verifier, and (2) the NEW signer's attestation is exactly what the OLD
    verifier recomputes (old-shape packet hash, old prompt digest)."""
    assert __import__("hashlib").sha256(rg.RELEASE_REVIEW_PROMPT_V1.encode()).hexdigest() == PROD_PROMPT_SHA256
    old_packet = {"kind": "release", "repository": "seerxo/os", "base": PARENT, "sha": SHA, "nonce": NONCE,
                  "fingerprint": __import__("hashlib").sha256(DIFF.encode()).hexdigest(), "diff": DIFF}
    assert rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE) == old_packet and rg.valid_packet(old_packet)
    m = manifest()
    old_policy = rg.load_policy(*signed_policy(keys, reviewer_keys={"claude-reviewer": keys["reviewer"][1]}),
                                keys["founder"][1])                              # a policy enrolling the old identity
    m["evidence"]["review"] = _signed(old_packet, PROD_PROMPT_SHA256, keys, "claude-reviewer")   # old gateway + signer
    release(keys, old_policy, m)                                                   # new host verifier: accepted
    refused("enrolled", release, keys, policy, m)                                  # ... but not under a codex-only one
    att = rg.attestation("codex", old_packet, {"verdict": "APPROVE", "fingerprint": old_packet["fingerprint"]},
                         NOW.isoformat())                                          # new signer, old-format request
    assert att == _signed(old_packet, PROD_PROMPT_SHA256, keys)["attestation"]     # what an old verifier expects
    assert att == {**_signed(old_packet, PROD_PROMPT_SHA256, keys, "claude-reviewer")["attestation"],
                   "reviewer": "codex"}                                            # the identity is the only difference


def test_signer_identity(keys):
    """r112p7 finding: the identity switch claude-reviewer -> codex was only documented. Same key, two identities:
    a policy enrolling only `codex` accepts the new signer's attestation and refuses `claude-reviewer`; a policy
    enrolling only `claude-reviewer` refuses the new signer's. A host must be re-signed to the new identity first."""
    from app import review_signer
    packet = rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE)
    codex_only = rg.load_policy(*signed_policy(keys), keys["founder"][1])
    claude_only = rg.load_policy(*signed_policy(keys, reviewer_keys={"claude-reviewer": keys["reviewer"][1]}),
                                 keys["founder"][1])
    assert review_signer.REVIEWER_ID == "codex" and list(codex_only["reviewer_keys"]) == ["codex"]
    new_signer, old_signer = (_signed(packet, PROD_PROMPT_SHA256, keys, who) for who in ("codex", "claude-reviewer"))
    assert rg.verify_review(new_signer, packet, codex_only, NOW)["reviewer"] == "codex"
    refused("enrolled", rg.verify_review, old_signer, packet, codex_only, NOW)
    assert rg.verify_review(old_signer, packet, claude_only, NOW)["reviewer"] == "claude-reviewer"
    refused("enrolled", rg.verify_review, new_signer, packet, claude_only, NOW)


def test_deps_cutover_partial_switch_fails_closed_and_recovers(keys, policy):
    """A packet WITH dependency evidence is the new format: an old signer refuses it (its field set), a forged
    downgrade to the old instructions is refused by the verifier, and once the signer is new the same packet is
    reviewed with the full prompt and verifies. Nothing passes silently; switching the lagging part recovers."""
    new_packet = rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE, deps())
    assert rg.valid_packet(new_packet) and set(new_packet) != rg.PACKET_FIELDS_V1   # old signer: HTTP 400, retried
    downgraded = {"nonce": NONCE, **{k: v for k, v in _signed(new_packet, PROD_PROMPT_SHA256, keys).items()
                                      if k != "nonce"}}
    refused("review used other instructions", rg.verify_review, downgraded, new_packet, policy, NOW)
    assert rg.review_prompt(new_packet) == rg.RELEASE_REVIEW_PROMPT                 # new signer: full prompt
    rg.verify_review(_signed(new_packet, rg.REVIEW_PROMPT_SHA256, keys), new_packet, policy, NOW)
    stripped = dict(new_packet, dependencies=None)                                   # null is not the old shape
    assert not rg.valid_packet(stripped)


def test_python_version_markers_normalize_trailing_zeros():
    """r-ev finding: '3.12' and '3.12.0' are the same version (PEP 440 zero padding)."""
    env = rg.MARKER_TARGETS[0]
    assert rg._marker("python_version == '3.12.0'", env) and rg._marker("python_version == '3.12'", env)
    assert not rg._marker("python_version != '3.12.0'", env)
    assert rg._marker("python_full_version == '3.12.15.0'", env) and rg._marker("python_version < '3.12.1'", env)
    assert rg._marker("python_version >= '3.12.0'", env) and not rg._marker("python_version > '3.12.0'", env)


# The verifier production runs (6f6bd9a:app/release_gateway.py), vendored byte for byte so the cutover tests run
# wherever the tree does: CI (shallow clone) and the gateway's checks container (git archive, no .git). It lives
# outside DEPLOY_PATHS (never shipped, never imported by the runtime) and is pinned to its git blob id, computed
# here without git: a changed byte fails these tests, it never skips them.
RUNNING_VERIFIER = ROOT / "testdata" / "running_release_gateway_6f6bd9a.py.txt"
RUNNING_VERIFIER_BLOB = "07ce7995ac670fe295573f6dc6cd02155873c368"
# 6f6bd9a's recipe files (git blob ids): whether the release under review changes one decides which verifier rule
# test_the_evidence_release_passes_the_new_verifier_too checks.
RUNNING_RECIPE_BLOBS = {".dockerignore": "a342206af37d2866a7b2bb6b98a537e856bcae8a",
                        "Dockerfile": "d660413166dd5bd7b43570b359971dbbfacc1dd1",
                        "requirements.in": "be3f91c1ddf056e2947089ccacdbd73ef00bee53",
                        "requirements.txt": "df4768e8a1d66cf659ba8d468684f1819925684b"}


def _git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _load_running_verifier(path=RUNNING_VERIFIER, blob=RUNNING_VERIFIER_BLOB):
    import types
    data = path.read_bytes()                     # absent: FileNotFoundError, a failure, never a skip
    if _git_blob_id(data) != blob:
        raise AssertionError(f"{path.name} is not 6f6bd9a:app/release_gateway.py (blob {blob})")
    mod = types.ModuleType("running_release_gateway")
    exec(compile(data, "running_release_gateway.py", "exec"), mod.__dict__)
    return mod


def _running_verifier():
    return _load_running_verifier()


def test_running_verifier_fixture_integrity_fails_closed(tmp_path):
    """The pin is checked: one changed byte, or a missing file, fails the cutover tests instead of skipping them."""
    assert _git_blob_id(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"      # git's empty blob
    assert RUNNING_VERIFIER.resolve().parent.name == "testdata"
    assert not set(RUNNING_VERIFIER.relative_to(ROOT).parts[:1]) & set(rg.DEPLOY_PATHS)   # never shipped
    tampered = tmp_path / "v.py.txt"
    tampered.write_bytes(RUNNING_VERIFIER.read_bytes().replace(b"Refused", b"Refusex", 1))
    with pytest.raises(AssertionError, match="is not 6f6bd9a"):
        _load_running_verifier(tampered)
    with pytest.raises(FileNotFoundError):
        _load_running_verifier(tmp_path / "absent")
    assert _running_verifier().verify_release


def test_transition_recipe_release_reviewed_by_the_running_gateway(keys, policy):
    """r-ev finding: the release that introduces dependency evidence is reviewed by the RUNNING gateway, so its
    review has none. It changes no recipe file (test_the_evidence_release_passes_the_new_verifier_too); this test
    covers the fail-closed case of an evidence-free release that does change one. Install order (existing installers
    only):
      1. the running host verifier applies it: it checks the old-format review and has no dependency check;
      2. scripts/install-release-bundle.py then installs the new host and gateway bundles, and it refuses any SHA
         that is not already applied (tests/test_install_release_bundle.py::test_pending_or_wrong_sha...), so the
         new verifier can never be in place before this release is applied;
      3. the signer is rebuilt by the founder at any time: it accepts both formats (test_deps_signer_takes_...).
    The NEW verifier never accepts a recipe change without evidence, including this manifest."""
    old_review = signed_review(diff=DIFF)                      # evidence-free: the running gateway's packet
    assert old_review["attestation"]["prompt_sha256"] == PROD_PROMPT_SHA256
    m = manifest(changed_paths=["Dockerfile"], approver="founder")
    m["evidence"]["review"] = old_review
    host = facts(changed_paths=["Dockerfile"])
    refused("no dependency evidence", release, keys, policy, m, "founder", host=host)   # new verifier: never
    old = _running_verifier()
    raw = old.canonical(m)
    out = old.verify_release(raw, old.sign(raw, keys["founder"][0], old.NS_RELEASE), policy=policy,
                             founder_key=keys["founder"][1], host_facts=host, state=STATE, now=NOW)
    assert out["sha"] == SHA                                   # step 1: the running verifier applies it


def test_the_evidence_release_passes_the_new_verifier_too(keys, policy):
    """rev17/rev18 and r112fix2 findings: the release that introduces dependency evidence must be applied by the
    running verifier AND pass the new one on re-verification. Whether this tree changes a recipe file is read from
    the files themselves against 6f6bd9a's pinned blob ids (no git history needed). Unchanged: its evidence-free,
    running-format review passes the old and the new verifier. Changed: the new verifier refuses it (no evidence).
    Either way a manifest that names a recipe path without evidence is refused by the new verifier."""
    changed = {path for path, blob in RUNNING_RECIPE_BLOBS.items()
               if not (ROOT / path).is_file() or _git_blob_id((ROOT / path).read_bytes()) != blob}
    assert set(RUNNING_RECIPE_BLOBS) == {*rg.RECIPE_PATHS}
    if changed:                                          # a recipe change: never without dependency evidence
        m = manifest(changed_paths=sorted(changed), approver="founder")
        m["evidence"]["review"] = signed_review(diff=DIFF)
        refused("no dependency evidence", release, keys, policy, m, "founder", host=facts(changed_paths=sorted(changed)))
        return
    paths = ["app/release_gateway.py", "app/release_host.py", "tests/test_release_gateway.py"]
    old_review = signed_review(diff=DIFF)
    m = manifest(changed_paths=paths, approver="founder")
    m["evidence"]["review"] = old_review
    host = facts(changed_paths=paths)
    assert release(keys, policy, m, "founder", host=host)["sha"] == SHA                         # new verifier
    old = _running_verifier()
    raw = old.canonical(m)
    assert old.verify_release(raw, old.sign(raw, keys["founder"][0], old.NS_RELEASE), policy=policy,
                              founder_key=keys["founder"][1], host_facts=host, state=STATE, now=NOW)["sha"] == SHA
    for recipe in rg.RECIPE_PATHS:                       # had it changed a recipe file, the new verifier would refuse
        m2 = manifest(changed_paths=paths + [recipe], approver="founder")
        m2["evidence"]["review"] = old_review
        refused("no dependency evidence", release, keys, policy, m2, "founder",
                host=facts(changed_paths=paths + [recipe]))


def test_the_dependency_facts_are_the_pinned_targets():
    """The installed set is judged for CPython 3.12.15 Linux plus the base image's pip 25.0.1 (the interpreter itself
    is not measured; the prompt says so)."""
    assert rg.MARKER_TARGETS[0]["python_full_version"] == "3.12.15" and rg.BASE_PACKAGES == {"pip": "25.0.1"}


def _old_verifier():
    """The verifier running on the host today (6f6bd9a's release_gateway), from the pinned fixture."""
    return _load_running_verifier()


@pytest.mark.parametrize("shape", ["key_null", "key_absent"])
def test_evidence_free_manifest(keys, policy, shape):
    """Mixed versions: the new gateway writes `dependencies: null` for a release without recipe change, a running
    gateway writes no such key. Both shapes, signed as is, are accepted by the new verifier and by 6f6bd9a's, and the
    packet the review was bound to is byte-identical (no dependency evidence: the pre-dependency packet)."""
    old = _old_verifier()
    claude_policy = rg.load_policy(*signed_policy(keys, reviewer_keys={"claude-reviewer": keys["reviewer"][1]}),
                                   keys["founder"][1])
    m = manifest()
    m["evidence"]["review"] = _signed(rg.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE), PROD_PROMPT_SHA256,
                                      keys, "claude-reviewer")
    if shape == "key_null":
        m["evidence"]["dependencies"] = None
    raw = rg.canonical(m)
    sig = rg.sign(raw, keys["gateway"][0], rg.NS_RELEASE)
    for module, pol in ((rg, claude_policy), (old, old.load_policy(*signed_policy(
            keys, reviewer_keys={"claude-reviewer": keys["reviewer"][1]}), keys["founder"][1]))):
        m_ = module.verify_release(raw, sig, policy=pol, founder_key=keys["founder"][1],
                                   host_facts=facts() | {"changed_paths": LOW}, state=STATE, now=NOW)
        assert m_["sha"] == SHA
    assert old.review_packet("seerxo/os", PARENT, SHA, DIFF, NONCE) == rg.review_packet(
        "seerxo/os", PARENT, SHA, DIFF, NONCE, m["evidence"].get("dependencies"))


def test_manifest_dependency(keys, policy):
    """The other direction stays closed: evidence changes the packet, so the running verifier cannot be fooled into
    accepting a recipe-changing release (it recomputes the old packet and the attestation no longer matches)."""
    old = _old_verifier()
    d = deps()
    m = manifest(changed_paths=RECIPE, approver="founder")
    m["evidence"] |= {"review": signed_review(deps=d), "dependencies": d}
    raw = rg.canonical(m)
    sig = rg.sign(raw, keys["founder"][0], rg.NS_RELEASE)
    old_policy = old.load_policy(*signed_policy(keys), keys["founder"][1])
    with pytest.raises(old.Refused):
        old.verify_release(raw, sig, policy=old_policy, founder_key=keys["founder"][1],
                           host_facts=facts(changed_paths=RECIPE), state=STATE, now=NOW)


def test_applied_dependency_archive(keys, policy):
    import hashlib
    m = dep_release(keys, policy, deps())
    raw = rg.canonical(m)
    event = {
        "event": "applied",
        "digest": hashlib.sha256(raw).hexdigest(),
        "sha": m["sha"],
        "policy_version": m["policy_version"],
        "sequence": m["sequence"],
        "payload_digest": m["payload_digest"],
        "bound_images": m["images"],
        "inputs_digest": deps()["inputs_digest"],
    }

    signature = rg.sign(raw, keys["founder"][0], rg.NS_RELEASE)

    def read(data, record, sig=signature, pol=policy):
        return rg.applied_dependency_evidence(
            data, record, signature=sig,
            policy=pol, founder_key=keys["founder"][1],
        )

    assert read(raw, event) == deps()

    for key in ("gateway", "agent"):
        wrong = rg.sign(raw, keys[key][0], rg.NS_RELEASE)
        with pytest.raises(rg.Refused, match="signature mismatch"):
            read(raw, event, sig=wrong)

    with pytest.raises(rg.Refused, match="signature mismatch"):
        read(raw, event, sig="invalid")

    with pytest.raises(rg.Refused, match="policy mismatch"):
        read(raw, event, pol=policy | {"repository": "other/repo"})


    for changed in (
        {"event": "failed"},
        {"digest": "0" * 64},
        {"sha": OTHER},
        {"sequence": -1},
        {"inputs_digest": "0" * 64},
        {"bound_images": {}},
    ):
        with pytest.raises(rg.Refused):
            read(raw, event | changed)

    with pytest.raises(rg.Refused):
        read(raw + b" ", event)

    # Legacy releases without dependency evidence remain refused.
    m["evidence"].pop("dependencies")
    legacy = rg.canonical(m)
    with pytest.raises(rg.Refused):
        read(
            legacy,
            event | {"digest": hashlib.sha256(legacy).hexdigest()},
            sig=rg.sign(legacy, keys["founder"][0], rg.NS_RELEASE),
        )


def test_dependency_archive_written_after_apply(keys, policy, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)

    d = deps()
    m = dep_release(keys, policy, d)

    host = facts(
        changed_paths=RECIPE,
        build_record={
            "inputs_digest": INPUTS,
            **d["install"],
            "installed": d["installed"],
        },
        requirements={"running": RUNNING_LOCK, "release": LOCK},
    )

    transact(keys, ledger, m, "founder", host=host)
    event = rg.read_history(ledger)[-1]

    def read():
        return rg.read_applied_dependency_evidence(
            ledger, event,
            policy=policy, founder_key=keys["founder"][1],
        )

    assert read() == d
    assert event["dependency_archive_authority"] == (
        rg.dependency_archive_authority(policy, keys["founder"][1])
    )

    # A governance transition must preserve historical verification.
    rotated = policy | {
        "version": policy["version"] + 1,
        "repository": "other/repo",
        "branch": "other-branch",
        "gateway_key": keys["reviewer"][1],
    }

    assert rg.read_applied_dependency_evidence(
        ledger, event, policy=rotated,
        founder_key=keys["agent"][1],
    ) == d

    state = rg.read_ledger(ledger)

    rg.check_archived_vulnerabilities(
        ledger, state, None, d,
        policy=rotated, founder_key=keys["agent"][1],
    )

    vulnerable = d | {"pins": [["a", "0.9", ""]]}

    with pytest.raises(rg.Refused, match="known vulnerable"):
        rg.check_archived_vulnerabilities(
            ledger, state, None, vulnerable,
            policy=rotated, founder_key=keys["agent"][1],
        )

    # Historical verification is not authorization to reuse a build
    # under a different repository, policy or signing authority.
    assert rg.find_applied_dependency_evidence(
        ledger, state,
        inputs=INPUTS, images=m["images"],
        policy=rotated, founder_key=keys["agent"][1],
    ) is None

    path = rg.dependency_archive_path(ledger, event["digest"])
    assert path.is_file()
    assert not path.stat().st_mode & 0o022

    original = path.read_bytes()

    # A signature by the new founder cannot replace the historical one.
    changed = json.loads(original)
    changed["signature"] = rg.sign(
        rg.canonical(changed["manifest"]),
        keys["agent"][0], rg.NS_RELEASE,
    )
    path.write_bytes(rg.canonical(changed))

    with pytest.raises(rg.Refused, match="signature mismatch"):
        rg.read_applied_dependency_evidence(
            ledger, event, policy=rotated,
            founder_key=keys["agent"][1],
        )

    path.write_bytes(b"{}")

    with pytest.raises(rg.Refused):
        read()

    path.write_bytes(original)
    path.chmod(0o666)

    with pytest.raises(rg.Refused, match="untrusted"):
        read()

    path.chmod(0o640)
    assert read() == d

    path.unlink()
    with pytest.raises(rg.Refused):
        read()


def test_rollback_archive_selection(keys, policy, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    d = deps()
    m = dep_release(keys, policy, d)

    host = facts(
        changed_paths=RECIPE,
        build_record={
            "inputs_digest": INPUTS,
            **d["install"],
            "installed": d["installed"],
        },
        requirements={"running": RUNNING_LOCK, "release": LOCK},
    )

    transact(keys, ledger, m, "founder", host=host)

    state = rg.read_ledger(ledger)
    event = rg.read_history(ledger)[-1]

    def select(**over):
        args = {
            "inputs": INPUTS,
            "images": m["images"],
            "policy": policy,
            "founder_key": keys["founder"][1],
        }
        return rg.find_applied_dependency_evidence(
            ledger, state, **(args | over)
        )

    assert select() == (event, d)

    # A different image or different build inputs cannot reuse evidence.
    assert select(inputs="ab" * 32) is None
    assert select(images=bound(OTHER)) is None

    # A policy change requires new evidence.
    assert select(policy=policy | {"version": 2}) is None

    # Corrupted archives must never be treated as valid evidence.
    path = rg.dependency_archive_path(ledger, event["digest"])
    original = path.read_bytes()
    path.write_bytes(b"{}")

    with pytest.raises(rg.Refused):
        select()

    path.write_bytes(original)
    assert select() == (event, d)

    # An inconsistent ledger must fail closed.
    state["last_sequence"] += 1
    with pytest.raises(rg.Refused, match="BLOCKED"):
        select()

    state["last_sequence"] -= 1
    path.unlink()

    # Missing expected evidence blocks rollback.
    assert event["dependency_archive_expected"] is True
    with pytest.raises(rg.Refused, match="BLOCKED: dependency archive unavailable"):
        select()


def test_rebind_historical_dependency_evidence():
    source = deps()
    event = {"sha": SHA, "digest": "ab" * 32}

    args = {
        "sha": OTHER,
        "lock_text": LOCK,
        "running_lock": RUNNING_LOCK,
    }

    with pytest.raises(rg.Refused, match="fresh OSV"):
        rg.rebind_applied_dependencies(event, source, **args)

    live = source["osv"] | {
        "queried_at": (NOW + timedelta(hours=1)).isoformat(),
        "response_sha256": "ef" * 32,
    }

    with pytest.raises(rg.Refused, match="fresh PyPI"):
        rg.rebind_applied_dependencies(
            event, source, **args, osv=live
        )

    fresh_provenance = source["provenance"] | {
        "queried_at": live["queried_at"],
        "response_sha256": "12" * 32,
    }

    d = rg.rebind_applied_dependencies(
        event, source, **args,
        osv=live, provenance=fresh_provenance,
    )

    assert rg.valid_dependencies(d, OTHER)
    assert d["sha"] == OTHER
    assert d["osv"] == live
    assert d["provenance"] == fresh_provenance
    assert d["provenance"] != source["provenance"]
    assert d["historical_source"] == {
        "sha": SHA,
        "digest": event["digest"],
        "osv_reused": False,
    }

    packet = rg.review_packet(
        "seerxo/os", PARENT, OTHER, DIFF, NONCE, d
    )

    assert rg.valid_packet(packet)
    assert "fresh OSV query is mandatory" in rg.review_prompt(packet)

    with pytest.raises(rg.Refused):
        rg.rebind_applied_dependencies(
            event, source, osv=live, provenance=fresh_provenance,
            **(args | {
                "lock_text": LOCK.replace("a==1.0", "a==9.0")
            }),
        )



def test_host_independently_checks_historical_evidence():
    source = deps()
    m = manifest(sha=OTHER, approver="founder")

    event = {
        "sha": SHA,
        "digest": "ab" * 32,
        "bound_images": m["images"],
        "inputs_digest": INPUTS,
    }

    d = rg.rebind_applied_dependencies(
        event,
        source,
        sha=OTHER,
        lock_text=LOCK,
        running_lock=RUNNING_LOCK,
        osv=source["osv"],
        provenance=source["provenance"],
    )

    m["evidence"]["dependencies"] = d

    host = facts(
        sha=OTHER,
        changed_paths=RECIPE,
        historical_dependency_evidence=(event, source),
        requirements={
            "running": RUNNING_LOCK,
            "release": LOCK,
        },
        build_record={
            "inputs_digest": INPUTS,
            **source["install"],
            "installed": source["installed"],
        },
    )

    rg._check_dependencies(m, host)

    # The host must obtain evidence independently.
    with pytest.raises(rg.Refused, match="no verified historical"):
        rg._check_dependencies(
            m, host | {"historical_dependency_evidence": None}
        )

    # A different archive cannot authorize this candidate.
    with pytest.raises(rg.Refused, match="source mismatch"):
        rg._check_dependencies(
            m,
            host | {
                "historical_dependency_evidence": (
                    event | {"digest": "ff" * 32}, source
                )
            },
        )

    # Historical evidence cannot enable gateway-only release.
    with pytest.raises(rg.Refused, match="founder approval"):
        rg._check_dependencies(
            m | {"approver": "gateway"}, host
        )

    original = d["osv"]

    d["osv"] = original | {
        "queried_at": (NOW - timedelta(hours=3)).isoformat()
    }

    with pytest.raises(rg.Refused, match="recent OSV"):
        rg._check_dependencies(m, host, now=NOW)

    d["osv"] = original

    with pytest.raises(rg.Refused, match="recent OSV"):
        rg._check_dependencies(
            m, host, now=NOW + timedelta(hours=3)
        )

    original_provenance = d["provenance"]

    d["provenance"] = original_provenance | {
        "queried_at": (NOW - timedelta(hours=3)).isoformat()
    }

    with pytest.raises(rg.Refused, match="recent PyPI"):
        rg._check_dependencies(m, host, now=NOW)

    d["provenance"] = original_provenance

    d["historical_source"]["osv_reused"] = True

    with pytest.raises(rg.Refused, match="malformed"):
        rg._check_dependencies(m, host, now=NOW)

    d["historical_source"]["osv_reused"] = False
    rg._check_dependencies(m, host, now=NOW)


@pytest.mark.parametrize("outcome", ["applied", "failed"])
def test_dependency_archive_survives_interrupted_apply(
    keys, policy, tmp_path, outcome
):
    import hashlib

    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)

    d = deps()
    m = dep_release(keys, policy, d)
    prod = Production.from_state(STATE)

    host = facts(
        changed_paths=RECIPE,
        build_record={
            "inputs_digest": INPUTS,
            **d["install"],
            "installed": d["installed"],
        },
        requirements={
            "running": RUNNING_LOCK,
            "release": LOCK,
        },
    )

    def interrupt(manifest):
        if outcome == "applied":
            prod.deploy(manifest["sha"], manifest["images"])
        raise RuntimeError("interrupted deployment")

    with pytest.raises(RuntimeError, match="interrupted"):
        transact(
            keys, ledger, m, "founder",
            host=host, prod=prod, apply=interrupt,
        )

    digest = hashlib.sha256(rg.canonical(m)).hexdigest()
    path = rg.dependency_archive_path(ledger, digest)

    assert path.is_file()
    assert rg.read_ledger(ledger)["pending"] == digest
    assert rg.read_ledger(ledger)["pending_dependency_archive_expected"] is True
    assert rg.read_ledger(ledger)["pending_dependency_archive_authority"] == (
        rg.dependency_archive_authority(policy, keys["founder"][1])
    )

    def select():
        return rg.find_applied_dependency_evidence(
            ledger, rg.read_ledger(ledger),
            inputs=INPUTS, images=m["images"],
            policy=policy, founder_key=keys["founder"][1],
        )

    with pytest.raises(rg.Refused, match="pending"):
        select()

    release_sha = SHA if outcome == "applied" else PARENT

    statement = reconcile_statement(
        keys, digest,
        outcome=outcome,
        release_sha=release_sha,
        images={
            c: prod.observe()[c]["image"]
            for c in rg.COMPONENTS
        },
    )

    state = do_reconcile(keys, ledger, statement, prod)

    assert not state.get("pending")
    assert path.is_file()
    assert state["last_sha"] == release_sha

    if outcome == "applied":
        event = rg.read_history(ledger)[-1]
        assert event["dependency_archive_authority"] == (
            rg.dependency_archive_authority(policy, keys["founder"][1])
        )
        rg.check_archived_vulnerabilities(
            ledger, state, None, d,
            policy=policy | {
                "version": policy["version"] + 1,
                "repository": "other/repo",
            },
            founder_key=keys["agent"][1],
        )

    # Reconciliation does not promote an archive into
    # an independently applied rollback authorization.
    assert select() is None

    path.unlink()
    if outcome == "applied":
        event = rg.read_history(ledger)[-1]
        assert event["dependency_archive_expected"] is True
        with pytest.raises(rg.Refused, match="BLOCKED: dependency archive unavailable"):
            rg.check_archived_vulnerabilities(
                ledger, state, None, d,
                policy=policy, founder_key=keys["founder"][1],
            )
    else:
        rg.check_archived_vulnerabilities(
            ledger, state, None, d,
            policy=policy, founder_key=keys["founder"][1],
        )


@pytest.mark.parametrize("field,reason", [
    ("osv", "recent OSV"),
    ("provenance", "recent PyPI"),
])
@pytest.mark.parametrize("offset", [-10800, 3600])
def test_normal_release_refuses_invalid_query_age(
    keys, policy, field, reason, offset
):
    d = deps()
    d[field] = d[field] | {
        "queried_at": (
            NOW + timedelta(seconds=offset)
        ).isoformat()
    }

    with pytest.raises(rg.Refused, match=reason):
        dep_release(keys, policy, d)


@pytest.mark.parametrize("field,value", [
    ("attempt", 999),
    ("recipe", "auto"),
    ("built_at", "2020-01-01T00:00:00+00:00"),
])
def test_host_refuses_changed_install_claim(
    keys, policy, field, value
):
    d = deps()
    d["install"] = d["install"] | {field: value}

    with pytest.raises(
        rg.Refused, match="build record inventory"
    ):
        dep_release(keys, policy, d)



def test_explicit_pip_security_upgrade():
    old = [["pip", "25.0.1"]]
    new = [["pip", "26.3"]]
    pins = [["pip", "26.3", ""]]

    assert rg.inventory_problem(old, []) is None
    assert rg.inventory_problem(new, pins) is None
    assert rg.inventory_problem(new, []) is not None
    assert rg.inventory_problem(old, pins) is not None
    assert rg.inventory_problem(
        new, [["pip", "26.3", "sys_platform == 'linux'"]]
    ) is not None
    assert rg.inventory_problem(
        [["pip", "99"]], [["pip", "99", ""]]
    ) is not None


def test_pip_upgrade_review_prompt_preserves_legacy():
    old = {"dependencies": {"pins": []}}
    new = {"dependencies": {"pins": [["pip", "26.3", ""]]}}

    assert rg.review_prompt({}) == rg.RELEASE_REVIEW_PROMPT_V1
    assert rg.review_prompt(old) == rg.RELEASE_REVIEW_PROMPT
    assert "hash-locked pip 26.3" in rg.review_prompt(new)
    assert rg.review_prompt_sha256(old) == rg.REVIEW_PROMPT_SHA256
    assert rg.review_prompt_sha256(old) != rg.review_prompt_sha256(new)


def test_legacy_archive_compatibility(keys, policy, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)

    m = manifest()
    transact(keys, ledger, m)

    state = rg.read_ledger(ledger)
    history = rg.read_history(ledger)
    event = history[-1]

    assert event["dependency_archive_expected"] is False
    assert not rg.dependency_archive_path(
        ledger, event["digest"]
    ).exists()

    def check():
        rg.check_archived_vulnerabilities(
            ledger, state, None, deps(),
            policy=policy, founder_key=keys["founder"][1],
        )

        assert rg.find_applied_dependency_evidence(
            ledger, state,
            inputs=INPUTS, images=m["images"],
            policy=policy, founder_key=keys["founder"][1],
        ) is None

    check()

    # A genuinely legacy history record.
    event.pop("dependency_archive_expected")
    rg.history_path(ledger).write_bytes(
        b"".join(rg.canonical(e) + b"\n" for e in history)
    )
    check()

    # A malformed explicit expectation must not mean legacy.
    event["dependency_archive_expected"] = None
    rg.history_path(ledger).write_bytes(
        b"".join(rg.canonical(e) + b"\n" for e in history)
    )

    with pytest.raises(rg.Refused, match="BLOCKED:"):
        check()
