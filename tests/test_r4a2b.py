"""R4a-2b automatic publication and PR cleanup on the #105 interfaces, ON (ENABLE_STAGE_C_AUTO_PUBLISH=true) over the
two-database B5 world of tests/test_b5.py. Invariants:
P1 a GitHub write of an import happens only under a coding grant the founder armed (auto_publish, audited) AND a permit
   production committed for exactly that task, run, grant, lease, commit and kind of write; single use; production
   unreachable or closing: none (fail closed).
P2 production never signs a permit after a close, and an armed grant needs the feature on.
C1 cleanup closes only the PRs this service opened (head commit it was permitted to publish), reads every page, and is
   DONE only when every permitted PR creation's outcome is explicitly known and closed; "no PR found", an unreadable
   answer or elapsed time never make it DONE.
C2 production applies a close after a permitted publication only when its own GitHub read shows no open PR of the
   branch AND Stage C reports DONE (CLEANUP_PENDING until then; the founder cannot short-cut it).
Short test ids on purpose (root conftest byte budget)."""
import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import control, enums, models, stage_c_handoff as h
from tests.test_b5 import (ASSERT, FID, KEY, _authorize, _claim, _close, _expire, _hv, _live, _poll_now,  # noqa: F401
                           _rid, w)

CHANGE = "d" * 40


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(h.AUTO_PUBLISH_FLAG, "true")


def _armed(w):
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      auto_publish=True).status_code == 201
    assert _claim(w, imp.key) is None
    return old, imp


def _permit(w, imp, wait=None, kind="pr", run_id=None):
    """Stage C's permit for one write of CHANGE; `wait` stands for production's renewal loop answering meanwhile."""
    with w.on("sc"), Session(w.sc) as s:
        return h.publication_permit(s, s.get(models.Task, imp.id), run_id or _rid(w, imp), CHANGE, wait or (
            lambda _: _poll_now(w)), kind)


def _published(w, old, imp):
    """A permitted PR creation recorded as CREATED (#7), then the founder closes the task: withdrawn on Stage C."""
    assert _permit(w, imp) is None
    with w.on("sc"), Session(w.sc) as s:
        h.record_publication(s, s.get(models.Task, imp.id), CHANGE, "https://github.com/seerxo/acthelm/pull/7")
        s.commit()
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"


def test_permit(w, monkeypatch):
    """P1: production COMMITS (audits) the permit before signing it; it is used once; reuse or an outage gets none."""
    old, imp = _armed(w)
    assert _permit(w, imp) is None
    remote = w.prod_task().context["remote_stage_c"]
    assert remote["publish_permit"]["change"] == CHANGE and remote["publication_permitted"] is True
    with Session(w.prod) as s:
        assert s.scalars(select(models.AuditLog).where(models.AuditLog.action == "handoff.publish_permit")).all()
    monkeypatch.setattr(h, "PERMIT_WAIT", timedelta(0))
    assert _permit(w, imp, wait=lambda _: None) == "stage_c_publication_permit_missing"   # reuse refused; outage
    hv = _hv(w, old["id"])
    assert [u["kind"] for u in hv["publish_used"]] == ["pr"] and hv["open_publish"]["nonce"] == \
        hv["publish_used"][0]["nonce"]


def test_permit_bound(w, monkeypatch):
    """P1: a permit issued for one run (or kind of write) never carries over to another run or kind."""
    old, imp = _armed(w)
    monkeypatch.setattr(h, "PERMIT_WAIT", timedelta(0))
    assert _permit(w, imp, wait=lambda _: None) == "stage_c_publication_permit_missing"   # request recorded
    _poll_now(w)
    _poll_now(w)                                                                     # production answered it
    hv = _hv(w, old["id"])
    assert hv["open_publish"]["nonce"] == hv["publish_request"]["nonce"]
    assert _permit(w, imp, wait=lambda _: None, kind="push") == "stage_c_publication_permit_missing"   # other kind
    assert _hv(w, old["id"])["publish_request"]["nonce"] != hv["publish_request"]["nonce"]
    with Session(w.sc) as s:                                                         # another run took over
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        grant.value = {**grant.value, "consumed_by_run_id": grant.value["consumed_by_run_id"] + 1000}
        s.commit()
    assert _permit(w, imp, wait=lambda _: None) == h.PUBLICATION_OFF   # this run no longer holds an armed grant


