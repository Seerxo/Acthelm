"""Regressions for the consolidated release preflight (findings C1-C9, production REJECT H21 and its relatives).

Failure classes the release controls keep apart, and what each test pins:
- a permanent security refusal stays final (known vulnerable rollback target, a bad manifest signature);
- a transient outage waits, bounded and escalated, and is never used as evidence;
- invalid untrusted input (a gateway-writable observation envelope) is not accepted and blocks nothing else;
- trusted host state that cannot be read, trusted or written fails closed and keeps the manifest;
- a preparation mismatch asks the founder, uncounted, without deciding the commit.
"""
import json
import os
from datetime import timedelta

import pytest

from app import release_gateway as rg, release_gateway_service as svc, release_host as host
from tests.test_release_gateway import deps as valid_deps
from tests.test_release_gateway_service import (HASH, NOW, World, bump, running_lock, sh, tick_at)
from tests.test_release_host import hw, signed_docs_release, step, tmp_path  # noqa: F401  (hw is a fixture)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


# --------------------------------------------------------------------------- C1: host import of observations

def _envelope(hw):
    return hw.cfg.outbox / rg.dependency_observation_inbox(hw.keys["gateway"][1])


def _founder_release(hw):
    """An unrelated founder-signed release waiting in the founder inbox (no dependency evidence)."""
    sha, name = signed_docs_release(hw)
    gw = hw.cfg.outbox / f"{name}.json"
    draft = json.loads(gw.read_bytes()) | {"approver": "founder"}
    gw.unlink()
    (hw.cfg.outbox / f"{name}.sig").unlink()
    raw = rg.canonical(draft)
    inbox = hw.tmp / "founder-inbox"
    inbox.mkdir(exist_ok=True)
    (inbox / "000007.json").write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_RELEASE))
    return sha, inbox


def _seed_record(hw):
    svc.publish_dependency_observations(hw.cfg, {"a==1.0": ["GHSA-kept"]})
    assert step(hw)["outcome"] == "IDLE"
    return rg.read_dependency_observations(hw.cfg.ledger)


def _plant(hw, kind):
    env = _envelope(hw)
    env.unlink(missing_ok=True)
    if kind == "symlink":
        env.symlink_to("/etc/hosts")
    elif kind == "directory":
        env.mkdir()
    elif kind == "fifo":
        os.mkfifo(env)
    elif kind == "hardlink":
        (hw.cfg.outbox / "other").write_text("{}")
        os.link(hw.cfg.outbox / "other", env)
    elif kind == "oversized":
        env.write_bytes(b" " * (4 * rg.MAX_OBSERVATION_BYTES + 1))
    elif kind == "garbage":
        env.write_text("not json")
    elif kind == "deep_json":
        env.write_text("[" * 200_000 + "]" * 200_000)
    elif kind == "shape":
        env.write_text(json.dumps({"observations": {}, "signature": "x", "extra": 1}))
    elif kind == "tampered":
        svc.publish_dependency_observations(hw.cfg, {"b==2.0": ["GHSA-new"]})
        doc = json.loads(env.read_text())
        doc["observations"] = {"b==2.0": ["GHSA-other"]}
        env.write_text(json.dumps(doc))
    elif kind == "foreign_key":                    # an envelope for this key's path, signed by another key
        payload = {"b==2.0": ["GHSA-new"]}
        env.write_text(json.dumps({"observations": payload, "signature": rg.sign(
            rg.canonical(payload), hw.keys["founder"][0], rg.NS_DEPENDENCY_OBSERVATIONS)}))
    else:
        raise AssertionError(kind)


KINDS = ["symlink", "directory", "fifo", "hardlink", "oversized", "garbage", "deep_json", "shape", "tampered",
         "foreign_key"]


@pytest.mark.parametrize("kind", KINDS)
def test_c1_invalid_envelope_is_not_imported_and_blocks_no_release(hw, kind, capsys):
    """H21: an invalid envelope in the gateway-writable inbox is not imported, is reported, and an unrelated
    founder-signed release still applies. The root record keeps exactly what it held."""
    before = _seed_record(hw)
    sha, inbox = _founder_release(hw)
    _plant(hw, kind)
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["sha"] == sha, out
    assert rg.read_dependency_observations(hw.cfg.ledger) == before
    assert "not imported" in capsys.readouterr().err
    assert not (hw.hcfg.rejected / "000007.json").exists()


@pytest.mark.parametrize("kind", ["symlink", "garbage", "tampered", "foreign_key"])
def test_c1_a_later_valid_envelope_is_imported(hw, kind):
    _seed_record(hw)
    _plant(hw, kind)
    assert step(hw)["outcome"] == "IDLE"
    if _envelope(hw).is_dir():
        _envelope(hw).rmdir()
    _envelope(hw).unlink(missing_ok=True)
    svc.publish_dependency_observations(hw.cfg, {"b==2.0": ["GHSA-new"]})
    assert step(hw)["outcome"] == "IDLE"
    assert rg.read_dependency_observations(hw.cfg.ledger) == {"a==1.0": ["GHSA-kept"], "b==2.0": ["GHSA-new"]}


