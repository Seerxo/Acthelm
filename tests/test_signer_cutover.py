import copy
import io
import json
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

GATE = runpy.run_path(str(
    Path(__file__).resolve().parents[1]
    / "scripts" / "check-signer-cutover.py"
))

SHA = "a" * 40


def baseline():
    return {
        "ledger": {
            "last_sha": SHA,
            "pending": None,
        },
        "sha": SHA,
        "fenced": True,
        "unit_states": {
            unit: "inactive"
            for unit in GATE["UNITS"]
        },
        "bundles": [
            {"source_sha": SHA},
            {"source_sha": SHA},
        ],
    }


def test_valid_cutover_state():
    GATE["check_state"](**baseline())


@pytest.mark.parametrize("failure", [
    "wrong_release",
    "pending_release",
    "missing_fence",
    "active_service",
    "missing_unit",
    "wrong_host_bundle",
    "wrong_gateway_bundle",
    "missing_bundle",
])
def test_invalid_cutover_state(failure):
    args = copy.deepcopy(baseline())

    if failure == "wrong_release":
        args["ledger"]["last_sha"] = "b" * 40

    elif failure == "pending_release":
        args["ledger"]["pending"] = {"sha": SHA}

    elif failure == "missing_fence":
        args["fenced"] = False

    elif failure == "active_service":
        args["unit_states"]["release-gateway.service"] = "active"

    elif failure == "missing_unit":
        del args["unit_states"]["release-host.timer"]

    elif failure == "wrong_host_bundle":
        args["bundles"][0]["source_sha"] = "b" * 40

    elif failure == "wrong_gateway_bundle":
        args["bundles"][1]["source_sha"] = "b" * 40

    elif failure == "missing_bundle":
        args["bundles"].pop()

    with pytest.raises(ValueError):
        GATE["check_state"](**args)


@pytest.mark.parametrize("trigger,negate,expected", [
    (False, True, True),
    (False, False, False),
    (True, True, False),
    (True, False, False),
])
def test_blocking_fence_condition(trigger, negate, expected):
    rows = [[
        "ConditionPathExists",
        trigger,
        negate,
        str(GATE["FENCE"]),
        0,
    ]]

    assert GATE["has_blocking_condition"](rows) is expected


def _key(d, name):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / name)], check=True)
    return d / name, (d / f"{name}.pub").read_text()


def _audit_dir(d, signer_key, founder_pub, namespace=None):
    audit = d / "review-signer"
    audit.mkdir()
    (audit / "audit-recipient.pem").write_text("-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----\n")
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(signer_key), "-n", namespace or GATE["AUDIT_NAMESPACE"],
                    str(audit / "audit-recipient.pem")], check=True, capture_output=True)
    (audit / "founder.pub").write_text(founder_pub)
    return audit


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen not installed")
@pytest.mark.parametrize("case", ["authorized", "all_swapped", "only_key_swapped", "other_namespace", "other_signer"])
def test_the_audit_recipient_is_anchored_to_the_host_founder_key(tmp_path, case):
    from app import review_signer
    assert GATE["AUDIT_NAMESPACE"] == review_signer.NS_AUDIT_RECIPIENT
    founder, founder_pub = _key(tmp_path, "founder")
    other, other_pub = _key(tmp_path, "other")
    audit = {
        "authorized": lambda: _audit_dir(tmp_path, founder, founder_pub),
        "all_swapped": lambda: _audit_dir(tmp_path, other, other_pub),       # key, certificate and signature replaced
        "only_key_swapped": lambda: _audit_dir(tmp_path, founder, other_pub),
        "other_namespace": lambda: _audit_dir(tmp_path, founder, founder_pub, "seerxo-review"),
        "other_signer": lambda: _audit_dir(tmp_path, other, founder_pub),
    }[case]()
    if case == "authorized":
        GATE["check_audit_recipient"](audit, founder_pub)
    else:
        with pytest.raises(ValueError):
            GATE["check_audit_recipient"](audit, founder_pub)


