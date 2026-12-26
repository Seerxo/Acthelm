"""Offline audit reader must report missing evidence."""
import json
import runpy
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "scripts/read-review-findings.py"


@pytest.fixture
def reader(monkeypatch):
    ns = runpy.run_path(str(READER))
    main = ns["main"]

    def version(*args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0, stdout="OpenSSL 3.5.0", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", version)
    return main


def record(verdict="REJECT", cms=None, **extra):
    rejected = verdict == "REJECT"
    invalid = verdict == "INVALID"

    entry = {
        "at": "2026-12-17T10:00:00+00:00",
        "reviewer": "codex",
        "verdict": verdict,
        "base": "a" * 40,
        "sha": "b" * 40,
        "nonce": "c" * 32,
        "fingerprint": "d" * 64,
        "packet_sha256": None if invalid else "e" * 64,
        "model": None if invalid else "codex",
        "finding_claims_cms": cms,
        "audit_recipient_sha256": "f" * 64,
        "findings": (
            ["DEFECT"] if rejected
            else ["invalid_review_output"] if invalid
            else []
        ),
        "finding_count": int(rejected),
        "findings_truncated": False,
        "finding_locations": [0] if rejected else [],
        "finding_lines": [2] if rejected else [],
        "finding_reasons": ["INCORRECT_BEHAVIOUR"] if rejected else [],
    }
    entry.update(extra)
    return entry


@pytest.mark.parametrize("entry", [
    record(),
    record(cms=""),
    record(cms="   "),
    record(cms=False),
    record(cms=0),
    record(cms=[]),
    record(cms={}),
    record(cms=123),
    record(findings=["SECURITY", "answer_not_sealed"]),
    record(answer_sha256="a" * 64, answer_bytes=123),
    record(verdict="UNKNOWN"),
    record(findings="SECURITY"),
    record(verdict="APPROVE", findings=["DEFECT"]),
    record(verdict="INVALID", finding_count=1),
    record(verdict="INVALID", findings=["invalid_review_output"]),
    record(
        verdict="INVALID",
        findings=["invalid_review_output", "answer_not_sealed"],
        finding_count=0,
    ),
])
def test_incomplete_evidence_fails(reader, tmp_path, capsys, entry):
    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(entry) + "\n")

    assert reader(str(log), "unused") == 1

    result = capsys.readouterr()
    assert "record 1:" in result.err
    assert json.loads(result.out)["answer"] is None


@pytest.mark.parametrize("verdict,findings", [
    ("APPROVE", []),
    ("REJECT", ["DEFECT"]),
    ("INVALID", ["invalid_review_output"]),
])
def test_removed_cms_field_fails(
    reader, tmp_path, capsys, verdict, findings
):
    entry = record(
        verdict=verdict,
        findings=findings,
        finding_count=int(verdict == "REJECT"),
    )
    del entry["finding_claims_cms"]

    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(entry) + "\n")

    assert reader(str(log), "unused") == 1
    assert "missing sealed-answer field" in capsys.readouterr().err


def test_legitimate_absent_answer(reader, tmp_path, capsys):
    log = tmp_path / "findings.jsonl"
    entry = record(verdict="APPROVE", findings=[], finding_count=0)
    log.write_text(json.dumps(entry) + "\n")

    assert reader(str(log), "unused") == 0
    result = capsys.readouterr()
    assert result.err == ""
    assert json.loads(result.out)["answer"] is None


@pytest.mark.parametrize("value", [None, [], 1, "text", False])
def test_non_object_record_fails(reader, tmp_path, capsys, value):
    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(value) + "\n")

    assert reader(str(log), "unused") == 1
    assert "not a JSON object" in capsys.readouterr().err


def test_reader_continues_after_missing_evidence(
    reader, tmp_path, capsys
):
    log = tmp_path / "findings.jsonl"
    entries = [
        record(),
        record(verdict="APPROVE", findings=[], finding_count=0),
    ]
    log.write_text(
        "".join(json.dumps(entry) + "\n" for entry in entries)
    )

    assert reader(str(log), "unused") == 1
    result = capsys.readouterr()
    assert "record 1:" in result.err
    assert '"verdict": "APPROVE"' in result.out