def test_c1_one_bad_inbox_does_not_stop_a_valid_envelope_in_another(hw):
    _seed_record(hw)
    svc.publish_dependency_observations(hw.cfg, {"b==2.0": ["GHSA-new"]})
    founder_inbox = hw.tmp / "founder-inbox"
    founder_inbox.mkdir(exist_ok=True)
    (founder_inbox / _envelope(hw).name).write_bytes(_envelope(hw).read_bytes())
    _plant(hw, "garbage")
    assert step(hw)["outcome"] == "IDLE"
    assert rg.read_dependency_observations(hw.cfg.ledger) == {"a==1.0": ["GHSA-kept"], "b==2.0": ["GHSA-new"]}


def test_c1_corrupt_trusted_record_still_blocks_everything(hw):
    """Trusted state: a record root cannot trust is never repaired or bypassed; nothing applies, nothing moves."""
    _seed_record(hw)
    sha, inbox = _founder_release(hw)
    rg.dependency_observation_path(hw.cfg.ledger).write_text("not json")
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "dependency observations" in out["reason"], out
    assert not hw.runs and (inbox / "000007.json").exists()


def test_c1_record_write_failure_fails_closed_and_acknowledges_nothing(hw, monkeypatch):
    before = _seed_record(hw)
    sha, inbox = _founder_release(hw)
    svc.publish_dependency_observations(hw.cfg, {"b==2.0": ["GHSA-new"]})

    def fail(ledger, merged):
        raise OSError("disk full")
    monkeypatch.setattr(rg, "write_dependency_observations", fail)
    with pytest.raises(OSError):
        step(hw)
    assert rg.read_dependency_observations(hw.cfg.ledger) == before      # the gateway sees no acknowledgement
    assert not hw.runs and (inbox / "000007.json").exists()


def test_c1_authentic_envelope_beyond_capacity_is_reported_never_acknowledged(hw, monkeypatch, capsys):
    """A validly signed envelope the record cannot hold is not imported (not silently: reported), so the record does
    not equal the gateway's observations and no rollback can proceed on it; unrelated releases still apply."""
    svc.publish_dependency_observations(hw.cfg, {f"p{i}==1.0": ["GHSA-kept"] for i in range(60)})
    assert step(hw)["outcome"] == "IDLE"
    before = rg.read_dependency_observations(hw.cfg.ledger)
    extra = {"b==2.0": ["GHSA-" + "x" * 40]}
    svc.publish_dependency_observations(hw.cfg, extra)
    merged = rg.merge_vulnerability_observations(before, extra)
    monkeypatch.setattr(rg, "MAX_OBSERVATION_BYTES", len(rg.canonical(merged)) - 1)
    assert len(rg.canonical(extra)) < rg.MAX_OBSERVATION_BYTES      # authentic and valid on its own
    sha, inbox = _founder_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    assert rg.read_dependency_observations(hw.cfg.ledger) == before
    assert "exceed safe limit" in capsys.readouterr().err


# --------------------------------------------------------------------------- C2/C3: acknowledgement lifecycle

def test_c2_recipe_changes_require_observation_acknowledgement(w):
    svc._write_json(w.cfg.state, {
        "known_vulnerable": {"x==1.0": ["GHSA-1"]}
    })
    assert w.tick(auto_ack=False)["outcome"] == "IDLE"

    running_lock(w)
    sha = bump(w)
    out = w.tick(auto_ack=False)

    assert out["outcome"] == "WAITING_FOR_OBSERVATIONS", out
    assert not w.review_calls
    assert not w.check_calls
    assert sha not in svc._read_state(w.cfg.state).get("done", {})

    w.sync_observations()
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"


def test_c2_crash_between_local_persistence_and_publication_is_republished(w, monkeypatch):
    """The OSV answer is durable in the gateway's state before the envelope is written: a crash in between loses
    nothing, and the next tick (any commit) republishes it for the host."""
    running_lock(w)
    bump(w)

    svc.publish_dependency_observations(w.cfg, {})
    w.sync_observations()
    assert rg.read_dependency_observations(w.cfg.ledger) == {}

    def crash(cfg, known):
        raise KeyboardInterrupt("killed after the state write")
    monkeypatch.setattr(svc, "publish_dependency_observations", crash)
    with pytest.raises(KeyboardInterrupt):
        w.tick(auto_ack=False)
    monkeypatch.undo()
    assert svc._read_state(w.cfg.state)["known_vulnerable"] == {"a==0.9": ["GHSA-x"]}
    env = w.cfg.outbox / rg.dependency_observation_inbox(w.keys["gateway"][1])
    assert env.exists()
    assert json.loads(env.read_text())["observations"] == {}
    assert rg.read_dependency_observations(w.cfg.ledger) == {}

    w.tick(auto_ack=False)                                        # restart: any tick republishes
    assert json.loads(env.read_text())["observations"] == {"a==0.9": ["GHSA-x"]}
    w.sync_observations()                                         # the host imports it
    assert rg.read_dependency_observations(w.cfg.ledger) == {"a==0.9": ["GHSA-x"]}