OPENSSL = shutil.which("openssl")


def _cert(d, name, validity):
    key, cert = d / f"{name}.key", d / f"{name}.pem"
    subprocess.run([OPENSSL, "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key)],
                   check=True, capture_output=True)
    if validity[0] == "-not_before":
        from datetime import datetime, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.x509.oid import NameOID

        assert validity[2] == "-not_after"
        private_key = serialization.load_pem_private_key(
            key.read_bytes(), password=None
        )
        subject = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, name)
        ])
        def utc_date(value):
            return datetime.strptime(
                value, "%Y%m%d%H%M%SZ"
            ).replace(tzinfo=timezone.utc)

        certificate = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(private_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(utc_date(validity[1]))
            .not_valid_after(utc_date(validity[3]))
            .sign(private_key, hashes.SHA256())
        )
        cert.write_bytes(
            certificate.public_bytes(serialization.Encoding.PEM)
        )
    else:
        subprocess.run([OPENSSL, "req", "-new", "-x509", "-key", str(key), "-subj", f"/CN={name}", *validity,
                        "-out", str(cert)], check=True, capture_output=True)
    return cert


READY_REFUSALS = {
    "usable": None, "founder_only": "audit recipients", "expired": "audit recipients", "not_yet_valid": "audit recipients",
    "not_a_certificate": "audit recipients", "unencryptable": "encryption", "no_key": "signing key is not installed", "open_key": "mode 0600",
    "no_gateway": "requester key", "no_log_dir": "findings log", "other_identity": "does not enroll",
    "other_key": "does not enroll", "other_gateway": "gateway key of the signed policy", "unsigned_policy": "not signed",
    "old_policy": "rollback",
    "nonce_valid": None,
    "nonce_corrupt": "nonce store",
    "nonce_large": "nonce store",
    "nonce_permissions": "nonce store",
    "nonce_empty": "nonce store",
    "nonce_full": "nonce store"}