def test_unarmed(w):
    """P1/P2: a coding grant the founder did not arm never publishes automatically, even with the feature on; arming is
    part of the audited issue record (a grant row armed afterwards is never claimable), and never with a publication
    grant."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      auto_publish=True, publish_commit=CHANGE).status_code == 422
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    with Session(w.sc) as s:
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        grant.value = {**grant.value, "auto_publish": True}   # armed after the founder issued it
        s.commit()
    from tests.test_b5 import _try_claim
    assert _try_claim(w, imp.key) == "stage_c_handoff_authorization_mismatch"
    with Session(w.sc) as s:
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        grant.value = {k: v for k, v in grant.value.items() if k != "auto_publish"}
        s.commit()
    assert _claim(w, imp.key) is None
    assert _permit(w, imp, wait=lambda _: pytest.fail("never asks")) == h.PUBLICATION_OFF


def test_no_permit_after_close(w):
    """P2: once the founder closed the task, production signs nothing, so no permit is ever issued for it."""
    old, imp = _armed(w)
    _close(w)
    sent = []
    _poll_now(w, lambda m, p, b, hd=None: (sent.append(hd), w.transport(m, p, b, hd))[1])
    assert not [hd for hd in sent if hd and h.OPEN_PUBLISH_HEADER in hd]
    assert "publish_permit" not in w.prod_task().context["remote_stage_c"]


@pytest.mark.parametrize("closer", ["ok", "fails", "open_left"])
def test_close_after_publish(w, closer):
    """C1/C2: a close after a permitted publication stays CLEANUP_PENDING until Stage C closed the PR it opened AND
    production's own read shows none open; a failed close or a PR still open stays pending, and the founder cannot
    short-cut it."""
    old, imp = _armed(w)
    _published(w, old, imp)
    _expire(w)
    task = w.prod_task()
    assert task.status == enums.TaskStatus.WAITING_EXTERNAL and task.context["remote_stage_c"]["close_state"] == \
        "CLEANUP_PENDING"
    calls = []
    result = {"ok": {7: "closed"}, "fails": None, "open_left": None}[closer]
    with w.on("sc"), Session(w.sc) as s:
        out = h.cleanup_withdrawn(s, lambda b, c: (calls.append((b, c)), result)[1])
    assert calls == [(f"task/{imp.key}", {CHANGE})] and out[0]["cleanup"] == ("DONE" if closer == "ok" else "PENDING")
    _poll_now(w)                                                                    # production reads the report
    github = [{"number": 7, "state": "closed"}] if closer != "open_left" else [{"number": 7, "state": "open"}]
    with w.on("prod"), Session(w.prod) as s:
        verified = h.verify_cleanup(s, lambda b: github)
    _expire(w)
    task = w.prod_task()
    if closer == "ok":
        assert verified == ["TASK-0001"] and task.status == enums.TaskStatus.CANCELLED
        assert task.context["remote_stage_c"]["close_state"] == "CLOSED"
    else:
        assert verified == [] and task.status == enums.TaskStatus.WAITING_EXTERNAL
        with w.on("prod"):   # the founder cannot short-cut a pending cleanup
            r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
                "status": "CANCELLED", "actor": "founder", "evidence": "x"})
        assert r.status_code == 200 and w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL


def test_report_not_authority(w):
    """C2: Stage C reporting DONE never closes production's task while production's own GitHub read shows an open PR
    or cannot be read; production's clean read never closes it while Stage C has not reported DONE."""
    old, imp = _armed(w)
    _published(w, old, imp)
    _expire(w)
    _hv(w, old["id"], cleanup="DONE")
    _poll_now(w)
    with w.on("prod"), Session(w.prod) as s:
        assert h.verify_cleanup(s, lambda b: [{"number": 7, "state": "open"}]) == []
        assert h.verify_cleanup(s, lambda b: None) == []
    _hv(w, old["id"], cleanup="PENDING")
    _poll_now(w)
    with w.on("prod"), Session(w.prod) as s:
        assert h.verify_cleanup(s, lambda b: []) == []
    assert w.prod_task().context["remote_stage_c"]["close_state"] == "CLEANUP_PENDING"


