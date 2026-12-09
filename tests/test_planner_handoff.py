"""A planned subtask is released only through the founder-only production -> Stage C handoff: its write paths flow into
the packet, Stage C validates them again, out-of-scope paths are refused on both sides, and only the founder can hand
it off or make it READY."""
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import enums, models, stage_c_handoff as h
from tests.test_acceptance_9 import PLAN, SCOPE, j  # noqa: F401
from tests.test_b5 import ADMIN, DESK, _signed, w  # noqa: F401


def _plan_one(j, path, scope):
    j.desk_objective()
    return j.plan({"subtasks": [{**PLAN["subtasks"][0], "write_paths": [path]}]}, scope)


def test_planned_paths_flow_into_the_packet_and_the_import(j):
    j.desk_objective()
    j.plan()
    j.deliver_import(j.keys[0])
    packet = j.ptask(j.keys[0]).context["remote_stage_c"]["packet"]
    assert packet["task"]["paths"] == ["tests/test_metrics.py"]                       # exactly the subtask's write paths
    assert j.imp.context["stage_c"]["paths"] == ["tests/test_metrics.py"]            # as imported on Stage C


def test_a_planned_path_outside_the_stage_c_allow_list_is_refused_before_anything_is_sent(j):
    view = _plan_one(j, "app/main.py", ["tests/test_metrics.py", "app/main.py"])      # inside the founder's scope ...
    assert view["subtasks"][0]["paths"] == ["app/main.py"]
    r = j.handoff(view["subtasks"][0]["key"])                                         # ... but not Stage C's allow-list
    assert r.status_code == 422 and r.json()["detail"] == "SCOPE_REFUSED"
    assert "remote_stage_c" not in (j.ptask(view["subtasks"][0]["key"]).context or {}) and j.w.sc_tasks() == [] and not j.w.calls


def test_stage_c_refuses_an_out_of_scope_import_even_if_production_signed_it(j):
    j.desk_objective()
    j.plan()
    assert j.handoff(j.keys[0]).status_code == 201
    hid = j.ptask(j.keys[0]).context["remote_stage_c"]["id"]
    packet = dict(j.ptask(j.keys[0]).context["remote_stage_c"]["packet"])
    packet["task"] = {**packet["task"], "paths": ["app/main.py"]}                     # a tampered or buggy sender
    packet["payload_sha256"] = h.digest(packet)
    status = j.w.transport("PUT", h.API_PREFIX + hid, h.canonical(_signed(packet)))[0]
    assert status in (403, 409, 422) and j.w.sc_tasks() == []


@pytest.mark.parametrize("who", ["admin", "desk", "operator"])
def test_only_the_founder_can_hand_off_or_ready_a_planned_subtask(j, who):
    j.desk_objective()
    j.plan()
    k = j.keys[0]
    host, headers = {"admin": ("api.example.invalid", {"authorization": f"Bearer {ADMIN}"}),
                     "desk": ("desk.example.invalid", {"authorization": f"Bearer {DESK}"}),
                     "operator": ("api.example.invalid", {})}[who]
    with j.w.on("prod"):
        c = j.w.client(host=host, peer="127.0.0.1" if who == "operator" else "172.18.0.5")
        assert c.post(f"/tasks/{k}/handoff", headers=headers, json={"source_sha256": j.w.shown(k)}).status_code in (401, 403)
        assert c.post(f"/tasks/{k}/status", headers=headers, json={"status": "READY", "actor": "x", "reason": "x"}).status_code in (401, 403)
    assert j.ptask(k).status == enums.TaskStatus.BACKLOG and "remote_stage_c" not in (j.ptask(k).context or {})