@pytest.mark.skipif(shutil.which("ssh-keygen") is None or OPENSSL is None, reason="ssh-keygen or openssl not installed")
@pytest.mark.parametrize("case", READY_REFUSALS)
def test_ready_probe(tmp_path, monkeypatch, case):
    """READY_PROBE is what the candidate image runs, with the signer's own code, before the old signer is stopped. A bad
    certificate is always the second, which openssl alone would not read."""
    from app import release_gateway as rg, review_signer
    monkeypatch.setattr(review_signer, "OPENSSL", OPENSSL)
    founder, founder_pub = _key(tmp_path, "founder")
    (reviewer, reviewer_pub), (_, gateway_pub), (_, other_pub) = (
        _key(tmp_path, n) for n in ("reviewer", "gateway", "other"))
    audit, log_dir = tmp_path / "review-signer", tmp_path / "log"
    audit.mkdir()
    if case != "no_log_dir":
        log_dir.mkdir()
    if case.startswith("nonce_"):
        import time

        nonce = log_dir / "nonces.jsonl"
        stamp = time.time()

        data = (
            json.dumps({"created": stamp - 1000}) + "\n"
        ).encode()

        if case == "nonce_corrupt":
            data += b"not-json\n"
        elif case == "nonce_large":
            data += b"x" * review_signer.MAX_NONCE_STORE_BYTES
        elif case == "nonce_empty":
            data = b""
        elif case == "nonce_full":
            payload = bytearray(data)
            for i in range(20000):
                row = (json.dumps({
                    "nonce": f"{i:064x}",
                    "at": stamp
                }, sort_keys=True) + "\n").encode()

                if len(payload) + len(row) > review_signer.MAX_NONCE_STORE_BYTES:
                    break

                payload.extend(row)

            data = bytes(payload)

        nonce.write_bytes(data)
        nonce.chmod(
            0o644 if case == "nonce_permissions" else 0o600
        )

    validity = {"expired": ("-not_before", "20200101000000Z", "-not_after", "20200102000000Z"),
                "not_yet_valid": ("-not_before", "20991201000000Z", "-not_after", "21001201000000Z")}.get(
                    case, ("-days", "30"))
    cert = audit / "audit-recipient.pem"
    second = {"not_a_certificate": b"not a certificate\n", "founder_only": b""}.get(
        case, _cert(tmp_path, case, validity).read_bytes())
    if case == "unencryptable":
        subprocess.run([OPENSSL, "req", "-new", "-x509", "-newkey", "ed25519", "-noenc", "-keyout", str(tmp_path / "ed.key"),
                        "-subj", "/CN=ed", "-days", "30", "-out", str(tmp_path / "ed.pem")], check=True, capture_output=True)
        second = (tmp_path / "ed.pem").read_bytes()
    cert.write_bytes(_cert(tmp_path, "founder-audit", ("-days", "30")).read_bytes() + second)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(founder), "-n", GATE["AUDIT_NAMESPACE"], str(cert)],
                   check=True, capture_output=True)
    (audit / "founder.pub").write_text(founder_pub)
    (audit / "gateway.pub").write_text("" if case == "no_gateway" else gateway_pub)
    if case != "no_key":
        shutil.copy(reviewer, audit / "key")
        (audit / "key").chmod(0o644 if case == "open_key" else 0o600)
    GATE["check_audit_recipient"](audit, founder_pub)           # the founder signature alone passes in every case
    policy = json.dumps({
        "version": 6, "repository": "o/r", "branch": "main", "coders": ["claude"], "low_risk_paths": [],
        "high_risk_paths": ["*"], "max_changed_paths": 9, "require_trusted_checks": True,
        "require_independent_review": True, "auto_release": False,
        "gateway_key": other_pub if case == "other_gateway" else gateway_pub,
        "reviewer_keys": {"claude-reviewer" if case == "other_identity" else "codex":
                          other_pub if case == "other_key" else reviewer_pub}})
    host = {"policy": policy + (" " if case == "unsigned_policy" else ""), "founder_key": founder_pub.strip(),
            "policy_sig": rg.sign(policy.encode(), founder, rg.NS_POLICY),
            "min_policy_version": 7 if case == "old_policy" else 6}
    monkeypatch.setattr("sys.argv", ["-c", str(audit), str(log_dir / "findings.jsonl")])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(host)))
    if case in ("usable", "nonce_valid"):
        exec(GATE["READY_PROBE"], {})

        nonce = log_dir / "nonces.jsonl"

        if case == "usable":
            assert not nonce.exists()
        else:
            assert nonce.read_bytes() == data

        return
    with pytest.raises((SystemExit, rg.Refused), match=READY_REFUSALS[case]):
        exec(GATE["READY_PROBE"], {})


def test_the_ready_probe_runs_the_exact_image_isolated_and_refuses_on_failure():
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 1, b"", b"trace\nreview signing key is not installed\n")

    image, args = "sha256:" + "b" * 64, (Path("/etc/review-signer"), Path("/var/lib/review-signer"), {"policy": "p"})
    with pytest.raises(ValueError, match="not ready: review signing key is not installed"):
        GATE["check_signer_ready"](image, *args, run=run)
    ((argv, kw),) = calls
    assert argv[:3] == ["docker", "run", "--rm"] and image in argv and "--read-only" in argv and "-i" in argv
    assert json.loads(kw["input"]) == {"policy": "p"}
    for flag, value in (("--pull", "never"), ("--network", "none"), ("--cap-drop", "ALL"), ("--user", "10002:10002"),
                        ("--security-opt", "no-new-privileges")):
        assert argv[argv.index(flag) + 1] == value
    assert "type=bind,src=/etc/review-signer,dst=/run/review-signer,readonly" in argv
    assert "type=bind,src=/var/lib/review-signer,dst=/var/lib/review-signer" in argv
    ok = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, b"", b"")
    GATE["check_signer_ready"](image, *args, run=ok)
