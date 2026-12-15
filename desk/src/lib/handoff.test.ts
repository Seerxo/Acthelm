import assert from "node:assert/strict"
import { test } from "node:test"
import { approvalState, liveView, releaseBlock, shownTask, taskView, viewChanged, viewDigest, type HandoffView } from "./handoff.ts"

const H: HandoffView = { id: "00000000-0000-4000-8000-000000000001", payload_sha256: "a".repeat(64), delivery: "PENDING",
  remote_task_key: null, released_at: "2026-11-17T10:00:00+00:00", expires_at: "2026-11-18T10:00:00+00:00",
  last_error_code: null, freshness: "UNKNOWN", snapshot: null }
const ok = { founder: true, enabled: true, status: "BACKLOG", risk: "LOW", handoff: null, bodyError: null }

test("only the verified founder, on an enabled sender, releases an unreleased releasable task", () => {
  assert.equal(releaseBlock(ok), null)
  assert.equal(releaseBlock({ ...ok, risk: "LOW" }), null)
  for (const s of ["READY", "BLOCKED"]) assert.equal(releaseBlock({ ...ok, status: s }), null)
  for (const f of [{ founder: null }, { founder: false }, { enabled: false }, { status: null }, { status: "IN_PROGRESS" },
    { status: "DONE" }, { handoff: H }, { risk: "MEDIUM" }, { risk: "HIGH" }, { risk: undefined },
    { bodyError: "Choose at least one file the task may change." }])
    assert.ok(releaseBlock({ ...ok, ...f }), JSON.stringify(f))
})

test("a suspended or refused delivery may be retried with valid text", () => {
  for (const delivery of ["SUSPENDED", "REFUSED"]) {
    assert.equal(releaseBlock({ ...ok, status: "WAITING_EXTERNAL", handoff: { ...H, delivery } }), null)
    assert.ok(releaseBlock({ ...ok, founder: false, handoff: { ...H, delivery } }))
  }
  assert.ok(releaseBlock({ ...ok, status: "WAITING_EXTERNAL", handoff: { ...H, delivery: "DELIVERED" } }))
})

test("coding approval is what a fresh Stage C report says, otherwise unknown", () => {
  assert.deepEqual(approvalState(null).release, ["Not released", "neutral"])
  assert.equal(approvalState(H).release[1], "info")
  assert.equal(approvalState({ ...H, delivery: "REFUSED", last_error_code: "HTTP_409" }).release[0], "Released · delivery refused (HTTP_409)")
  const snap = (status: string) => ({ authorization: { status, expires_at: "2999-01-01T00:00:00Z" }, production_open: "CURRENT" })
  assert.equal(approvalState({ ...H, snapshot: snap("ACTIVE") }).coding[0], "Unknown: no fresh Stage C report")   // stale
  assert.deepEqual(approvalState({ ...H, freshness: "FRESH", snapshot: snap("ACTIVE") }).coding, ["Approved on Stage C", "success"])
  assert.equal(approvalState({ ...H, freshness: "FRESH", snapshot: snap("NONE") }).coding[1], "warning")
  assert.equal(approvalState({ ...H, freshness: "FRESH", snapshot: snap("EXPIRED") }).coding[1], "danger")
  assert.equal(approvalState({ ...H, freshness: "FRESH", snapshot: null }).coding[1], "warning")
})

test("a stale report never shows as a current Stage C approval on any list row", () => {
  const at = "2026-11-17T12:00:00Z", t0 = Date.parse(at)
  const row = { ...H, freshness: "FRESH" as const, snapshot: { generated_at: at, production_open: "CURRENT",
    authorization: { status: "ACTIVE", expires_at: "2999-01-01T00:00:00Z" } } }
  assert.notEqual(approvalState(liveView(row, t0 + 60_000), t0 + 60_000).coding[1], "warning")     // fresh: the real state
  assert.equal(approvalState(liveView(row, t0 + 181_000), t0 + 181_000).coding[1], "warning")     // stale: Unknown
})

