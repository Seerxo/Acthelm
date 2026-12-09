// Close, Accept host, issue standing grant. Break caught: Close offered on a finished task, a released task closed
// without saying what happens to the handoff, Accept hidden while acceptance is unknown, Issue offered next to a live
// grant, or a standing request carrying an absolute, parent, glob or out-of-range value. `npm test`.
import assert from "node:assert/strict"
import { test } from "node:test"
import { canOfferAcceptance, canOfferClose, canOfferStanding, closeBody, closeNote, standingRequest } from "./founder-actions.ts"
import type { Standing } from "./stage-c.ts"

test("close is offered until the task is finished", () => {
  for (const s of ["IDEA", "BACKLOG", "READY", "IN_PROGRESS", "BLOCKED", "REVIEW", "WAITING_EXTERNAL"]) assert.equal(canOfferClose(s), true, s)
  for (const s of ["DONE", "CANCELLED", "FAILED"]) assert.equal(canOfferClose(s), false, s)
  assert.deepEqual(closeBody("T-1"), { status: "CANCELLED", actor: "founder", reason: "Closed from Founder Desk (T-1)" })
  assert.match(closeNote(true) ?? "", /PENDING.*CONFIRMED/)
  assert.equal(closeNote(false), null)
})

test("accept host is offered unless the API reports a valid acceptance", () => {
  assert.equal(canOfferAcceptance(true), false)
  for (const v of [false, null, undefined]) assert.equal(canOfferAcceptance(v), true)
})

test("issue standing is offered only when no grant is active", () => {
  const g = (status: Standing["status"]) => ({ status } as Standing)
  assert.equal(canOfferStanding(null), true)
  assert.equal(canOfferStanding(undefined), false)       // unknown: never offered as if absent
  assert.equal(canOfferStanding(g("ACTIVE")), false)
  for (const s of ["EXPIRED", "REVOKED", "DAILY_LIMIT", "SHA_MISMATCH"] as const) assert.equal(canOfferStanding(g(s)), true, s)
})

test("a standing request names repository files and bounded limits only", () => {
  assert.deepEqual(standingRequest("app/a.py,\n app/b.py\napp/a.py", 3, 1),
    { ok: true, body: { paths: ["app/a.py", "app/b.py"], days: 3, max_per_day: 1 } })
  for (const p of ["/etc/passwd", "../x", "app/../x", "app/*", "app\\x", "app/", "a b"])
    assert.equal(standingRequest(p, 3, 1).ok, false, p)
  assert.equal(standingRequest("", 3, 1).ok, false)
  assert.equal(standingRequest(Array.from({ length: 21 }, (_, i) => `f${i}`).join(","), 3, 1).ok, false)
  for (const [d, m] of [[0, 1], [8, 1], [3, 0], [3, 4], [2.5, 1]]) assert.equal(standingRequest("app/a.py", d, m).ok, false, `${d}/${m}`)
})
