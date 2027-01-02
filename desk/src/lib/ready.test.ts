import assert from "node:assert/strict"
import { test } from "node:test"
import { canOfferReady, readyNote, mayCodeAgain } from "./ready.ts"

const run = (status: string) => ({ id: 1, task: "T", status, provider: "claude", started_at: "x", ended_at: null, error: null, supervisor_verdict: null, supervisor_notes: null })

test("offered only for stopped or not-yet-released work", () => {
  for (const s of ["BACKLOG", "IDEA", "BLOCKED", "FAILED", "WAITING_EXTERNAL"]) assert.equal(canOfferReady({ status: s, runs: [] }), true, s)
  for (const s of ["READY", "IN_PROGRESS", "REVIEW", "DONE", "CANCELLED", "WAITING_APPROVAL"]) assert.equal(canOfferReady({ status: s, runs: [] }), false, s)
})

test("never while an agent run is still open, even if the status says stopped", () => {
  assert.equal(canOfferReady({ status: "BLOCKED", runs: [run("STARTED")] }), false)
  assert.equal(canOfferReady({ status: "BLOCKED", runs: [run("FAILED")] }), true)
  for (const [stage, offered] of [["PR_OPEN", false], ["CI", false], ["READY_TO_MERGE", false], ["MERGED", false], ["VERIFYING", false], ["IMPLEMENTING", true]] as const)
    assert.equal(canOfferReady({ status: "BLOCKED", runs: [], context: { improvement: { stage } } }), offered, stage)
})

test("a task whose PR ended is never offered READY", () => {
  for (const error of ["PR closed without merge; the founder decides", "Merge not recorded: merged at CI, before CI passed"])
    assert.equal(canOfferReady({ status: "BLOCKED", runs: [], error, context: { improvement: { stage: "IMPLEMENTING" } } }), false, error)
})

test("the dialog says when READY will not make the worker run it", () => {
  assert.match(readyNote({ context: { autonomous: true }, retry_count: 3, max_attempts: 3 })!, /All 3 attempts are used/)
  assert.match(readyNote({ context: null })!, /Not opted in/)
  assert.match(readyNote({ context: { film_step: true } })!, /^Film step: the worker tries/)      // it does run there
  assert.match(readyNote({ context: { film_state: "stopped" } })!, /film runner's next report/)
  assert.match(readyNote({ context: { film_state: "ready" } })!, /^This film is finished/)
  assert.match(readyNote({ context: { web_question: "x" } })!, /the worker takes one approved public question/)   // never `autonomous`, yet the worker runs it
  assert.equal(readyNote({ context: { autonomous: true }, retry_count: 1, max_attempts: 3 }), null)
  assert.equal(readyNote({ context: { autonomous: true } }), null)   // older API: no counts, no claim
})

test("a Stage C authorization is offered only while another coding attempt can follow", () => {
  const at = (stage: string | null, status = "REVIEW") => mayCodeAgain({ status, context: { write: true, ...(stage && { improvement: { stage } }) } })
  assert.ok(at(null, "BACKLOG") && at(null, "BLOCKED"))
  assert.ok(at("PR_OPEN") && at("CI"))                       // a CI repair needs a new authorization
  for (const s of ["READY_TO_MERGE", "MERGED", "VERIFYING", "MEASURED", "ABANDONED"]) assert.equal(at(s), false)
  assert.equal(at(null, "DONE"), false)
  assert.equal(mayCodeAgain({ status: "BACKLOG", context: {} }), false)
})