@pytest.mark.parametrize("error", [
    ValueError("altered CMS"),
    OSError("openssl unavailable"),
    subprocess.TimeoutExpired("openssl", 60),
])
def test_decryption_failure_is_reported(
    reader, tmp_path, capsys, monkeypatch, error
):
    def fail(*args):
        raise error

    monkeypatch.setitem(reader.__globals__, "open_answer", fail)

    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(record(cms="sealed")) + "\n")

    assert reader(str(log), "unused") == 1
    result = capsys.readouterr()
    assert "record 1:" in result.err
    assert json.loads(result.out)["answer"] is None


def legacy_record(verdict="REJECT"):
    return {
        "at": "2026-12-17T10:00:00+00:00",
        "reviewer": "codex",
        "verdict": verdict,
        "base": "a" * 40,
        "sha": "b" * 40,
        "nonce": "c" * 32,
        "fingerprint": "d" * 64,
        "packet_sha256": "e" * 64,
        "findings": ["historical finding"] if verdict == "REJECT" else [],
        "model": "codex",
    }


def encode_record(entry):
    return (json.dumps(entry, sort_keys=True) + "\n").encode()


@pytest.mark.parametrize("verdict", ["APPROVE", "REJECT"])
def test_authenticated_legacy_history(
    reader, tmp_path, capsys, verdict
):
    import audit_boundary

    data = encode_record(legacy_record(verdict))
    log = tmp_path / "findings.jsonl"
    log.write_bytes(data)

    boundary = audit_boundary.describe_prefix(data)

    assert reader(
        str(log), "unused", trusted_boundary=boundary
    ) == 0

    result = capsys.readouterr()
    entry = json.loads(result.out)

    assert result.err == ""
    assert entry["verdict"] == verdict
    assert entry["answer"] is None
    assert entry["audit_format"] == "V1_LEGACY_UNSEALED"
    assert log.read_bytes() == data


def test_legacy_without_boundary_refused(
    reader, tmp_path, capsys
):
    log = tmp_path / "findings.jsonl"
    log.write_bytes(encode_record(legacy_record()))

    assert reader(str(log), "unused") == 1
    assert "missing sealed-answer field" in capsys.readouterr().err


def test_mixed_v1_v2_history(reader, tmp_path, capsys):
    import audit_boundary

    prefix = encode_record(legacy_record())

    suffix = encode_record(record(
        verdict="APPROVE",
        findings=[],
        finding_count=0,
    ))

    log = tmp_path / "findings.jsonl"
    log.write_bytes(prefix + suffix)

    assert reader(
        str(log),
        "unused",
        trusted_boundary=audit_boundary.describe_prefix(prefix),
    ) == 0

    result = capsys.readouterr()

    assert result.err == ""
    assert "V1_LEGACY_UNSEALED" in result.out
    assert '"verdict": "APPROVE"' in result.out


def test_legacy_after_boundary_refused(
    reader, tmp_path, capsys
):
    import audit_boundary

    prefix = encode_record(legacy_record())

    log = tmp_path / "findings.jsonl"
    log.write_bytes(prefix + prefix)

    assert reader(
        str(log),
        "unused",
        trusted_boundary=audit_boundary.describe_prefix(prefix),
    ) == 1

    assert "record 2: missing sealed-answer field" in (
        capsys.readouterr().err
    )


@pytest.mark.parametrize("fault", [
    "modified",
    "truncated",
    "wrong_count",
    "wrong_digest",
    "split_record",
])
def test_invalid_historical_boundary_refused(
    reader, tmp_path, capsys, fault
):
    import audit_boundary

    prefix = encode_record(legacy_record())
    boundary = audit_boundary.describe_prefix(prefix)
    data = prefix

    if fault == "modified":
        data = prefix.replace(b"historical", b"untrusted!")
    elif fault == "truncated":
        data = prefix[:-1]
    elif fault == "wrong_count":
        boundary["record_count"] += 1
    elif fault == "wrong_digest":
        boundary["prefix_sha256"] = "0" * 64
    elif fault == "split_record":
        boundary["prefix_bytes"] -= 1

    log = tmp_path / "findings.jsonl"
    log.write_bytes(data)

    assert reader(
        str(log), "unused", trusted_boundary=boundary
    ) == 1

    result = capsys.readouterr()

    assert "audit boundary refused" in result.err
    assert result.out == ""