def _apply_founder_draft(w, sha, observed, config_id):
    m = json.loads(next(w.cfg.founder_queue.glob(f"*-{sha}.json")).read_text())
    state = rg.read_ledger(w.cfg.ledger)
    inputs = w.inputs_of(sha)
    build, _ = svc.read_build_record(w.builds, inputs)
    from tests.test_release_gateway_service import DRIVER
    facts = {"repository": w.cfg.repository, "branch": w.cfg.branch, "sha": sha,
             "payload_digest": rg.payload_digest(rg.payload_listing(w.work, sha)),
             "changed_paths": rg.git_changed_paths(w.work, state["last_sha"], sha), "ancestor_of_parent": True,
             "diff": rg.git_release_diff(w.work, state["last_sha"], sha), "inputs_digest": inputs,
             "build_record": build, "driver_bound": True, "driver_sha256": DRIVER, "images_present": True,
             "anchored_images": True,
             "requirements": {k: sh(w.work, "git", "show", f"{c}:requirements.txt") + "\n"
                              for k, c in (("running", state["last_sha"]), ("release", sha))}}

    def apply(manifest):
        for c in rg.BOUND:
            observed[c] = {"image": manifest["images"][c], "config": config_id, "git_sha": manifest["sha"]}
    raw = rg.canonical(m)
    rg.release_transaction(w.cfg.ledger, raw, rg.sign(raw, w.keys["founder"][0], rg.NS_RELEASE),
                           policy_bytes=w.cfg.policy.read_bytes(), policy_sig=w.cfg.policy_sig.read_text(),
                           founder_key=w.keys["founder"][1], host_facts=facts, now=rg._ts(m["issued_at"]),
                           apply=apply, observe=lambda: observed)
    w.report(sha)


def _two_applied(w):
    """Two applied hash-pinned recipe releases; returns (first, second) with first's archive on the host."""
    running = running_lock(w)
    ledger = rg.read_ledger(w.cfg.ledger)
    cid = "ef" * 32
    ledger["images"] = {c: ledger["bound_images"][c] for c in rg.COMPONENTS}
    ledger["configs"] = {c: cid for c in rg.COMPONENTS}
    w.cfg.ledger.write_bytes(rg.canonical(ledger))
    rg.history_path(w.cfg.ledger).write_bytes(rg.canonical({"event": "bootstrap", "sha": running,
                                                            "sequence": ledger["last_sequence"],
                                                            "policy_version": 1}) + b"\n")
    observed = {c: {"image": ledger["bound_images"][c], "config": cid, "git_sha": running} for c in rg.BOUND}
    first = bump(w)
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"
    _apply_founder_draft(w, first, observed, cid)
    second = bump(w, lock=f"a==2.0{HASH}\n", packages=(("a", "2.0"), ("pip", "25.0.1")))
    assert w.tick()["outcome"] == "FOUNDER_REQUIRED"
    _apply_founder_draft(w, second, observed, cid)
    return first, second


def _revert(w, first):
    sh(w.work, "git", "restore", "--source", first, "--staged", "--worktree", ".")
    sh(w.work, "git", "commit", "-qm", "forward revert")
    revert = sh(w.work, "git", "rev-parse", "HEAD")
    w.push()
    return revert


def _counting_osv(w, vulnerable=None):
    def osv(facts, now):
        w.osv_calls.append(facts["sha"])
        return {"source": "api.osv.dev", "queried_at": now.isoformat(), "response_sha256": "ab" * 32,
                "vulnerable": dict(vulnerable or {})}
    w.osv = osv


def test_c3_rollback_waits_for_pending_acknowledgement_before_any_expensive_work(w):
    """Previously pending observations: a rollback waits before checks, OSV and PyPI run, uncounted, every tick
    re-checked cheaply, escalated after EVIDENCE_ESCALATE_AFTER."""
    first, second = _two_applied(w)
    rg.dependency_observation_path(w.cfg.ledger).unlink()
    svc._write_json(w.cfg.state, svc._read_state(w.cfg.state) | {"known_vulnerable": {"z==9.9": ["GHSA-z"]}})
    _counting_osv(w)
    revert = _revert(w, first)
    c0, o0, p0 = len(w.check_calls), len(w.osv_calls), len(w.provenance_calls)
    outs = []
    for minutes in (0, 5, 10):
        when = NOW + timedelta(minutes=minutes)
        w.report(second, at=when)
        outs.append(w.tick(now=when, auto_ack=False))
    assert [o["outcome"] for o in outs] == ["WAITING_FOR_OBSERVATIONS"] * 3, outs
    assert (len(w.check_calls) - c0, len(w.osv_calls) - o0, len(w.provenance_calls) - p0) == (0, 0, 0)
    assert svc._read_state(w.cfg.state)["attempts"].get(revert, 0) == 0
    w.sync_observations()                                        # the host acknowledges
    when = NOW + timedelta(minutes=15)
    w.report(second, at=when)
    out = w.tick(now=when, auto_ack=False)
    assert out["outcome"] == "FOUNDER_REQUIRED", out
    assert len(w.check_calls) - c0 == 1 and len(w.osv_calls) - o0 == 1


