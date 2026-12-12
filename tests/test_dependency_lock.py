"""E02 lock parsing and marker measurement."""
from pathlib import Path

import pytest

from app import release_gateway as rg

HASH_A = "a" * 64


def test_running_unhashed_lock_and_future_hashed_lock_share_parser():
    assert rg.parse_pins("Demo_Pkg==1.2\n") == [["demo-pkg", "1.2", ""]]
    lock = f"demo-pkg==1.2 \\\n  --hash=sha256:{HASH_A}\n"
    assert rg.parse_lock(lock, hashed=True) == [(["demo-pkg", "1.2", ""], [HASH_A])]
    with pytest.raises(rg.Refused, match="without --hash"):
        rg.parse_lock("demo-pkg==1.2\n", hashed=True)
    baseline = rg.parse_lock((Path(__file__).parents[1] / "requirements.txt").read_text())
    assert len(baseline) == 51 and all(not hashes for _, hashes in baseline)


def test_marker_evaluation_and_marker_only_pin_change():
    assert rg.marker_holds("python_full_version >= '3.12.0'")
    assert not rg.marker_holds("sys_platform == 'win32'")
    assert rg.pins_changed([["demo", "1.2", "sys_platform == 'win32'"]],
                           [["demo", "1.2", "sys_platform == 'linux'"]]) == [
                               ["demo", "1.2 ; sys_platform == 'win32'", "1.2 ; sys_platform == 'linux'"]]
    with pytest.raises(rg.Refused, match="unsupported environment marker"):
        rg.marker_holds("sys_platform in 'linux'")


def test_inventory_problem_checks_marker_set_and_fixed_base_package():
    assert rg.inventory_problem([["pip", "25.0.1"], ["demo", "1.2"]],
                                [["demo", "1.2", ""]]) is None
    assert "not in the lock" in rg.inventory_problem([["pip", "25.0.1"], ["other", "2"]], [])
    assert "base image fixes pip" in rg.inventory_problem([["pip", "25.0.1"]], [["pip", "24.0", ""]])