def test_missing_v2_cms_after_valid_boundary(
    reader, tmp_path, capsys
):
    import audit_boundary

    prefix = encode_record(legacy_record())

    entry = record()
    del entry["finding_claims_cms"]

    log = tmp_path / "findings.jsonl"
    log.write_bytes(prefix + encode_record(entry))

    assert reader(
        str(log),
        "unused",
        trusted_boundary=audit_boundary.describe_prefix(prefix),
    ) == 1

    assert "record 2: missing sealed-answer field" in (
        capsys.readouterr().err
    )


@pytest.mark.parametrize("length", [32, 33, 48, 63, 64])
def test_historical_nonce_contract(length):
    import audit_boundary

    entry = legacy_record()
    entry["nonce"] = "a" * length

    data = encode_record(entry)
    boundary = audit_boundary.describe_prefix(data)

    assert audit_boundary.verify_prefix(data, boundary) == len(data)


@pytest.mark.parametrize("nonce", [
    "a" * 31,
    "a" * 65,
    "g" * 32,
    "A" * 32,
])
def test_invalid_historical_nonce_refused(nonce):
    import audit_boundary

    entry = legacy_record()
    entry["nonce"] = nonce

    with pytest.raises(ValueError, match="nonce"):
        audit_boundary.describe_prefix(encode_record(entry))


@pytest.mark.parametrize("field", list(record(cms="sealed")), ids=lambda field: str(list(record(cms="sealed")).index(field)))
def test_v2_missing(
    reader, tmp_path, capsys, monkeypatch, field
):
    def forbidden(*args):
        pytest.fail("malformed record reached CMS decryption")

    monkeypatch.setitem(
        reader.__globals__, "open_answer", forbidden
    )

    entry = record(cms="sealed")
    del entry[field]

    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(entry) + "\n")

    assert reader(str(log), "unused") == 1
    assert json.loads(capsys.readouterr().out)["answer"] is None


@pytest.mark.parametrize("extra", [
    {"verdict": "UNKNOWN"},
    {"finding_count": True},
    {"finding_count": -1},
    {"finding_count": 2},
    {"findings_truncated": True},
    {"finding_locations": [False]},
    {"finding_lines": [-1]},
    {"finding_reasons": []},
    {"finding_reasons": ["UNKNOWN_REASON"]},
    {"finding_reasons": ["CONTEXT_MISSING"]},
    {"findings": ["UNKNOWN_KIND"]},
    {"packet_sha256": None},
    {"audit_recipient_sha256": None},
    {"model": None},
    {"nonce": "invalid"},
    {"sha": "invalid"},
])
def test_v2_malformed(
    reader, tmp_path, capsys, monkeypatch, extra
):
    def forbidden(*args):
        pytest.fail("malformed metadata reached decryption")

    monkeypatch.setitem(
        reader.__globals__, "open_answer", forbidden
    )

    log = tmp_path / "findings.jsonl"
    log.write_text(
        json.dumps(record(cms="sealed", **extra)) + "\n"
    )

    assert reader(str(log), "unused") == 1
    assert json.loads(capsys.readouterr().out)["answer"] is None


def test_cms_only(
    reader, tmp_path, capsys, monkeypatch
):
    def forbidden(*args):
        pytest.fail("CMS-only record reached decryption")

    monkeypatch.setitem(
        reader.__globals__, "open_answer", forbidden
    )

    log = tmp_path / "findings.jsonl"
    log.write_text(
        json.dumps({"finding_claims_cms": "sealed"}) + "\n"
    )

    assert reader(str(log), "unused") == 1
    assert json.loads(capsys.readouterr().out)["answer"] is None


def test_v2_line_zero(reader, tmp_path, capsys, monkeypatch):
    answer = {"verdict": "REJECT", "fingerprint": "d" * 64,
              "findings": [{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 0,
                            "claim": "wrong"}]}

    monkeypatch.setitem(
        reader.__globals__,
        "open_answer",
        lambda cms, key: answer,
    )

    entry = record(cms="sealed", finding_lines=[0])

    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(entry) + "\n")

    assert reader(str(log), "unused") == 0
    assert json.loads(capsys.readouterr().out)["answer"] == answer