def test_cleanup_unresolved(w):
    """C1: an UNKNOWN PR creation outcome (the run crashed) is never resolved by "no PR found" or by time; it stays
    PENDING across restarts until GitHub lists a PR of that commit, now closed."""
    old, imp = _armed(w)
    assert _permit(w, imp) is None
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    far = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    _hv(w, old["id"], publish_used=[{**u, "at": far} for u in _hv(w, old["id"])["publish_used"]])

    def cleanup(found):
        with w.on("sc"), Session(w.sc) as s:   # a fresh session per pass: a worker restart
            return h.cleanup_withdrawn(s, lambda b, c: found)[0]["cleanup"]
    assert cleanup({}) == "PENDING" and cleanup(None) == "PENDING"
    assert _hv(w, old["id"])["cleanup"] == "PENDING"
    assert cleanup({9: "closed"}) == "DONE"


@pytest.mark.parametrize("case", ["created", "push_only"])
def test_cleanup_known(w, case):
    """C1: a recorded PR creation is resolved only when GitHub lists that PR closed; a push alone creates no PR."""
    old, imp = _armed(w)
    assert _permit(w, imp, kind="push" if case == "push_only" else "pr") is None
    if case == "created":
        with w.on("sc"), Session(w.sc) as s:
            h.record_publication(s, s.get(models.Task, imp.id), CHANGE, "https://github.com/seerxo/acthelm/pull/7")
            s.commit()
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: {})[0]["cleanup"] == ("DONE" if case == "push_only" else "PENDING")
    if case == "created":
        _hv(w, old["id"], cleanup="PENDING")
        with w.on("sc"), Session(w.sc) as s:
            assert h.cleanup_withdrawn(s, lambda b, c: {8: "closed"})[0]["cleanup"] == "PENDING"   # another PR
            assert h.cleanup_withdrawn(s, lambda b, c: {7: "closed"})[0]["cleanup"] == "DONE"


