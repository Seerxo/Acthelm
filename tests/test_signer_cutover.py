import copy
import runpy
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