test("a late answer for another task is never shown or released (R4 pre-review finding 3)", () => {
  const one = { key: "TASK-0001", status: "BACKLOG" }, two = { key: "TASK-0002", status: "WAITING_EXTERNAL" }
  assert.equal(shownTask("TASK-0002", two), two)
  assert.equal(shownTask("TASK-0002", one), null)   // a poll for the previously opened task landed late
  assert.equal(shownTask(null, one), null)          // reset ("Start another") while a read was in flight
  assert.equal(shownTask("TASK-0001", null), null)
})

test("LOW only for a retry too, and an unreported risk is never LOW (R4b review finding 3)", () => {
  for (const delivery of ["SUSPENDED", "REFUSED"]) for (const risk of ["HIGH", "MEDIUM", undefined])
    assert.ok(releaseBlock({ ...ok, risk, status: "WAITING_EXTERNAL", handoff: { ...H, delivery } }), `${delivery} ${risk}`)
  assert.match(releaseBlock({ ...ok, risk: undefined })!, /not reported/)
})

test("the release names the same digest the API derives from the stored task (app/stage_c_handoff.py view_digest)", async () => {
  const t = { title: 'Fix goal rounding — ü "q"', objective: "Round progress once\nok", success_criteria: "Tests pass",
    project: "company-os", context: { write: true, stage_c: { paths: ["app/goals.py", "tests/test_goals.py"] } } }
  assert.equal(await viewDigest(taskView(t)), "a6ee1d4d6f4353b42ffcec645bdb80391760dba0cdbed249ac9410b70f59152b")   // from Python
  assert.notEqual(await viewDigest(taskView({ ...t, objective: "edited" })), await viewDigest(taskView(t)))
})

test("the release names what is SHOWN: a later read that differs blocks Release until reloaded (R4b review)", async () => {
  const t = { title: "T", objective: "o", success_criteria: "s", project: "company-os", context: { stage_c: { paths: ["app/goals.py"] } } }
  const shown = taskView(t)
  for (const later of [{ ...t, objective: "edited" }, { ...t, context: { stage_c: { paths: ["app/metrics_store.py"] } } },
    { ...t, context: { ...t.context, repository: "x/y" } }, { ...t, context: { ...t.context, branch: "dev" } }, { ...t, project: "other" }]) {
    assert.equal(viewChanged(shown, later), true, JSON.stringify(later))
    assert.match(releaseBlock({ ...ok, changed: viewChanged(shown, later) })!, /changed since it was shown/)
  }
  assert.equal(viewChanged(shown, { ...t }), false)
  assert.equal(viewChanged(shown, null), false)
  // The digest is of the shown view, whatever was read since.
  assert.equal(await viewDigest(shown), await viewDigest(taskView({ ...t })))
})

test("an ACTIVE grant is approved only until its reported end, and only with a current production confirmation", () => {
  const at = "2026-11-17T12:00:00Z", t0 = Date.parse(at)
  const row = (expires_at: string | null, production_open = "CURRENT") => ({ ...H, delivery: "DELIVERED", freshness: "FRESH" as const,
    snapshot: { generated_at: at, production_open, authorization: { status: "ACTIVE", expires_at } } })
  assert.deepEqual(approvalState(row("2026-11-17T12:10:00Z"), t0 + 60_000).coding, ["Approved on Stage C", "success"])
  assert.equal(approvalState(row("2026-11-17T12:00:30Z"), t0 + 60_000).coding[1], "danger")        // past its end
  assert.equal(approvalState(row(null), t0 + 60_000).coding[1], "danger")                          // no end reported
  assert.match(approvalState(row("2026-11-17T12:10:00Z", "STALE"), t0 + 60_000).coding[0], /Production confirmation stale/)
})

test("a closed task is never shown cancelled or safe until Stage C confirmed the withdrawal", () => {
  assert.match(approvalState({ ...H, withdrawal: "PENDING" }).release[0], /withdrawal not confirmed by Stage C/)
  assert.equal(approvalState({ ...H, withdrawal: "PENDING" }).release[1], "danger")
  assert.match(approvalState({ ...H, withdrawal: "CONFIRMED" }).release[0], /withdrawn on Stage C/)
})
