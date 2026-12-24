import assert from "node:assert/strict"
import { test } from "node:test"
import type { Run } from "./api.ts"
import type { OneTask } from "./stage-c.ts"
import { acceptBody, cancelBody, closeOffer, grantHolds } from "./close-task.ts"

const run = (status: string) => ({ id: 1, status }) as unknown as Run
const task = (status: string, over: { context?: unknown; error?: string | null; runs?: Run[] } = {}) =>
  ({ status, runs: [], context: null, error: null, ...over })
const code = (stage: string, ...past: string[]) => ({ write: true, improvement: { stage, history: [...past, stage].map(s => ({ stage: s })) } })
const offers = (...a: Parameters<typeof closeOffer>) => { const o = closeOffer(...a); return [o.accept, o.cancel] }

test("a result is accepted in REVIEW only; any open task that is not running can be cancelled", () => {
  assert.deepEqual(offers(task("REVIEW"), false), [true, true])
  for (const s of ["IDEA", "BACKLOG", "READY", "QUEUED", "WAITING_EXTERNAL", "WAITING_APPROVAL", "BLOCKED"]) assert.deepEqual(offers(task(s), false), [false, true], s)
  for (const s of ["IN_PROGRESS", "FAILED", "DONE", "CANCELLED", "SOMETHING_NEW"]) assert.deepEqual(offers(task(s), false), [false, false], s)
})

test("neither while an agent run is open, whatever the status says", () => {
  for (const s of ["REVIEW", "BLOCKED"]) {
    assert.deepEqual(offers(task(s, { runs: [run("FAILED"), run("STARTED")] }), false), [false, false])
    assert.deepEqual(offers(task(s, { runs: [run("FAILED")] }), false), [s === "REVIEW", true])
  }
  assert.match(closeOffer(task("IN_PROGRESS"), false).why!, /run is still open/)
})

test("a code task is never closed over an open pull request or an unsettled merge", () => {
  for (const status of ["REVIEW", "BLOCKED", "READY"]) {
    for (const stage of ["PR_OPEN", "CI", "READY_TO_MERGE", "MERGED", "VERIFYING"])
      assert.deepEqual(offers(task(status, { context: code(stage, "PR_OPEN") }), false), [false, false], `${status} ${stage}`)
    // A CI repair: back at an early stage, its PR still open.
    assert.match(closeOffer(task(status, { context: code("IMPLEMENTING", "PR_OPEN", "CI") }), false).why!, /not recorded yet/)
  }
  for (const error of ["Merge not recorded: merged at CI", "PR_FAILED", "PR_FAILED: read-only x", "STAGE_C_JOB_UNFINISHED: the job directory"])
    assert.deepEqual(offers(task("BLOCKED", { context: code("IMPLEMENTING"), error }), false), [false, false], error)
  assert.match(closeOffer(task("REVIEW", { context: code("ABANDONED", "PR_OPEN") }), true).why!, /not settled/)
  for (const improvement of [{ stage: "IMPLEMENTING", history: [] }, { stage: null, history: [{ stage: "DETECTED" }] }, {}])
    assert.match(closeOffer(task("REVIEW", { context: { improvement } }), false).why!, /cannot be read/)
})

test("a code task whose work is over can be closed: finished is accepted, ended without a merge is cancelled", () => {
  assert.deepEqual(offers(task("REVIEW", { context: code("MEASURED", "PR_OPEN", "MERGED") }), false), [true, false])
  assert.deepEqual(offers(task("REVIEW", { context: code("ABANDONED", "PR_OPEN") }), false), [false, true])
  assert.deepEqual(offers(task("BLOCKED", { context: code("CI", "PR_OPEN"), error: "PR closed without merge; the founder decides" }), false), [false, true])
  assert.deepEqual(offers(task("BLOCKED", { context: code("IMPLEMENTING") }), false), [false, true])           // never published
  assert.deepEqual(offers(task("BACKLOG", { context: { write: true, stage_c: { paths: ["a.py"] } } }), false), [false, true])
})

test("a live or unreadable Stage C authorization holds the task it names", () => {
  const now = Date.parse("2026-12-25T10:00:00Z")
  const one = (over: Partial<OneTask>): OneTask => ({ status: "ACTIVE", source_sha: null, issuer: "founder", task_key: "TASK-0001", expires_at: "2026-12-25T10:30:00Z", ...over })
  assert.equal(grantHolds(null, "TASK-0001", now), null)
  assert.match(grantHolds(one({}), "TASK-0001", now)!, /live Stage C authorization/)
  assert.match(grantHolds(one({ status: "INVALID" }), "TASK-0001", now)!, /live/)       // another commit now; not proven dead
  assert.equal(grantHolds(one({}), "TASK-0002", now), null)
  assert.equal(grantHolds(one({ expires_at: "2026-12-25T09:59:00Z" }), "TASK-0001", now), null)
  for (const status of ["CONSUMED", "EXPIRED", "REVOKED"] as const) assert.equal(grantHolds(one({ status }), "TASK-0001", now), null, status)
  assert.match(grantHolds(undefined, "TASK-0001", now)!, /could not be read/)
  assert.match(grantHolds(one({ task_key: null }), "TASK-0001", now)!, /could not be read/)
})

test("DONE says only what happened, and never sends a reason, result or error", () => {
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
