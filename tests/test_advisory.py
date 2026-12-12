"""Advisory lifecycle: an observed advisory blocks its exact version until a founder-authorized correction over the
gateway's collected OSV single-advisory answer, which the host re-reads itself, establishes withdrawal or exclusion.
The observation record is never shrunk; a fresh or later positive observation always blocks again."""
import hashlib
import itertools
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app import release_gateway as rg, release_gateway_service as svc, release_host as host
from tests.test_release_host import hw, tmp_path  # noqa: F401  (host paths must not sit under a 1777 TMPDIR)
from tests.test_release_gateway import (NOW, OTHER, PARENT, RUNNING_RECORD, SHA, STATE, _keys,  # noqa: F401
                                        _observation_recovery, facts, keys, manifest, observed, refused, scope_of, seed,
                                        transact)

PKG, ADV = "fixture-dependency==1.0", "OSV-FALSE-POSITIVE"
FP = {PKG: [ADV]}
EARLY, FETCHED = NOW - timedelta(hours=2), NOW - timedelta(hours=1)
ID = dict(host_id="host-1", repository="seerxo/os", branch="main")
ENTRY = {"package": {"ecosystem": "PyPI", "name": "Fixture_Dependency"}}


def ranges(*events, kind="ECOSYSTEM"):
    return [ENTRY | {"ranges": [{"type": kind, "events": list(events)}]}]


def doc(**over):
    """The advisory's corrected revision: 0.9 up to (not including) 1.0.0, so 1.0 (== 1.0.0) is excluded."""
    return {"id": ADV, "modified": (FETCHED - timedelta(minutes=5)).isoformat(),
            "affected": [ENTRY | {"ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0.9"}, {"fixed": "1.0.0"}]}],
                                  "versions": ["0.9"]}]} | over


def evidence(keys, body, *, package=PKG, at=FETCHED):
    raw = json.dumps(body).encode()

    def fetch(url, *rest):
        assert url == rg.OSV_VULN_URL + ADV
        return raw
    return svc.advisory_evidence(ADV, package, keys["gateway"][0], at, fetch=fetch)


def statement(keys, ledger, ev, body, basis="range", *, at=FETCHED, signer="founder", **over):
    history = rg.history_path(ledger).read_bytes()
    st = {"kind": "advisory-correction", **ID, "nonce": "ab" * 16, "issued_at": at.isoformat(),
          "expires_at": (at + timedelta(hours=2)).isoformat(), "history_sha256": hashlib.sha256(history).hexdigest(),
          "evidence_sha256": hashlib.sha256(rg._observation_envelope_file(ev)[0]).hexdigest(), "advisory": ADV,
          "ecosystem": "PyPI", "package": PKG, "modified": body["modified"], "basis": basis} | over
    raw = rg.canonical(st)
    return raw, rg.sign(raw, keys[signer][0], rg.NS_ADVISORY_CORRECTION)


def correct(keys, ledger, ev, st, now=NOW):
    return rg.correct_advisory(ledger, ev, *st, gateway_key=keys["gateway"][1], founder_key=keys["founder"][1],
                               now=now, **ID)


def fix(keys, ledger, body=None, basis="range", package=PKG, **over):
    body = body or doc()
    ev = evidence(keys, body, package=package)
    return correct(keys, ledger, ev, statement(keys, ledger, ev, body, basis, package=package, **over))


def blocked(keys, tmp_path, record=None):
    """A host whose record holds `record`, observed for an earlier candidate before the evidence was collected."""
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    observed(keys, ledger, OTHER, record or FP, at=EARLY)
    return ledger


def test_gap(keys, tmp_path):
    """Investigation reproduction: an empty later answer clears nothing, and founder recovery cannot correct."""
    ledger = blocked(keys, tmp_path)
    m = manifest()
    m["evidence"]["dependencies"] = observed(keys, ledger, SHA, {})
    refused(r"known vulnerable dependency: fixture-dependency==1\.0 \(OSV-FALSE-POSITIVE\)", transact, keys, ledger, m)
    for payload in ({}, FP):
        raw, sig = _observation_recovery(keys, ledger, payload)
        refused("record is intact", rg.recover_dependency_observations, ledger, raw, sig,
                founder_key=keys["founder"][1], now=NOW, **ID)
    assert rg.read_dependency_observations(ledger) == FP == rg.effective_dependency_observations(ledger)


