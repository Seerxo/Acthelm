"""One stored text or number JSON cannot carry must not take the whole Desk state down: it hides all that needs the founder."""
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy.orm import Session

from app import desk, merge_authority, models
from tests.test_desk_api import _call, _seed
from tests.test_founder_authorization import env  # noqa: F401 (fixture)


@pytest.fixture
def seeded(env, monkeypatch, tmp_path):  # noqa: F811
    _seed(env[0], monkeypatch)
    (tmp_path / "ledger/host").mkdir(mode=0o700, parents=True)
    monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "ledger"))
    return env[0]


@pytest.mark.parametrize("bad", [{"what": "a \ud800 push"}, {"at": float("nan")}, {"at": float("inf")}], ids=["surrogate", "nan", "infinity"])
def test_a_ledger_value_json_cannot_carry_hides_nothing(seeded, bad):
    good = {"found": 5, "commit": "3" * 40, "what": "ein Stoß 🚀", "at": "2026-12-22T00:00:00+00:00"}
    merge_authority.write_state({"head": "1" * 40, "checked_at": datetime.now(timezone.utc).isoformat(),
                                 "problems": [{**good, "commit": "4" * 40, **bad}, good]})
    code, state = _call("/desk/state")
    assert code == 200
    shown = {n["evidence"]: n for n in state["needs_you"]}
    assert shown[f"main_change {'3' * 40} 5"]["why"] == good["what"]                         # normal text as it is
    odd = shown[f"main_change {'4' * 40} 5"]
    assert (odd["why"], odd["since"]) == ((r"a \ud800 push", good["at"]) if "what" in bad else (good["what"], None))


def test_nor_does_a_database_value(seeded):
    with Session(seeded) as db:
        db.add(models.ControlState(key=desk.watchdog.HOST_METRICS_KEY, updated_by="t", value={
            "cpu_percent": float("nan"), "ram_percent": 41.5, "collection": {"box \udfff": "UNKNOWN"}}))
        db.commit()
    code, state = _call("/desk/state")
    assert code == 200
    assert state["health"]["resources"]["cpu_percent"] is None and state["health"]["resources"]["ram_percent"] == 41.5
    assert state["health"]["collection"] == {r"box \udfff": "UNKNOWN"}


def test_a_state_json_can_carry_is_not_changed():
    value = {"a": ["ß🚀\u2028\x00", 1, 1.5, None, True, ("x",)], 3: {"é": -0.0}}
    assert json.dumps(desk._encodable(value)) == json.dumps(value)
