import copy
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


@pytest.mark.skipif(shutil.which("ssh-keygen") is None or OPENSSL is None, reason="ssh-keygen or openssl not installed")
@pytest.mark.parametrize("case", ["usable", "founder_only", "expired", "not_yet_valid", "not_a_certificate"])
def test_the_preflight_probe_refuses_a_signed_but_unusable_recipient(tmp_path, monkeypatch, case):
    """USABLE_PROBE is what the candidate image runs: the signer's own audit_recipient and seal_answer. A founder-only
    file is refused too; the bad certificate is always the second, which openssl alone would not read."""
    from app import review_signer
    monkeypatch.setattr(review_signer, "OPENSSL", OPENSSL)
    founder, founder_pub = _key(tmp_path, "founder")
    audit = tmp_path / "review-signer"
    audit.mkdir()
    validity = {"usable": ("-days", "30"), "not_a_certificate": ("-days", "30"),
                "founder_only": ("-days", "30"),
                "expired": ("-not_before", "20200101000000Z", "-not_after", "20200102000000Z"),
                "not_yet_valid": ("-not_before", "20991201000000Z", "-not_after", "21001201000000Z")}[case]
    cert = audit / "audit-recipient.pem"
    first = _cert(tmp_path, "founder-audit", ("-days", "30")).read_bytes()
    second = {"not_a_certificate": b"not a certificate\n", "founder_only": b""}.get(
        case, _cert(tmp_path, case, validity).read_bytes())
    cert.write_bytes(first + second)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(founder), "-n", GATE["AUDIT_NAMESPACE"], str(cert)],
                   check=True, capture_output=True)
    (audit / "founder.pub").write_text(founder_pub)
    GATE["check_audit_recipient"](audit, founder_pub)           # the founder signature alone passes in every case
    monkeypatch.setattr("sys.argv", ["-c", str(audit)])
    with pytest.raises(SystemExit) as code:
        exec(GATE["USABLE_PROBE"], {})
    assert (code.value.code == 0) is (case == "usable")


def test_the_usability_probe_runs_the_exact_image_isolated_and_refuses_on_failure():
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, b"", b"")

    image = "sha256:" + "b" * 64
    with pytest.raises(ValueError, match="does not accept the audit recipient"):
        GATE["check_audit_recipient_usable"](image, Path("/etc/review-signer"), run=run)
    (argv,) = calls
    assert argv[:3] == ["docker", "run", "--rm"] and image in argv and "--read-only" in argv
    for flag, value in (("--pull", "never"), ("--network", "none"), ("--cap-drop", "ALL"), ("--user", "10002:10002"),
                        ("--security-opt", "no-new-privileges")):
        assert argv[argv.index(flag) + 1] == value
    assert "type=bind,src=/etc/review-signer,dst=/run/review-signer,readonly" in argv
    ok = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, b"", b"")
    GATE["check_audit_recipient_usable"](image, Path("/etc/review-signer"), run=ok)