@pytest.mark.parametrize("body,basis", [(doc(), "range"), (doc(withdrawn="2026-10-17T10:00:00Z", affected=[]), "withdrawn")],
                         ids=itertools.count())
def test_clears(keys, tmp_path, body, basis):
    ledger = blocked(keys, tmp_path)
    event = fix(keys, ledger, body, basis)
    assert rg.read_dependency_observations(ledger) == FP                  # append-only: the record is unchanged
    assert rg.effective_dependency_observations(ledger) == {} and rg.read_history(ledger)[-1] == event
    assert transact(keys, ledger, manifest())["sha"] == SHA


EXCLUSION = [  # (doc override or raw bytes, package, refusal or None when exclusion is established)
    ({"affected": ranges({"introduced": "0"}, {"last_affected": "0.9"})}, PKG, None),
    ({"affected": ranges({"introduced": "1.1"})}, PKG, None),
    ({"affected": ranges({"introduced": "0"}, {"fixed": "1.1"})}, PKG, "still affects"),
    ({"affected": ranges({"introduced": "0.5"}, {"last_affected": "1.0"})}, PKG, "still affects"),
    ({"affected": [ENTRY | {"versions": ["1.0.0"]}]}, PKG, "still affects"),
    ({"affected": ranges({"introduced": "2"}) + ranges({"introduced": "1"})}, PKG, "still affects"),
    ({"affected": ranges({"introduced": "0"}, kind="SEMVER")}, PKG, "unsupported or ambiguous"),
    ({"affected": ranges({"introduced": "0"}, {"limit": "1.0"})}, PKG, "unsupported or ambiguous"),
    ({"affected": ranges({"introduced": "0"}, {"fixed": "1.0rc1"})}, PKG, "unsupported or ambiguous"),
    ({"affected": ranges({"introduced": "1.0"}, {"fixed": "1"})}, PKG, "unsupported or ambiguous"),
    ({"affected": ranges({"fixed": "0.9"})}, PKG, "unsupported or ambiguous"),
    ({"affected": [ENTRY | {"versions": ["2.0b1"]}]}, PKG, "cannot compare"),
    ({"affected": [ENTRY]}, PKG, "cannot compare"),                                       # incomplete entry
    ({"affected": [{"package": {"ecosystem": "PyPI", "name": "other"}, "versions": ["1.0"]}]}, PKG, "no PyPI entry"),
    ({"affected": [{"package": {"ecosystem": "npm", "name": "fixture-dependency"}}]}, PKG, "no PyPI entry"),
    ({"affected": [{"package": {"ecosystem": "pypi", "name": "fixture-dependency"}}]}, PKG, "ambiguous PyPI"),
    ({"affected": []}, PKG, "no PyPI entry"),                                             # empty answer
    ({"affected": None}, PKG, "without a package"),                                       # missing
    ({"id": "OSV-OTHER"}, PKG, "another advisory"),
    ({"modified": NOW.isoformat()}, PKG, "postdates its collection"),
    ({"modified": None}, PKG, "ISO-8601"),
    ({"withdrawn": FETCHED.isoformat()}, PKG, "withdrawal postdates"),
    (b'{"id": "OSV-FALSE-POSITIVE", "id": "x"}', PKG, "not valid JSON"),
    (b"<html>", PKG, "not valid JSON"),
    ({}, "fixture-dependency==1.0rc1", "release version"),
    ({}, "Fixture_Dependency==1.0", "release version"),
]


@pytest.mark.parametrize("body,package,match", EXCLUSION, ids=itertools.count())
def test_exclusion(body, package, match):
    raw = body if isinstance(body, bytes) else json.dumps(doc(**body)).encode()
    if match:
        refused(match, rg.advisory_exclusion, raw, ADV, package, FETCHED)
    else:
        assert rg.advisory_exclusion(raw, ADV, package, FETCHED)[0] == "range"


