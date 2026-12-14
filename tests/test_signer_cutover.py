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