def test_c3_pending_acknowledgement_wait_escalates_to_the_founder(w):
    first, second = _two_applied(w)
    rg.dependency_observation_path(w.cfg.ledger).unlink()
    svc._write_json(w.cfg.state, svc._read_state(w.cfg.state) | {"known_vulnerable": {"z==9.9": ["GHSA-z"]}})
    _revert(w, first)
    w.report(second)
    first_wait = w.tick(auto_ack=False)
    assert first_wait["outcome"] == "WAITING_FOR_OBSERVATIONS" and first_wait["founder_attention"] is False
    late = NOW + svc.EVIDENCE_ESCALATE_AFTER + timedelta(minutes=5)
    w.report(second, at=late)
    out = w.tick(now=late, auto_ack=False)
    assert out["outcome"] == "WAITING_FOR_OBSERVATIONS" and out["founder_attention"] is True
    assert out["since"] == first_wait["since"]


def test_c3_fresh_observation_waits_with_spacing_not_every_tick(w):
    """Newly generated observations (this attempt's OSV answer): acknowledged before review, and the wait that
    follows re-runs the expensive phase at most every EVIDENCE_RETRY_INTERVAL, never every tick."""
    first, second = _two_applied(w)
    _counting_osv(w, {"other==1.0": ["GHSA-fresh"]})      # not a target of the rollback
    revert = _revert(w, first)
    w.report(second)
    out = w.tick(auto_ack=False)
    assert out["outcome"] == "WAITING_FOR_EVIDENCE" and "observations" in out["reason"], out
    calls = (len(w.check_calls), len(w.osv_calls))
    for minutes in (5, 10, 30):
        when = NOW + timedelta(minutes=minutes)
        w.report(second, at=when)
        assert w.tick(now=when, auto_ack=False)["outcome"] == "WAITING_FOR_EVIDENCE"
    assert (len(w.check_calls), len(w.osv_calls)) == calls
    w.sync_observations()
    assert "other==1.0" in rg.read_dependency_observations(w.cfg.ledger)
    out = tick_at(w, NOW + svc.EVIDENCE_RETRY_INTERVAL)
    assert out["outcome"] == "FOUNDER_REQUIRED", out
    assert svc._read_state(w.cfg.state)["attempts"][revert] == 1


# --------------------------------------------------------------------------- C4-C6: rollback and host state

def test_c4c6_fresh_preparation_does_not_bypass_rollback_safeguards(w):
    """A rollback the founder re-prepared (build record built from this commit: the fresh evidence path) gets the
    same safeguards as one with archived evidence: a known vulnerable target is refused (final) without review."""
    first, second = _two_applied(w)
    svc._write_json(w.cfg.state, svc._read_state(w.cfg.state) | {"known_vulnerable": {"a==1.0": ["GHSA-old"]}})
    svc.publish_dependency_observations(w.cfg, {"a==1.0": ["GHSA-old"]})
    w.sync_observations()
    revert = _revert(w, first)
    path = w.builds / f"{w.inputs_of(revert)}.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"built_from_sha": revert}))   # prepare --retry
    out = w.tick(auto_ack=False)
    assert out["outcome"] == "REFUSED" and "known vulnerable" in out["detail"], out
    assert w.check_calls.count(revert) == 0 and w.review_calls.count(revert) == 0


def test_c4c6_fresh_osv_vulnerability_refuses_a_rollback_on_either_path(w):
    first, second = _two_applied(w)
    _counting_osv(w, {"a==1.0": ["GHSA-new"]})
    revert = _revert(w, first)
    out = w.tick()                                              # auto_ack: the host imports at once
    assert out["outcome"] == "REFUSED" and "a==1.0" in out["detail"], out
    assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json"))


def test_c5_build_record_from_another_commit_asks_the_founder_and_decides_nothing(w):
    first, second = _two_applied(w)
    inputs = w.inputs_of(first)
    path = w.builds / f"{inputs}.json"
    record = json.loads(path.read_text())
    path.write_text(json.dumps(record | {"built_from_sha": "1" * 40}))
    revert = _revert(w, first)
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and "prepare --founder" in out["reason"], out
    assert revert not in svc._read_state(w.cfg.state).get("done", {})
    assert w.check_calls.count(revert) == 0
    path.write_text(json.dumps(record | {"built_from_sha": revert}))        # the founder prepares this commit
    assert tick_at(w, NOW + timedelta(hours=2))["outcome"] == "FOUNDER_REQUIRED"


def test_c4c6_unreadable_archive_waits_for_the_founder_and_recovers(w):
    first, second = _two_applied(w)
    archives = list(w.cfg.ledger.parent.glob("dependency-evidence-*.json"))
    assert archives
    for a in archives:
        os.chmod(a, 0)
    revert = _revert(w, first)
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and "unavailable" in out["reason"], out
    assert revert not in svc._read_state(w.cfg.state).get("done", {})
    for a in archives:
        os.chmod(a, 0o640)
    assert tick_at(w, NOW + timedelta(hours=2))["outcome"] == "FOUNDER_REQUIRED"


def test_c4c6_archive_that_does_not_verify_is_never_used_or_skipped(w):
    """Never accepted, never skipped: a tampered archive stops every rollback (founder action), nothing decided."""
    first, second = _two_applied(w)
    archive = sorted(w.cfg.ledger.parent.glob("dependency-evidence-*.json"))[0]
    doc = json.loads(archive.read_text())
    doc["signature"] = doc["signature"].replace("A", "B", 1) if "A" in doc["signature"] else doc["signature"] + "x"
    archive.write_text(json.dumps(doc))
    revert = _revert(w, first)
    out = w.tick()
    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED" and "does not verify" in out["reason"], out
    assert not list(w.cfg.founder_queue.glob(f"*-{revert}.json")) and w.review_calls.count(revert) == 0