def test_refusals(keys, tmp_path):
    ledger = blocked(keys, tmp_path, FP | {"fixture-dependency==2.0": [ADV]})
    body = doc()
    ev = evidence(keys, body)
    good = lambda **over: statement(keys, ledger, ev, body, **over)                     # noqa: E731
    other = evidence(keys, body, package="fixture-dependency==2.0")
    cases = [
        (ev, good(advisory="OSV-OTHER"), "other evidence, advisory"),
        (ev, good(package="fixture-dependency==2.0"), "other evidence"),                 # another version
        (ev, good(ecosystem="npm"), "other evidence"),
        (other, statement(keys, ledger, other, body), "other evidence"),                 # evidence for another version
        (ev, statement(keys, ledger, other, body), "other evidence"),                    # another evidence digest
        (ev, good(host_id="host-2"), "another host"),
        (ev, good(basis="withdrawn"), "another basis or revision"),
        (ev, good(modified=EARLY.isoformat()), "another basis or revision"),
        (ev, good(history_sha256="0" * 64), "another history"),                          # stale authorization
        (ev, good(at=NOW - timedelta(hours=3)), "expired"),
        (ev, good(expires_at=(NOW + timedelta(days=2)).isoformat()), "too long-lived"),
        *[(e, statement(keys, ledger, e, body), match) for e, match in (
            (evidence(keys, body, at=NOW - timedelta(hours=25)), "stale or postdates"),
            (evidence(keys, body, at=NOW), "stale or postdates"),                          # after its authorization
            (evidence(keys, body, at=EARLY), "observation newer than the advisory evidence"))],
        (rg.observation_envelope_file(rg._observation_envelope_file(ev)[0], good(signer="gateway")[1]), good(),
         "advisory-evidence is not signed"),
        (ev, good(signer="gateway"), "advisory-correction is not signed"),
    ]
    for e, st, match in cases:
        refused(match, correct, keys, ledger, e, st)
    ledger.write_text(json.dumps(STATE | {"pending": "ab" * 32}))
    refused("release is pending", correct, keys, ledger, ev, good())
    assert rg.advisory_corrections(rg.read_history(ledger)) == ({}, 0)


def test_revisions(keys, tmp_path):
    """Replay and repeats refuse; a newer revision of the advisory suspends an older correction; no rollback."""
    ledger = blocked(keys, tmp_path, FP | {"fixture-dependency==0.8": [ADV]})
    body = doc()
    ev = evidence(keys, body)
    st = statement(keys, ledger, ev, body)
    correct(keys, ledger, ev, st)
    refused("another history", correct, keys, ledger, ev, st)                           # replay
    refused("repeats", correct, keys, ledger, ev, statement(keys, ledger, ev, body))   # same revision again
    assert rg.effective_dependency_observations(ledger) == {"fixture-dependency==0.8": [ADV]}
    newer = doc(modified=(FETCHED - timedelta(minutes=1)).isoformat())
    fix(keys, ledger, newer, package="fixture-dependency==0.8")
    assert rg.effective_dependency_observations(ledger) == FP                           # 1.0's revision is older
    refused("rolls back", fix, keys, ledger)
    fix(keys, ledger, newer)
    assert rg.effective_dependency_observations(ledger) == {}


def test_reobserved(keys, tmp_path):
    """Reactivation: OSV names the pair again. The fresh answer blocks, and so does every later one."""
    ledger = blocked(keys, tmp_path)
    fix(keys, ledger)
    fresh = manifest()
    fresh["evidence"]["dependencies"] = observed(keys, ledger, SHA, FP)
    refused("known vulnerable", rg.check_known_vulnerabilities, fresh, facts(), {})      # never cleared
    refused("known vulnerable", transact, keys, ledger, fresh)
    assert [e["event"] for e in rg.read_history(ledger)[-2:]] == [rg.REOBSERVED_EVENT, rg.OBSERVATION_IMPORTED]
    refused("known vulnerable", transact, keys, ledger, manifest())                     # a later empty answer


def test_multiple(keys, tmp_path):
    ledger = blocked(keys, tmp_path, {PKG: [ADV, "OSV-REAL"]})
    fix(keys, ledger)
    refused(r"fixture-dependency==1\.0 \(OSV-REAL\)$", transact, keys, ledger, manifest())