def test_audit_recovery_record(reader, tmp_path, capsys):
    import hashlib
    failure = json.dumps(record(findings=["SECURITY", "answer_not_sealed"])).encode() + b"\n"
    statement = json.dumps({"action": "resolve-audit-failure",
                            "findings_log_sha256": hashlib.sha256(failure).hexdigest(),
                            "pending_marker_sha256": None})
    recovery = json.dumps({"audit_recovery": {"statement": statement, "signature": "sig"}}).encode() + b"\n"
    log = tmp_path / "findings.jsonl"
    log.write_bytes(failure + recovery)
    assert reader(str(log), "unused") == 1           # the lost answer is still reported, never recovered
    err = capsys.readouterr().err
    assert "record 1: incomplete audit evidence" in err
    assert "record 2: audit recovery signature not verified" in err   # a log copy proves nothing without the key
    log.write_bytes(recovery + failure)               # bound to other bytes than the ones before it
    assert reader(str(log), "unused") == 1
    assert "record 1: audit recovery does not bind" in capsys.readouterr().err
    for shape in ([], "x"):                           # a statement that is not an object binds nothing
        log.write_bytes(failure + json.dumps({"audit_recovery": {"statement": json.dumps(shape), "signature": "s"}})
                        .encode() + b"\n")
        assert reader(str(log), "unused") == 1
        assert "record 2: audit recovery does not bind" in capsys.readouterr().err
    for marker in ("short", 7):                       # a named marker must be a sha256, or null
        bad = json.dumps({"action": "resolve-audit-failure", "findings_log_sha256": hashlib.sha256(failure).hexdigest(),
                          "pending_marker_sha256": marker})
        log.write_bytes(failure + json.dumps({"audit_recovery": {"statement": bad, "signature": "sig"}}).encode()
                        + b"\n")
        assert reader(str(log), "unused") == 1
        assert "record 2: audit recovery does not bind" in capsys.readouterr().err
    legacy = json.dumps({"action": "resolve-audit-failure", "findings_log_sha256": hashlib.sha256(failure).hexdigest()})
    log.write_bytes(failure + json.dumps({"audit_recovery": {"statement": legacy, "signature": "sig"}}).encode() + b"\n")
    assert reader(str(log), "unused") == 1            # a statement that does not name the marker binds nothing
    assert "record 2: audit recovery does not bind" in capsys.readouterr().err


@pytest.mark.skipif(not Path("/usr/bin/ssh-keygen").exists(), reason="ssh-keygen not installed")   # the Stage C checks image
def test_audit_recovery_needs_the_founder_signature(tmp_path, capsys, monkeypatch):
    """A copied log is untrusted: a recovery that binds the preceding bytes still needs the founder's SSH signature
    (real ssh-keygen; only `openssl version` is stubbed)."""
    import hashlib
    real = subprocess.run

    def run(args, *a, **kw):
        if list(args)[:2] == ["openssl", "version"]:
            return subprocess.CompletedProcess(args, 0, stdout="OpenSSL 3.5.0", stderr="")
        return real(args, *a, **kw)
    main = runpy.run_path(str(READER))["main"]
    monkeypatch.setattr(subprocess, "run", run)
    keys = {}
    for who in ("founder", "other"):
        real(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", who, "-f", tmp_path / who], check=True)
        keys[who] = tmp_path / who
    failure = json.dumps(record(findings=["SECURITY", "answer_not_sealed"])).encode() + b"\n"
    statement = json.dumps({"action": "resolve-audit-failure", "findings_log_sha256": hashlib.sha256(failure).hexdigest(),
                            "pending_marker_sha256": None})
    log = tmp_path / "findings.jsonl"

    def signed_by(who, namespace="acthelm-review-audit-recovery-v1"):
        (tmp_path / "statement").write_text(statement)
        real(["/usr/bin/ssh-keygen", "-q", "-Y", "sign", "-f", keys[who], "-n", namespace, tmp_path / "statement"],
             check=True, capture_output=True)
        return (tmp_path / "statement.sig").read_text()

    for who, namespace, ok in (("founder", "acthelm-review-audit-recovery-v1", True),
                               ("other", "acthelm-review-audit-recovery-v1", False),
                               ("founder", "acthelm-v1-audit-boundary", False)):
        signature = signed_by(who, namespace)
        (tmp_path / "statement.sig").unlink()
        log.write_bytes(failure + json.dumps({"audit_recovery": {"statement": statement, "signature": signature}})
                        .encode() + b"\n")
        assert main(str(log), "unused", founder_key=str(keys["founder"]) + ".pub") == 1   # record 1 stays lost
        err = capsys.readouterr().err
        assert ("record 2" not in err) is ok, err
    log.write_bytes(failure + json.dumps({"audit_recovery": {"statement": statement, "signature": "forged"}})
                    .encode() + b"\n")
    main(str(log), "unused", founder_key=str(keys["founder"]) + ".pub")
    assert "record 2: audit recovery is not signed by the founder" in capsys.readouterr().err


def _answer(**over):
    a = {"verdict": "REJECT", "fingerprint": "d" * 64,
         "findings": [{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 2,
                       "claim": "wrong"}]}
    a.update(over)
    return a


@pytest.mark.parametrize("answer", [
    None, [], "text", 0,
    _answer(verdict="APPROVE"),
    _answer(fingerprint="0" * 64),
    _answer(findings=[]),
    _answer(findings="DEFECT"),
    _answer(findings=[{"kind": "SECURITY", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 2,
                       "claim": "wrong"}]),
    _answer(findings=[{"kind": "DEFECT", "reason_code": "WEAKENED_CHECK", "path": "app/x.py", "line": 2,
                       "claim": "wrong"}]),
    {**_answer(), "extra": 1},
    _answer(findings=[{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 2,
                       "claim": 7}]),
    _answer(findings=[{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 2,
                       "claim": " "}]),
    _answer(findings=[{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": 2,
                       "claim": "x" * 1001}]),
    _answer(findings=[{"kind": "DEFECT", "reason_code": "INCORRECT_BEHAVIOUR", "path": "app/x.py", "line": True,
                       "claim": "wrong"}]),
], ids=["null", "list", "text", "zero", "verdict", "fingerprint", "count", "findings-type", "kind", "reason",
        "extra-key", "claim-type", "claim-blank", "claim-long", "line-bool"])
def test_a_sealed_rejection_must_be_the_answer_its_metadata_describes(reader, tmp_path, capsys, monkeypatch, answer):
    """Whoever holds a recipient certificate can seal anything: the opened answer is checked against the record."""
    monkeypatch.setitem(reader.__globals__, "open_answer", lambda cms, key: answer)
    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(record(cms="sealed")) + "\n")
    assert reader(str(log), "unused") == 1
    assert "record 1: sealed answer does not match its record" in capsys.readouterr().err


