import assert from "node:assert/strict"
import { test } from "node:test"
import { acceptBody, cancelBody, closeOffer } from "./close-task.ts"

const task = (status: string, over: { stage?: string; error?: string; hold?: string; confirm?: string[] } = {}) =>
  ({ status, context: over.stage ? { write: true, improvement: { stage: over.stage } } : null, error: over.error ?? null,
    close_check: { hold: over.hold ?? null, confirm: over.confirm ?? [] } })
const offers = (t: Parameters<typeof closeOffer>[0]) => { const o = closeOffer(t); return [o.accept, o.cancel] }

test("a result is accepted in REVIEW only; any open task can be cancelled", () => {
  assert.deepEqual(offers(task("REVIEW")), [true, true])
  for (const s of ["IDEA", "BACKLOG", "READY", "QUEUED", "WAITING_EXTERNAL", "WAITING_APPROVAL", "IN_PROGRESS", "BLOCKED"]) assert.deepEqual(offers(task(s)), [false, true], s)
  for (const s of ["FAILED", "DONE", "CANCELLED", "SOMETHING_NEW"]) assert.deepEqual(offers(task(s)), [false, false], s)
})

test("a film made outside the worker is accepted once it is ready, never before or while it is stopped", () => {
  const film = (status: string, film_state?: string) => ({ ...task(status), context: { film_state } })
  assert.deepEqual(offers(film("IN_PROGRESS", "ready")), [true, true])
  for (const s of ["started", "finished", "waiting", "error", undefined]) assert.deepEqual(offers(film("IN_PROGRESS", s)), [false, true], s)
  assert.deepEqual(offers(film("REVIEW", "ready")), [true, true])
  for (const s of ["started", "finished", "waiting", "error", "stopped"]) assert.deepEqual(offers(film("REVIEW", s)), [false, true], s)
  assert.deepEqual(offers(film("READY", "ready")), [true, true])       // a person lifted a block: no further report comes
  assert.deepEqual(offers(film("READY", "stopped")), [false, true])
  for (const s of ["BLOCKED", "WAITING_EXTERNAL", "WAITING_APPROVAL"]) assert.deepEqual(offers(film(s, "ready")), [false, true], s)   // a hold stays a hold
  assert.deepEqual(offers(film("DONE", "ready")), [false, false])
})

test("the API's hold is final and shown in its words; an API that says nothing offers nothing", () => {
  for (const status of ["REVIEW", "BLOCKED", "READY"]) for (const stage of [undefined, "MEASURED", "ABANDONED"]) {
    assert.deepEqual(closeOffer(task(status, { stage, hold: "an agent run for it is still open", confirm: ["x"] })),
      { accept: false, cancel: false, why: "An agent run for it is still open.", confirm: [] })
    assert.match(closeOffer({ ...task(status, { stage }), close_check: undefined }).why!, /does not say/)
  }
  assert.equal(closeOffer(task("DONE", { hold: "x" })).why, null)
})

test("merged code can be accepted also when it stopped; finished code is not cancelled; the rest is cancelled", () => {
  for (const status of ["REVIEW", "BLOCKED"]) {
    assert.deepEqual(offers(task(status, { stage: "MEASURED" })), [true, false])
    for (const stage of ["MERGED", "VERIFYING"]) assert.deepEqual(offers(task(status, { stage })), [true, true])
    assert.deepEqual(offers(task(status, { stage: "CI", error: "Merge not recorded: merged at CI" })), [true, true])
    assert.deepEqual(offers(task(status, { stage: "ABANDONED" })), [false, true])
  }
  for (const stage of ["MEASURED", "IMPLEMENTING"]) assert.deepEqual(offers(task("READY", { stage })), [false, true])   // never neither
})

test("what is unsettled is named word for word in the request, and needs a note", () => {
  const confirm = ["Run 3 has not reported its end.", "The last recorded error: x"]
  assert.deepEqual(closeOffer(task("REVIEW", { confirm })).confirm, confirm)
  assert.equal(acceptBody({ result: "Report" }, " ", confirm), null)
  const text = "The founder accepted the recorded result in the Desk. Note: checked"
  assert.deepEqual(acceptBody({ result: "Report" }, " checked ", confirm), { status: "DONE", actor: "founder", evidence: text, reason: text, acknowledged: confirm })
  assert.equal(cancelBody(" ", confirm), null)
  assert.deepEqual(cancelBody("obsolete", confirm), { status: "CANCELLED", actor: "founder", reason: "obsolete", acknowledged: confirm })
})

test("DONE says only what happened, and never sends a result or error", () => {
  assert.deepEqual(acceptBody({ result: "Report" }, " "), { status: "DONE", actor: "founder", evidence: "The founder accepted the recorded result in the Desk." })
  assert.equal(acceptBody({ result: "Report" }, " good ")!.evidence, "The founder accepted the recorded result in the Desk. Note: good")
  for (const result of [null, "  "]) {
    assert.equal(acceptBody({ result }, "  "), null)
    assert.deepEqual(acceptBody({ result }, " Done by hand "), { status: "DONE", actor: "founder", evidence: "Done by hand" })
  }
})

test("cancelling needs a reason and sends nothing else", () => {
  assert.equal(cancelBody("  "), null)
  assert.deepEqual(cancelBody(" Obsolete "), { status: "CANCELLED", actor: "founder", reason: "Obsolete" })
})