def test_old_receipt(keys, tmp_path):
    """A receipt acknowledged before a correction never authorizes, on the host or as the gateway's outstanding."""
    ledger = blocked(keys, tmp_path)
    m = manifest()
    m["evidence"]["dependencies"] = old = observed(keys, ledger, SHA, {}, at=EARLY)
    cfg = SimpleNamespace(ledger=ledger, outbox=tmp_path / "none", founder_queue=tmp_path / "none")
    waiting = lambda: svc._outstanding(cfg, {"awaiting": [svc._awaiting_entry(m)]}, STATE, OTHER, NOW)[0]  # noqa
    receipt = {k: old[k] for k in ("sequence", "queried_at", "response_sha256")}
    assert waiting() and svc._observation_current(receipt, {"osv": receipt}, NOW, ledger)
    fix(keys, ledger)
    refused("acknowledged before the latest advisory correction", transact, keys, ledger, m)
    assert not waiting() and not svc._observation_current(receipt, {"osv": receipt}, NOW, ledger)
    assert transact(keys, ledger, manifest())["sha"] == SHA                            # observed again: admitted


def test_crash(keys, tmp_path, monkeypatch):
    """A concurrent import makes an authorization stale; an import crashing between invalidation and its
    acknowledgement is completed by its replay, invalidating once."""
    ledger = blocked(keys, tmp_path)
    body = doc()
    ev = evidence(keys, body)
    st = statement(keys, ledger, ev, body)
    observed(keys, ledger, OTHER, {}, at=EARLY)                                         # lands first
    refused("another history", correct, keys, ledger, ev, st)
    fix(keys, ledger)
    envelope = rg.observation_envelope(FP, candidate_sha=SHA, sequence=3, issued_at=NOW, queried_at=NOW.isoformat(),
                                       response_sha256="d" * 64, scope=scope_of(facts()), **ID)
    raw = rg.observation_envelope_file(envelope, rg.sign(envelope, keys["gateway"][0], rg.NS_OBSERVATION))
    imported = lambda: rg.import_dependency_observation_envelope(ledger, raw, gateway_key=keys["gateway"][1],  # noqa
                                                                 now=NOW, **ID)
    append = rg._append_history

    def crash(path, event):
        if event["event"] == rg.OBSERVATION_IMPORTED:
            raise OSError("crash")
        append(path, event)
    with monkeypatch.context() as patch:
        patch.setattr(rg, "_append_history", crash)
        pytest.raises(OSError, imported)
    imported()
    kinds = [e["event"] for e in rg.read_history(ledger)]
    assert kinds.count(rg.REOBSERVED_EVENT) == 1 and kinds[-1] == rg.OBSERVATION_IMPORTED
    assert rg.effective_dependency_observations(ledger) == FP


def test_legacy(keys, tmp_path):
    """History without corrections derives exactly the record; corrections move no release floor; malformed ones
    fail closed."""
    ledger = blocked(keys, tmp_path)
    assert rg.advisory_corrections(rg.read_history(ledger)) == ({}, 0)
    assert rg.effective_dependency_observations(ledger) == FP
    fix(keys, ledger)
    assert rg.history_problem(json.loads(ledger.read_text()), rg.read_history(ledger)) is None
    with rg.history_path(ledger).open("ab") as history:
        history.write(rg.canonical({"event": rg.CORRECTION_EVENT, "package": PKG}) + b"\n")
    refused("advisory correction history is malformed", rg.effective_dependency_observations, ledger)


def test_replacement():
    host = facts(lock="fixture-dependency==1.1\n",
                 build_record=RUNNING_RECORD | {"installed": RUNNING_RECORD["installed"] | {
                     "packages": [["fixture-dependency", "1.1"], ["pip", "25.0.1"]]}})
    rg.check_known_vulnerabilities({"evidence": {}}, host, FP)           # 1.0 replaced: not applicable, admitted
    refused("known vulnerable", rg.check_known_vulnerabilities, {"evidence": {}}, facts(), FP)