def test_pr_closer(monkeypatch):
    """C1: gh_pr_closer reads every page, closes only open PRs whose head is a commit this service was permitted to
    publish, never another PR of the branch, and returns them only when a re-read shows none open."""
    from app import stage_c_runner
    pages = []
    calls = []

    def run(argv, **k):
        calls.append(argv)
        if "--paginate" in argv:
            return subprocess.CompletedProcess(argv, 0, "\n".join(json.dumps(p) for p in pages.pop(0)), "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(subprocess, "run", run)
    mine, other = {"head_sha": CHANGE}, {"head_sha": "e" * 40}
    pages[:] = [[{"number": 7, "state": "open", "merged_at": None, **mine},
                 {"number": 9, "state": "open", "merged_at": None, **other}],
                [{"number": 7, "state": "closed", "merged_at": None, **mine},
                 {"number": 9, "state": "open", "merged_at": None, **other}]]
    close = stage_c_runner.gh_pr_closer("seerxo/acthelm", "main", "seerxo-agent/acthelm")
    assert close("task/TASK-0001", {CHANGE}) == {7: "closed"}
    patches = [c for c in calls if "PATCH" in c]
    assert len(patches) == 1 and "repos/seerxo/acthelm/pulls/7" in patches[0]   # PR 9 (not ours) untouched
    assert all("--paginate" in c for c in calls if "PATCH" not in c)
    pages[:] = [[{"number": 7, "state": "open", "merged_at": None, **mine}],
                [{"number": 7, "state": "open", "merged_at": None, **mine}]]
    assert close("task/TASK-0001", {CHANGE}) is None                             # still open after the close


def test_open_permit_signed(w):
    """P1: a permit rides only inside production's signature: a forged or altered permit in an answer is refused."""
    old, imp = _live(w)
    hv = _hv(w, old["id"])
    at = datetime.now(timezone.utc)
    seq = int(hv["seq"]) + 1
    sig = KEY.sign(h._statement("open", id=old["id"], payload_sha256=old["payload_sha256"], sent_at=at.isoformat(),
                                nonce="", seq=seq)).hex()   # signed without the permit
    with w.on("sc"), Session(w.sc) as s:
        assert not h.confirm_open(s, old["id"], at.isoformat(), sig, now=at, nonce="", seq=seq,
                                  publish="a" * 32, change=CHANGE)
    assert _hv(w, old["id"]).get("open_publish") is None


@pytest.mark.parametrize("case", ["auto", "outage", "founder", "refused"])
def test_auto_chain(w, tmp_path, case):
    """P1 end to end: a founder-armed coding grant's run records its delivery evidence, then publishes that exact
    commit through publish(), each write (push, PR creation) under its own committed permit, and the PR is recorded for
    cleanup. Production unreachable: no permit, nothing pushed, the evidence stays for a founder publication grant, whose run takes the same
    permits and leaves the same record (founder). A revocation right after the PR creation's permit: the re-check stops
    it, and the record says it was never sent (refused)."""
    from app import stage_c_worker
    from tests.test_b5 import _chain_worker, _run
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {"write": True, "stage_c": {"paths": ["tests/test_metrics.py"]}}
        s.commit()
    fork, remote, hooks, scans = _chain_worker(w, tmp_path)
    old, imp = _live(w)   # the worker's own claim consumes the armed grant
    binding = {"handoff_id": old["id"], "payload_sha256": old["payload_sha256"]}
    assert _authorize(w, imp.key, auto_publish=case != "founder", **binding).status_code == 201
    if case == "outage":
        w.mp.setattr(h, "PERMIT_WAIT", timedelta(0))
    w.mp.setattr(stage_c_worker.time, "sleep", lambda s: _poll_now(w) if case != "outage" else None)
    permit = h.publication_permit

    def revoked_after(db, task, run_id, change, wait, kind="pr"):
        denial = permit(db, task, run_id, change, wait, kind)
        if kind == "pr":
            assert control.revoke_pilot_authorization(db, actor=FID)
        return denial
    if case == "refused":
        w.mp.setattr(h, "publication_permit", revoked_after)
    out = _run(w)
    if case == "founder":   # the unarmed coding run only delivers; the founder's grant then names that commit
        assert out["verdict"] == "DELIVERY_READY" and hooks["opened"] == [], out
        with Session(w.sc) as s:
            commit = s.get(models.Task, imp.id).artifacts["commit"]
        assert _authorize(w, imp.key, publish_commit=commit, **binding).status_code == 201
        out = _run(w)
    hv = _hv(w, old["id"])
    with Session(w.sc) as s:
        [ev] = s.scalars(select(models.AuditLog).where(models.AuditLog.action == h.DELIVERY_EVIDENCE)).all()
    ls = subprocess.run(["git", "--git-dir", str(remote), "for-each-ref", "--format=%(objectname)"],
                        capture_output=True, text=True, check=True).stdout.split()
    if case == "outage":
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and ls == [] and hooks["opened"] == [], out
        assert not hv.get("publish_used")
        return
    if case == "refused":
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and hooks["opened"] == [], out
        assert [(u["kind"], u["outcome"]) for u in hv["publish_used"]] == [("push", "NONE"), ("pr", "NONE")]
        return
    assert out["verdict"] == "PR_OPEN", out
    commit = ev.after["commit"]
    assert ls == [commit] and [o[3] for o in hooks["opened"]] == [commit]          # exactly the evidence commit
    assert [(u["kind"], u["outcome"]) for u in hv["publish_used"]] == [("push", "NONE"), ("pr", "CREATED")]
    assert hv["publish_used"][1]["pr"] == 999 and {u["change"] for u in hv["publish_used"]} == {commit}
    with Session(w.prod) as s:
        assert len(s.scalars(select(models.AuditLog).where(
            models.AuditLog.action == "handoff.publish_permit")).all()) == 2


def test_publish_env_never_enables(monkeypatch):
    """Only ENABLE_STAGE_C_AUTO_PUBLISH (both sides, default off) opts in; a .env STAGE_C_PUBLISH_ENABLED=true (the
    variable #109/#111 used) enables nothing, and the compose files never pass it through."""
    import yaml
    from pathlib import Path
    monkeypatch.delenv(h.AUTO_PUBLISH_FLAG)
    monkeypatch.setenv("STAGE_C_PUBLISH_ENABLED", "true")
    assert not h.auto_publish_enabled()
    root = Path(__file__).resolve().parents[1]
    for compose in root.glob("docker-compose*.yml"):
        text = compose.read_text()
        assert "STAGE_C_PUBLISH_ENABLED" not in text, compose
        for name, svc in (yaml.safe_load(text).get("services") or {}).items():
            env = svc.get("environment") or {}
            if isinstance(env, dict) and h.AUTO_PUBLISH_FLAG in env:
                assert env[h.AUTO_PUBLISH_FLAG] == "${ENABLE_STAGE_C_AUTO_PUBLISH:-false}", (compose, name)
    services = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]
    assert all(h.AUTO_PUBLISH_FLAG in services[s]["environment"] for s in ("company-api", "company-worker"))