def test_c4_rg_classification_of_rollback_failures(tmp_path):
    """P stays final (no BLOCKED prefix); S is BLOCKED (host state, never a verdict on the release)."""
    ledger = tmp_path / "ledger.json"
    ledger.write_text("{}")
    d = valid_deps()
    with pytest.raises(rg.Refused, match=r"^BLOCKED: host dependency observation record is missing"):
        rg.check_known_dependency_vulnerabilities(ledger, d)
    rg.dependency_observation_path(ledger).write_text("not json")
    with pytest.raises(rg.Refused, match=r"^BLOCKED: "):
        rg.check_known_dependency_vulnerabilities(ledger, d)
    target = f"{d['pins'][0][0]}=={d['pins'][0][1]}"
    rg._write_atomic(rg.dependency_observation_path(ledger), {target: ["GHSA-x"]})
    with pytest.raises(rg.Refused) as refused:
        rg.check_known_dependency_vulnerabilities(ledger, d)
    assert str(refused.value).startswith("rollback target has known vulnerable dependencies")


@pytest.mark.parametrize("error, outcome", [
    (rg.Refused("BLOCKED: host dependency observation record is missing"), "BLOCKED"),
    (rg.Refused("BLOCKED: dependency archive unavailable (PermissionError)"), "BLOCKED"),
    (rg.Refused("BLOCKED: dependency archive does not verify: dependency archive signature mismatch"), "BLOCKED"),
    (rg.Refused("rollback target has known vulnerable dependencies: a==1.0"), "REJECTED"),
])
def test_c4_host_keeps_a_founder_manifest_on_host_state_failures(hw, monkeypatch, error, outcome):
    """Through the real step: host state failures keep the founder-signed manifest queued (BLOCKED); a known
    vulnerable target still rejects it, as before."""
    sha, inbox = _founder_release(hw)

    def facts(*args, **kwargs):
        raise error
    monkeypatch.setattr(host, "host_facts", facts)
    out = step(hw)
    assert out["outcome"] == outcome, out
    assert (inbox / "000007.json").exists() == (outcome == "BLOCKED")
    assert not hw.runs


def _historical_claim(hw, key):
    """A founder-approved manifest claiming a historical rollback, signed with `key` (the wrong one = forged)."""
    sha, inbox = _founder_release(hw)
    path = inbox / "000007.json"
    draft = json.loads(path.read_bytes())
    draft["evidence"]["dependencies"] = {"historical_source": {"sha": "1" * 40}}
    raw = rg.canonical(draft)
    path.write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, key, rg.NS_RELEASE))
    return inbox


def _degraded_archive(monkeypatch):
    """Trusted host state that cannot be used: every rollback lookup is BLOCKED (class S). Counts the lookups."""
    calls = []

    def blocked(*a, **k):
        calls.append(1)
        raise rg.Refused("BLOCKED: dependency archive unavailable (PermissionError)")
    monkeypatch.setattr(rg, "find_applied_dependency_evidence", blocked)
    return calls


def test_c4_unsigned_manifest_never_reaches_host_state_or_blocks_the_queue(hw, monkeypatch):
    """Review B (765380fc): host_facts acted on an unverified manifest's claims, so a forged manifest met degraded
    host state, was kept as BLOCKED and stalled the queue. Authentication now comes first: it is rejected as unsigned
    and host state is never consulted for it."""
    calls = _degraded_archive(monkeypatch)
    facts = []
    real = host.host_facts
    monkeypatch.setattr(host, "host_facts", lambda *a, **k: facts.append(1) or real(*a, **k))
    inbox = _historical_claim(hw, hw.keys["gateway"][0])       # founder approver, gateway signature: forged
    out = step(hw)
    assert out["outcome"] == "REJECTED", out
    assert "not signed by the founder key" in json.dumps(out), out
    assert not (inbox / "000007.json").exists()                # moved to rejected/, the queue moves on
    assert facts == [] and calls == []                          # no host_facts, no archive lookup
    assert not hw.runs


@pytest.mark.parametrize("approver", [None, "", "root", "Founder", ["founder"]])
def test_c4_missing_or_invalid_approver_never_reaches_host_facts(hw, monkeypatch, approver):
    """An approver outside {gateway, founder}, even on a manifest the gateway key signed, is rejected before
    host_facts runs: it never selects a key by fallback and never touches host state."""
    calls = _degraded_archive(monkeypatch)
    facts = []
    real = host.host_facts
    monkeypatch.setattr(host, "host_facts", lambda *a, **k: facts.append(1) or real(*a, **k))
    inbox = _historical_claim(hw, hw.keys["gateway"][0])
    path = inbox / "000007.json"
    draft = json.loads(path.read_bytes())
    if approver is None:
        del draft["approver"]
    else:
        draft["approver"] = approver
    raw = rg.canonical(draft)
    path.write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["gateway"][0], rg.NS_RELEASE))
    out = step(hw)
    reason = "manifest has missing or unknown fields" if approver is None else "approver must be gateway or founder"
    assert out["outcome"] == "REJECTED" and reason in json.dumps(out), out
    assert not path.exists() and facts == [] and calls == []
    assert not hw.runs