def test_e12(keys, tmp_path):
    """E12: a recipe change whose OSV answer is not the acknowledged observation is refused by that host check, with
    a valid review of exactly that answer (so no earlier review binding refuses it)."""
    from tests.test_dependency_admission import IMAGES, LOCK, NEW_INPUTS, PREVIOUS, RECIPE, measured, record
    from tests.test_dependency_admission import evidence as reviewed
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    host = facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK, previous_lock=PREVIOUS, build_record=record())

    def release(osv_over):
        m = manifest(approver="founder", changed_paths=RECIPE, images=IMAGES,
                     evidence=reviewed(record(), measurements=measured(osv_over)))
        m["evidence"]["dependencies"] = observed(keys, ledger, SHA, {}, scope=scope_of(host))
        return transact(keys, ledger, m, "founder", host=host)
    for over in ({"response_sha256": "e" * 64}, {"queried_at": EARLY.isoformat()},
                 {"vulnerable": {"demo==0.9": ["OSV-X"]}}):
        refused("not the observation the host acknowledged", release, over)
    assert release({})["sha"] == SHA


def test_gateway(tmp_path):
    """The gateway derives the host's state: it waits, unreviewed, on a known vulnerable candidate and signs it once a
    correction is in force and it has observed the candidate again."""
    from tests.test_release_gateway_service import World, osv_answer
    w = World(tmp_path)
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()

    def tick(vulnerable, at):
        run = lambda: svc.tick(w.cfg, now=at, clock=lambda: at, checks=w.checks, review=w.review,  # noqa: E731
                               collect_observations=lambda *a: osv_answer(vulnerable))
        out = run()
        if out.get("reason", "").startswith("dependency observations published"):
            rg.import_dependency_observation_envelope(w.cfg.ledger, (w.cfg.outbox / out["observation"]).read_bytes(),
                                                      gateway_key=w.keys["gateway"][1], now=at, **ID)
            out = run()
        return out
    assert tick({"demo==1": [ADV]}, NOW)["reason"] == f"known vulnerable dependency: demo==1 ({ADV})"
    assert not w.review_calls
    at, body = NOW + timedelta(minutes=1), doc(affected=[{"package": {"ecosystem": "PyPI", "name": "demo"},
                                                         "versions": ["0.9"]}])
    ev = evidence(w.keys, body, package="demo==1", at=at)
    correct(w.keys, w.cfg.ledger, ev, statement(w.keys, w.cfg.ledger, ev, body, package="demo==1", at=at),
            now=at + timedelta(minutes=1))
    out = tick({}, at + timedelta(minutes=1))
    assert out["outcome"] == "SIGNED" and w.host_verify(out["detail"])


def test_host(hw):
    """The root CLI: refused while a release awaits admission (its receipt would be stranded below the floor)."""
    from tests.test_release_gateway_service import osv_answer
    from tests.test_release_host import step
    hw.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    hw.push()
    svc.tick(hw.cfg, now=NOW, clock=lambda: NOW, checks=hw.checks, review=hw.review,
             collect_observations=lambda *a: osv_answer({"demo==1": [ADV]}))
    assert step(hw)["outcome"] == "IDLE"                                                # imported
    at, body = NOW + timedelta(minutes=1), doc(affected=[{"package": {"ecosystem": "PyPI", "name": "demo"},
                                                         "versions": ["0.9"]}])
    files = [hw.tmp / "c.evidence", hw.tmp / "c.json", hw.tmp / "c.sig"]
    files[0].write_bytes(evidence(hw.keys, body, package="demo==1", at=at))
    raw, sig = statement(hw.keys, hw.hcfg.ledger, files[0].read_bytes(), body, package="demo==1", at=at)
    files[1].write_bytes(raw)
    files[2].write_text(sig)
    queued = hw.cfg.outbox / "000007-queued.json"
    queued.write_text("{}")
    refused("awaits admission", host.correct_advisory, hw.hcfg, *files, now=at, machine_id="host-1")
    queued.unlink()
    assert host.correct_advisory(hw.hcfg, *files, now=at, machine_id="host-1")["outcome"] == "CORRECT_ADVISORY_DONE"
    assert rg.effective_dependency_observations(hw.hcfg.ledger) == {}