def test_cleanup_finds_untracked_publication(w):
    """r4a2aa #2: a push or PR creation of the delivery commit that completed on GitHub after its local timeout (no
    permit outcome recorded it) is still found and closed after a withdrawal: the cleanup covers the delivery-evidence
    commits too, and stays PENDING until GitHub lists that PR closed."""
    from app import audit
    old, imp = _armed(w)
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        audit.record(s, actor="company-worker", action=h.DELIVERY_EVIDENCE, entity_type="task", entity_key=task.key,
                     task_id=task.id, after={"commit": CHANGE})
        s.commit()
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    calls = []
    with w.on("sc"), Session(w.sc) as s:
        out = h.cleanup_withdrawn(s, lambda b, c: (calls.append((b, c)), None)[1])
    assert calls == [(f"task/{imp.key}", {CHANGE})] and out[0]["cleanup"] == "PENDING"
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: {12: "closed"})[0]["cleanup"] == "DONE"


def test_capability_gate(w, monkeypatch):
    """Founder limit: without the withdrawn-publication discovery capability (a code constant), automatic publication
    is hard off whatever the .env says, and arming a grant refuses with the reason."""
    monkeypatch.setattr(h, "WITHDRAWN_PUBLICATION_DISCOVERY", False)
    assert not h.auto_publish_enabled()                                 # ENABLE_STAGE_C_AUTO_PUBLISH=true is set
    old, imp = _live(w)
    r = _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"], auto_publish=True)
    assert r.status_code == 422 and "withdrawn-publication discovery capability" in r.text, r.text
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: pytest.fail("never closes")) == []