def _count_host_facts(monkeypatch):
    facts = []
    real = host.host_facts
    monkeypatch.setattr(host, "host_facts", lambda *a, **k: facts.append(1) or real(*a, **k))
    return facts


def test_c4_replayed_applied_manifest_is_rejected_before_host_facts(hw, monkeypatch):
    """Frozen review of 1269b02, finding 1: a validly signed manifest that was already applied, renamed back from
    .applied in the gateway-writable inbox, reached host_facts' rollback lookups before the replay check and, on
    degraded host state, stayed BLOCKED at the head of the queue. Admission now rejects it first."""
    sha, inbox = _founder_release(hw)
    assert step(hw)["outcome"] == "APPLIED"
    hw.report(sha)
    os.replace(inbox / "000007.applied", inbox / "000007.json")
    calls, facts = _degraded_archive(monkeypatch), _count_host_facts(monkeypatch)
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "replay: this exact manifest was already applied" in out["reason"], out
    assert facts == [] and calls == [] and not (inbox / "000007.json").exists()
    assert step(hw)["outcome"] == "IDLE"                         # the queue is free again


@pytest.mark.parametrize("change, reason", [
    ({"sequence": 6}, "replay or reorder: sequence is not above the last applied release"),
    ({"parent_sha": "1" * 40}, "manifest does not continue from the release currently applied"),
])
def test_c4_stale_or_unchained_signed_manifest_is_rejected_before_host_facts(hw, monkeypatch, change, reason):
    """A correctly founder-signed rollback claim with a stale sequence or the wrong parent never reaches host
    state: rejected (final for that file), not kept as BLOCKED, even on degraded host state."""
    inbox = _historical_claim(hw, hw.keys["founder"][0])
    path = inbox / "000007.json"
    raw = rg.canonical(json.loads(path.read_bytes()) | change)
    path.write_bytes(raw)
    (inbox / "000007.sig").write_text(rg.sign(raw, hw.keys["founder"][0], rg.NS_RELEASE))
    calls, facts = _degraded_archive(monkeypatch), _count_host_facts(monkeypatch)
    out = step(hw)
    assert out["outcome"] == "REJECTED" and reason in out["reason"], out
    assert facts == [] and calls == [] and not path.exists() and not hw.runs


def test_c4_admission_keeps_a_current_signed_manifest_for_host_state(hw, monkeypatch):
    """Positive counterpart: a current, correctly chained, founder-signed claim passes admission and reaches
    host_facts, where degraded host state still fails closed (BLOCKED, kept)."""
    inbox = _historical_claim(hw, hw.keys["founder"][0])
    calls, facts = _degraded_archive(monkeypatch), _count_host_facts(monkeypatch)
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and facts == [1] and calls == [1], out
    assert (inbox / "000007.json").exists()


@pytest.mark.parametrize("payload", [b"[" * 200_000, b'{"a":' * 100_000 + b"1" + b"}" * 100_000],
                         ids=["list", "object"])
def test_deeply_nested_unsigned_inbox_file_never_stops_valid_releases(hw, payload):
    """Frozen review of 1269b02, finding 2 (present since 6f6bd9a): deeply nested JSON in a gateway-writable inbox
    raised RecursionError out of every step. It now sorts last, a valid release still applies, and the file is
    rejected when its turn comes."""
    sha, inbox = _founder_release(hw)
    junk = hw.cfg.outbox / "000001-deep.json"                   # a lower name and sequence hint than the release
    junk.write_bytes(payload)
    (hw.cfg.outbox / "000001-deep.sig").write_text("x")
    out = step(hw)
    assert out["outcome"] == "APPLIED" and out["sha"] == sha, out
    out = step(hw)
    assert out["outcome"] == "REJECTED" and "not valid JSON" in out["reason"] and not junk.exists(), out
    assert step(hw)["outcome"] == "IDLE"


def test_admit_manifest_refuses_nesting_and_malformed_bytes_without_raising_other_errors():
    for raw in (b"[" * 200_000, b"\xff", b"{", b"[]", b'"x"'):
        with pytest.raises(rg.Refused):
            rg.admit_manifest(raw, "sig", policy={"gateway_key": "k"}, founder_key="k", state={}, now=NOW)


def test_c4_signed_rollback_claim_on_degraded_host_state_stays_blocked(hw, monkeypatch):
    """Negative counterpart: the same claim, correctly founder-signed, still fails closed on degraded host state
    (BLOCKED, manifest kept for after the founder repairs the archive), never rejected, never applied."""
    calls = _degraded_archive(monkeypatch)
    inbox = _historical_claim(hw, hw.keys["founder"][0])
    out = step(hw)
    assert out["outcome"] == "BLOCKED" and "dependency archive unavailable" in out["reason"], out
    assert (inbox / "000007.json").exists() and calls == [1]
    assert not hw.runs