def test_cli(keys, tmp_path, monkeypatch, capsys):
    """`advisory-evidence ID NAME==VER OUT` over the real collector: it writes the gateway-signed OSV answer; an id
    that is not an advisory, a failed fetch, a redirect or a truncated body writes nothing."""
    import urllib.error
    cfg = {k: str(tmp_path / k) for k in ("repository", "branch", "clone", "fetch_url", "policy", "policy_sig",
                                          "founder_key", "ledger", "state", "outbox", "founder_queue",
                                          "review_signer_socket", "identity_report")}
    (tmp_path / "config.json").write_text(json.dumps(cfg | {"gateway_key": str(keys["gateway"][0]),
                                                            "checks_command": ["true"]}))
    monkeypatch.setenv("RELEASE_GATEWAY_CONFIG", str(tmp_path / "config.json"))
    out, body, url, calls = tmp_path / "ev" / "out", json.dumps(doc()).encode(), rg.OSV_VULN_URL + ADV, []

    class Answer:
        status = 200

        def __init__(self, at=url, length=None):
            self.at, self.length = at, length

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def geturl(self):
            return self.at

        def read(self, n):
            return body[:n]

        def getheader(self, name):
            return self.length

    def run(answer, advisory=ADV):
        def urlopen(request, timeout):
            calls.append((request.full_url, request.data, timeout))
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(svc.urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(svc.sys, "argv", ["release-gateway", "advisory-evidence", advisory, PKG, str(out)])
        return svc.main()

    assert run(Answer(), advisory="../vulns") == 2 and not calls and not out.exists()
    assert run(urllib.error.URLError("unreachable")) == 2 and not out.exists()
    assert "refused: URLError" in capsys.readouterr().err
    for answer, why in ((Answer(at=url + "?moved"), "another URL"), (Answer(length=str(len(body) + 1)), "truncated")):
        assert run(answer) == 2
        error = capsys.readouterr().err
        assert "refused:" in error and why in error
        assert not out.exists()
    assert run(Answer(length=str(len(body)))) == 0
    assert calls[-1] == (url, None, svc.OSV_TIMEOUT_S) and len(calls) == 4
    raw, sig = rg._observation_envelope_file(out.read_bytes())
    assert rg.verify(raw, sig, keys["gateway"][1], rg.NS_ADVISORY_EVIDENCE)
    st = json.loads(raw)
    assert (st["advisory"], st["package"], st["url"]) == (ADV, PKG, url)
    assert __import__("base64").b64decode(st["response"]) == body


def test_fetch(keys, monkeypatch):
    """Gateway advisory evidence over the real OSV fetch: it asks for the single advisory with OSV's timeout and size
    cap, and a non-200 answer, an oversized body or a malformed length is an error, never evidence."""
    body, url, reads = json.dumps(doc()).encode(), rg.OSV_VULN_URL + ADV, []

    class Answer:
        def __init__(self, status=200, raw=body, length=None):
            self.status, self.raw, self.length = status, raw, length

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def geturl(self):
            return url

        def read(self, n):
            reads.append(n)
            return self.raw[:n]

        def getheader(self, name):
            return self.length

    def collect(answer):
        monkeypatch.setattr(svc.urllib.request, "urlopen", lambda request, timeout: answer)
        return svc.advisory_evidence(ADV, PKG, keys["gateway"][0], FETCHED)

    for answer, why in ((Answer(status=404), "HTTP 404"), (Answer(raw=b"x" * (svc.MAX_OSV_RESPONSE + 1)), "more than"),
                        (Answer(length="12x"), "truncated or malformed")):
        with pytest.raises(RuntimeError, match=why):
            collect(answer)
    raw, sig = rg._observation_envelope_file(collect(Answer(length=str(len(body)))))
    assert set(reads) == {svc.MAX_OSV_RESPONSE + 1}
    assert rg.verify(raw, sig, keys["gateway"][1], rg.NS_ADVISORY_EVIDENCE)
    assert not rg.verify(raw, sig, keys["gateway"][1], rg.NS_OBSERVATION)              # bound to its namespace
    assert __import__("base64").b64decode(json.loads(raw)["response"]) == body


def test_outage(tmp_path):
    """A correction in force does not let the gateway skip re-observing the candidate: a failed OSV observation is a
    counted retry, never a review or a signature, and only a later successful observation signs."""
    from tests.test_release_gateway_service import World, osv_answer
    w = World(tmp_path)
    w.commit("docs", **{"docs/HANDOFF.md": "new\n"})
    w.push()

    def tick(at, collect):
        run = lambda: svc.tick(w.cfg, now=at, clock=lambda: at, checks=w.checks, review=w.review,  # noqa: E731
                               collect_observations=collect)
        out = run()
        if out.get("reason", "").startswith("dependency observations published"):
            rg.import_dependency_observation_envelope(w.cfg.ledger, (w.cfg.outbox / out["observation"]).read_bytes(),
                                                      gateway_key=w.keys["gateway"][1], now=at, **ID)
            out = run()
        return out

    def down(*args):
        raise OSError("OSV unreachable")
    assert tick(NOW, lambda *a: osv_answer({"demo==1": [ADV]}))["reason"].startswith("known vulnerable")
    at, body = NOW + timedelta(minutes=1), doc(affected=[{"package": {"ecosystem": "PyPI", "name": "demo"},
                                                         "versions": ["0.9"]}])
    ev = evidence(w.keys, body, package="demo==1", at=at)
    correct(w.keys, w.cfg.ledger, ev, statement(w.keys, w.cfg.ledger, ev, body, package="demo==1", at=at),
            now=at + timedelta(minutes=1))
    out = tick(at + timedelta(minutes=1), down)
    assert out["outcome"] == "RETRY_LATER" and "dependency observation failed: OSError" in out["detail"]
    assert out["attempt"] == 1 and not w.review_calls
    out = tick(at + timedelta(minutes=2), lambda *a: osv_answer({}))
    assert out["outcome"] == "SIGNED" and w.host_verify(out["detail"]) and len(w.review_calls) == 1

@pytest.mark.parametrize("events", [
    [{"fixed": "0.9"}, {"introduced": "2.0"}],
    [{"introduced": "0.1"}, {"introduced": "2.0"}],
    [{"introduced": "0.1"}, {"fixed": "0.5"}, {"fixed": "0.9"}],
    [{"introduced": "2.0"}, {"fixed": "0.9"}],
], ids=["orphan", "double-open", "double-close", "reverse"])
def test_range_order(events):
    raw = json.dumps(doc(affected=ranges(*events))).encode()
    with pytest.raises(rg.Refused, match="ambiguous affected range"):
        rg.advisory_exclusion(raw, ADV, PKG, FETCHED)


@pytest.mark.parametrize("events,version,expected", [
    ([{"introduced": "1.0"}], "1.0", True),
    ([{"introduced": "1.0"}], "0.9", False),
    ([{"introduced": "0.1"}, {"fixed": "1.0"}], "1.0", False),
    ([{"introduced": "0.1"}, {"last_affected": "1.0"}], "1.0", True),
    ([{"introduced": "0.1"}, {"last_affected": "1.0"}], "1.1", False),
    ([{"introduced": "0.1"}, {"fixed": "0.9"},
      {"introduced": "2.0"}], "2.0", True),
], ids=["open", "before", "fixed", "inclusive", "after", "reopen"])
def test_range_bounds(events, version, expected):
    assert rg._in_range(
        {"type": "ECOSYSTEM", "events": events},
        rg._release(version),
    ) is expected


def test_osv_live_contract():
    """Offline replay of the public OSV batch response collected
    on 2026-12-11 for requests==2.19.0."""
    raw = b'{"results":[{"vulns":[{"id":"GHSA-9hjg-9r4m-mvj7","modified":"2026-10-19T20:00:04.716114Z"},{"id":"GHSA-9wx4-h78v-vm56","modified":"2026-09-10T03:50:13.740879Z"},{"id":"GHSA-gc5v-m9x4-r6x2","modified":"2026-09-10T03:50:39.207922Z"},{"id":"GHSA-j8r2-6x86-q33q","modified":"2026-09-10T03:50:01.756149Z"},{"id":"GHSA-x84v-xcm2-53pg","modified":"2024-10-21T21:42:55.896669Z"},{"id":"PYSEC-2018-28","modified":"2023-11-08T04:00:04.815794Z"},{"id":"PYSEC-2023-74","modified":"2023-11-08T04:12:35.436175Z"},{"id":"PYSEC-2026-1872","modified":"2026-07-07T17:47:00.332079Z"},{"id":"PYSEC-2026-1873","modified":"2026-07-07T17:46:36.762141Z"},{"id":"PYSEC-2026-2275","modified":"2026-07-13T07:15:43.964902Z"}]}]}'
    facts = {
        "installed": {"packages": [["requests", "2.19.0"]]},
        "pins": [["requests", "2.19.0", ""]],
        "pins_changed": [],
    }

    def fetch(path, body):
        assert path == "querybatch"
        assert body == {"queries": [{
            "package": {"name": "requests", "ecosystem": "PyPI"},
            "version": "2.19.0",
        }]}
        return raw

    measured = svc.osv_evidence(facts, NOW, fetch=fetch)

    assert measured["source"] == rg.OSV_SOURCE
    assert measured["response_sha256"] == '7e1d787a137ad7e77c64e9df604f1826f637015e24c1ec37542ffb34a129ddef'
    assert measured["vulnerable"] == {
        "requests==2.19.0": ['GHSA-9hjg-9r4m-mvj7', 'GHSA-9wx4-h78v-vm56', 'GHSA-gc5v-m9x4-r6x2', 'GHSA-j8r2-6x86-q33q', 'GHSA-x84v-xcm2-53pg', 'PYSEC-2018-28', 'PYSEC-2023-74', 'PYSEC-2026-1872', 'PYSEC-2026-1873', 'PYSEC-2026-2275']
    }

    # A paginated batch is incomplete and must fail closed.
    partial = json.loads(raw)
    partial["results"][0]["next_page_token"] = "more"

    with pytest.raises(ValueError, match="paginated"):
        svc.osv_evidence(
            facts, NOW,
            fetch=lambda *_: json.dumps(partial).encode(),
        )

@pytest.mark.parametrize("ids", [
    [{}],
    [[]],
    [None],
    [123],
    ["GHSA-A", 123],
    ["GHSA-A", "GHSA-A"],
    ["GHSA-B", "GHSA-A"],
    ["invalid id"],
], ids=[
    "object", "array", "null", "number",
    "mixed", "duplicate", "unsorted", "format",
])
def test_osv_invalid_ids(ids):
    evidence = {
        "source": rg.OSV_SOURCE,
        "queried_at": NOW.isoformat(),
        "response_sha256": "a" * 64,
        "vulnerable": {PKG: ids},
    }

    with pytest.raises(rg.Refused, match="malformed"):
        rg.check_osv_evidence(
            evidence, [tuple(PKG.split("=="))], NOW
        )


def test_osv_valid_ids():
    evidence = {
        "source": rg.OSV_SOURCE,
        "queried_at": NOW.isoformat(),
        "response_sha256": "a" * 64,
        "vulnerable": {PKG: ["GHSA-A", "GHSA-B"]},
    }

    assert rg.check_osv_evidence(
        evidence, [tuple(PKG.split("=="))], NOW
    ) == evidence["vulnerable"]

    evidence["vulnerable"] = {}

    assert rg.check_osv_evidence(
        evidence, [tuple(PKG.split("=="))], NOW
    ) == {}

@pytest.mark.parametrize("field,value", [
    ("package", {}),
    ("package", []),
    ("advisory", {}),
    ("advisory", []),
    ("envelope_sha256", "invalid"),
], ids=["pkg-object", "pkg-array", "adv-object", "adv-array", "digest"])
def test_bad_reobservation(field, value):
    event = {
        "event": rg.REOBSERVED_EVENT,
        "package": PKG,
        "advisory": ADV,
        "envelope_sha256": "a" * 64,
    }
    event[field] = value
    with pytest.raises(rg.Refused, match="malformed"):
        rg.advisory_corrections([event])


@pytest.mark.parametrize("digests", [
    ["unexpected"],
    "unexpected",
    123,
    None,
    {"sha256": []},
], ids=["array", "string", "number", "null", "hash-array"])
def test_bad_pypi_digest(digests):
    lock = PKG + " --hash=sha256:" + "a" * 64
    response = {
        "info": {
            "name": PKG.split("==")[0],
            "version": PKG.split("==")[1],
        },
        "urls": [{"digests": digests}],
    }
    with pytest.raises(ValueError, match="malformed digest"):
        svc._provenance_evidence(
            lock, NOW,
            lambda *_: json.dumps(response).encode(),
            lambda: 0,
        )