def test_auto_other_commit(w, monkeypatch):
    """The auto path is bound to the delivery evidence and the permit's commit: another commit is never published."""
    old, imp = _armed(w)
    monkeypatch.setattr(h, "PERMIT_WAIT", timedelta(0))
    assert _permit(w, imp, wait=lambda _: None) == "stage_c_publication_permit_missing"   # request for CHANGE
    _poll_now(w)
    _poll_now(w)                                                                      # production permits CHANGE
    other = "e" * 40
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert h.publication_permit(s, task, _rid(w, imp), other, lambda _: None, "pr") \
            == "stage_c_publication_permit_missing"                                  # permit names CHANGE, not other
        assert h.publication_denial(s, task, _rid(w, imp), other, "pr") is not None   # no evidence for it


def _founder_run(w):
    """The founder's publication grant for the recorded delivery commit, consumed by a new run (none is armed)."""
    from tests.test_b5 import _end_runs, _reviewed
    old, imp = _live(w)
    binding = {"handoff_id": old["id"], "payload_sha256": old["payload_sha256"]}
    assert _authorize(w, imp.key, **binding).status_code == 201
    assert _claim(w, imp.key) is None and _reviewed(w, imp, commit=CHANGE) is None
    _end_runs(w)
    assert _authorize(w, imp.key, publish_commit=CHANGE, **binding).status_code == 201
    assert _claim(w, imp.key) is None
    return old, imp


def test_founder_pub_close_waits(w):
    """C2: a founder-granted publication takes production's permit too, so the close waits for a verified cleanup; a
    grant for another commit gets none, and an import whose founder grant never reached a write closes at once."""
    old, imp = _founder_run(w)
    with w.on("sc"), Session(w.sc) as s:
        assert h.publication_permit(s, s.get(models.Task, imp.id), _rid(w, imp), "e" * 40,
                                    lambda _: pytest.fail("never asks")) == h.PUBLICATION_OFF
    assert _permit(w, imp) is None
    assert w.prod_task().context["remote_stage_c"]["publication_permitted"] is True
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _expire(w)
    assert w.prod_task().context["remote_stage_c"]["close_state"] == "CLEANUP_PENDING"
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: {7: "closed"})[0]["cleanup"] == "DONE"
    _poll_now(w)
    with w.on("prod"), Session(w.prod) as s:
        assert h.verify_cleanup(s, lambda b: None) == []                             # GitHub unreadable: waits
        assert h.verify_cleanup(s, lambda b: [{"number": 7, "state": "closed"}]) == ["TASK-0001"]
    _expire(w)
    assert w.prod_task().status == enums.TaskStatus.CANCELLED


def test_founder_unpublished_closes(w):
    """A founder publication grant whose run never reached a GitHub write holds nothing open on either side."""
    old, imp = _founder_run(w)
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _expire(w)
    assert w.prod_task().status == enums.TaskStatus.CANCELLED
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: {})[0]["cleanup"] == "DONE"


@pytest.mark.parametrize("flag", ["true", "false"])
def test_founder_pr_unknown(w, monkeypatch, flag):
    """C1: a founder-granted PR creation is recorded before it starts, also while the feature is off, so one that
    completes after its local timeout is never ended by an empty GitHub answer."""
    old, imp = _founder_run(w)
    monkeypatch.setenv(h.AUTO_PUBLISH_FLAG, flag)
    assert _permit(w, imp) is None                        # recorded; then the creation times out locally
    monkeypatch.setenv(h.AUTO_PUBLISH_FLAG, "true")
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: {})[0]["cleanup"] == "PENDING"
        assert h.cleanup_withdrawn(s, lambda b, c: {12: "closed"})[0]["cleanup"] == "DONE"   # the late PR


def test_pr_not_sent(w):
    """A PR creation the re-check after its permit refused was never sent: it holds no cleanup open; another run's
    refusal resolves nothing."""
    old, imp = _founder_run(w)
    assert _permit(w, imp) is None
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        for run, state in ((_rid(w, imp) + 1, "PENDING"), (_rid(w, imp), "DONE")):
            h.publication_not_sent(s, task, run)
            s.commit()
            assert h.cleanup_withdrawn(s, lambda b, c: {})[0]["cleanup"] == state