def test_c4_host_imports_observations_once_per_step(hw, monkeypatch):
    """Characterisation, not a regression test (it passes on 0a3cc40 too): a non-rollback step imports observations
    exactly once. The removed second import inside a historical rollback (host_facts) is verified by code inspection
    only; no host-level historical rollback runs in this suite (MANUAL_HANDOFF.md, real recipe rollback)."""
    calls = []
    real = host.sync_dependency_observations
    monkeypatch.setattr(host, "sync_dependency_observations", lambda *a: calls.append(1) or real(*a))
    _founder_release(hw)
    assert step(hw)["outcome"] == "APPLIED" and calls == [1]


# --------------------------------------------------------------------------- C7: persistence classification

def test_c7_observation_persistence_failure_is_counted_never_final(w, monkeypatch):
    running_lock(w)
    sha = bump(w)
    real = rg.merge_vulnerability_observations

    def full(*mappings):
        if any(isinstance(m, dict) and "a==0.9" in m for m in mappings):
            raise rg.Refused("vulnerability observations exceed safe limit")
        return real(*mappings)
    monkeypatch.setattr(rg, "merge_vulnerability_observations", full)
    out = w.tick()
    assert out["outcome"] == "RETRY_LATER" and out["attempt"] == 1, out
    assert sha not in svc._read_state(w.cfg.state).get("done", {})
    assert "a==0.9" not in svc._read_state(w.cfg.state).get("known_vulnerable", {})     # not recorded, not acked


# --------------------------------------------------------------------------- C8: signer compatibility matrix

class _Resp:
    def __init__(self, status, body):
        self.status, self._body = status, json.dumps(body).encode()

    def read(self):
        return self._body


def _answer(monkeypatch, status, body):
    class Conn:
        def __init__(self, *a, **k):
            pass

        def connect(self):
            pass

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return _Resp(status, body)

        def close(self):
            pass
    monkeypatch.setattr(svc, "_UnixConnection", Conn)
    monkeypatch.setattr(rg, "sign", lambda *a, **k: "sig")


def _packets():
    from tests.test_release_gateway import INPUTS, LOCK, OTHER, PARENT, RUNNING_LOCK, SHA, bound
    d = valid_deps()
    v1 = rg.review_packet("seerxo/os", "a" * 40, "b" * 40, "diff", "0" * 32)
    dep = rg.review_packet("seerxo/os", "a" * 40, d["sha"], "diff", "0" * 32, d)
    event = {"sha": SHA, "digest": "ab" * 32, "bound_images": bound(PARENT), "inputs_digest": INPUTS}
    rebound = rg.rebind_applied_dependencies(event, d, sha=OTHER, lock_text=LOCK, running_lock=RUNNING_LOCK,
                                             osv=d["osv"], provenance=d["provenance"])
    hist = rg.review_packet("seerxo/os", "a" * 40, OTHER, "diff", "0" * 32, rebound)
    assert "historical_source" in hist["dependencies"]
    return v1, dep, hist


@pytest.mark.parametrize("which", ["dep", "hist"])
def test_c8_installed_and_v1_only_signers_are_version_skew_for_evidence_packets(monkeypatch, which):
    """b90b008 (production) and the V1-only signer lines answer exactly OLD_SIGNER_REFUSAL: an uncounted wait."""
    v1, dep, hist = _packets()
    _answer(monkeypatch, 400, svc.OLD_SIGNER_REFUSAL)
    cfg = type("C", (), {"gateway_key": "k", "review_signer_socket": "/nonexistent"})()
    with pytest.raises(svc.SignerLagging):
        svc.default_review(cfg, {"dep": dep, "hist": hist}[which])


@pytest.mark.parametrize("body", [
    svc.OLD_SIGNER_REFUSAL | {"packet_formats": ["release", "release+dependencies"]},   # malformed for that signer
    {"error": "something else"},
    {"error": "review requests must be signed by the gateway and recent"},
])
def test_c8_any_other_400_is_a_counted_malformed_request(monkeypatch, body):
    v1, dep, hist = _packets()
    _answer(monkeypatch, 400, body)
    cfg = type("C", (), {"gateway_key": "k", "review_signer_socket": "/nonexistent"})()
    with pytest.raises(svc.ReviewNotAsked) as raised:
        svc.default_review(cfg, dep)
    assert type(raised.value) is svc.ReviewNotAsked


def test_c8_a_v1_packet_is_never_version_skew(monkeypatch):
    v1, dep, hist = _packets()
    _answer(monkeypatch, 400, svc.OLD_SIGNER_REFUSAL)
    cfg = type("C", (), {"gateway_key": "k", "review_signer_socket": "/nonexistent"})()
    with pytest.raises(svc.ReviewNotAsked) as raised:
        svc.default_review(cfg, v1)
    assert type(raised.value) is svc.ReviewNotAsked


def test_c8_candidate_signer_accepts_every_packet_format_it_states():
    from app import review_signer
    v1, dep, hist = _packets()
    assert review_signer.PACKET_FORMATS == ["release", "release+dependencies"]
    for packet in (v1, dep, hist):                     # historical packets are release+dependencies with a source
        assert rg.valid_packet(packet)


# --------------------------------------------------------------------------- C9: transport classification