def _finding(kind="DEFECT", reason="INCORRECT_BEHAVIOUR", path="app/x.py", line=2, claim="wrong"):
    return {"kind": kind, "reason_code": reason, "path": path, "line": line, "claim": claim}


@pytest.mark.parametrize("finding", [
    _finding(kind="INSUFFICIENT_CONTEXT", reason="CONTEXT_MISSING", path="", line=5),   # global: line 0 only
    _finding(path=""),                                                                  # global: only INSUFFICIENT_CONTEXT
    _finding(claim=None),                                                               # past the 50 in metadata
], ids=["global-line", "global-kind", "beyond-50"])
def test_every_sealed_finding_is_a_valid_finding(reader, tmp_path, capsys, monkeypatch, finding):
    """The same per-finding rules the gateway applies before signing, for every finding, not only the first 50."""
    head = [_finding() for _ in range(50)]
    findings = head + [finding] if finding["claim"] is None else [finding]
    if finding["claim"] is None:
        findings[-1]["claim"] = 3
    answer = {"verdict": "REJECT", "fingerprint": "d" * 64, "findings": findings}
    selected = findings[:50]
    entry = record(cms="sealed", finding_count=len(findings), findings_truncated=len(findings) > 50,
                   findings=[f["kind"] for f in selected], finding_reasons=[f["reason_code"] for f in selected],
                   finding_locations=[None if f["path"] == "" else 0 for f in selected],
                   finding_lines=[None if f["path"] == "" else f["line"] for f in selected])
    monkeypatch.setitem(reader.__globals__, "open_answer", lambda cms, key: answer)
    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(entry) + "\n")
    assert reader(str(log), "unused") == 1
    assert "sealed answer does not match its record" in capsys.readouterr().err


def test_the_matching_sealed_rejection_is_read(reader, tmp_path, capsys, monkeypatch):
    monkeypatch.setitem(reader.__globals__, "open_answer", lambda cms, key: _answer())
    log = tmp_path / "findings.jsonl"
    log.write_text(json.dumps(record(cms="sealed")) + "\n")
    assert reader(str(log), "unused") == 0
    assert json.loads(capsys.readouterr().out)["answer"] == _answer()