def test_c9_connection_closed_mid_answer_is_transient_and_never_evidence():
    import http.client
    import ssl
    import urllib.error
    for error in (ssl.SSLEOFError(), ssl.SSLZeroReturnError(), http.client.IncompleteRead(b"partial"),
                  urllib.error.URLError(ssl.SSLEOFError()), http.client.RemoteDisconnected()):
        assert svc.transient_evidence_error(error), error
    for error in (ssl.SSLCertVerificationError(), urllib.error.URLError(ssl.SSLCertVerificationError()),
                  ssl.SSLError(), http.client.BadStatusLine("x"), ValueError("malformed"),
                  urllib.error.HTTPError("https://pypi.org", 404, "x", {}, None)):
        assert not svc.transient_evidence_error(error), error


def test_c9_a_cut_short_osv_answer_waits_and_never_gives_up(w):
    import ssl
    import urllib.error
    running_lock(w)
    bump(w)
    w.osv_error = urllib.error.URLError(ssl.SSLEOFError())
    outcomes = [tick_at(w, NOW + i * svc.EVIDENCE_RETRY_INTERVAL)["outcome"] for i in range(svc.MAX_ATTEMPTS + 1)]
    assert outcomes == ["WAITING_FOR_EVIDENCE"] * (svc.MAX_ATTEMPTS + 1) and w.review_calls == []


@pytest.mark.parametrize("fresh", [False, True], ids=["archived", "fresh"])
@pytest.mark.parametrize("lost", [0, 1], ids=["target", "other"])
def test_missing_archive_blocks_rollback(w, fresh, lost):
    first, second = _two_applied(w)

    events = [
        e for e in rg.read_history(w.cfg.ledger)
        if e.get("event") == "applied"
    ]
    assert len(events) == 2
    assert all(e["dependency_archive_expected"] is True for e in events)

    archive = rg.dependency_archive_path(
        w.cfg.ledger, events[lost]["digest"]
    )
    assert archive.is_file()
    original = archive.read_bytes()
    archive.unlink()

    revert = _revert(w, first)

    if fresh:
        path = w.builds / f"{w.inputs_of(revert)}.json"
        record = json.loads(path.read_text())
        record["built_from_sha"] = revert
        path.write_text(json.dumps(record))

    out = w.tick()

    assert out["outcome"] == "FOUNDER_ACTION_REQUIRED", out
    assert "dependency archive unavailable" in out["reason"], out
    assert revert not in svc._read_state(w.cfg.state).get("done", {})
    assert w.check_calls.count(revert) == 0
    assert w.review_calls.count(revert) == 0

    archive.write_bytes(original)
    archive.chmod(0o640)

    assert tick_at(
        w, NOW + timedelta(hours=2)
    )["outcome"] == "FOUNDER_REQUIRED"


@pytest.mark.parametrize("case", [
    "expired", "future", "lifetime", "timestamp",
    "policy", "repository", "branch",
])
def test_invalid_admission(hw, monkeypatch, case):
    inbox = _historical_claim(hw, hw.keys["founder"][0])
    path = inbox / "000007.json"
    draft = json.loads(path.read_bytes())

    changes = {
        "expired": {"expires_at": (NOW - timedelta(seconds=1)).isoformat()},
        "future": {"issued_at": (
            NOW + timedelta(seconds=rg.CLOCK_SKEW_S + 1)
        ).isoformat()},
        "lifetime": {
            "issued_at": NOW.isoformat(),
            "expires_at": (
                NOW + timedelta(seconds=rg.MAX_LIFETIME_S + 1)
            ).isoformat(),
        },
        "timestamp": {"issued_at": "invalid"},
        "policy": {"policy_version": draft["policy_version"] + 1},
        "repository": {"repository": "other/repository"},
        "branch": {"branch": "other-branch"},
    }

    raw = rg.canonical(draft | changes[case])
    path.write_bytes(raw)
    (inbox / "000007.sig").write_text(
        rg.sign(raw, hw.keys["founder"][0], rg.NS_RELEASE)
    )

    calls = _degraded_archive(monkeypatch)
    facts = _count_host_facts(monkeypatch)
    out = step(hw)

    assert out["outcome"] == "REJECTED", out
    assert facts == [] and calls == []
    assert not path.exists()
    assert not hw.runs


def test_recipe_host_rejects_known_vulnerable_target(hw: World):
    # The host fixture constructs and returns the gateway-service World,
    # adding hcfg, docker and deployment hooks to that same instance.
    assert isinstance(hw, World)
    running = running_lock(hw)
    sha = bump(hw)

    assert hw.inputs_of(sha) != hw.inputs_of(running)
    assert hw.tick()["outcome"] == "FOUNDER_REQUIRED"

    manifest = json.loads(next(
        hw.cfg.founder_queue.glob(f"*-{sha}.json")
    ).read_text())

    svc.publish_dependency_observations(
        hw.cfg, {"a==1.0": ["GHSA-test"]}
    )
    hw.sync_observations()

    with pytest.raises(rg.Refused, match="known vulnerable"):
        host.host_facts(
            hw.hcfg, manifest,
            rg.read_ledger(hw.cfg.ledger),
            docker=hw.docker,
        )

    assert rg.read_ledger(hw.cfg.ledger)["last_sha"] == running
    assert not hw.runs
