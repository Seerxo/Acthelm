import assert from "node:assert/strict"
import { test } from "node:test"
import { awaitingGrant, canRelease, canRequestPlan, parsePlan, parseScope, releaseDigest, releaseView, stateLine } from "./plan.ts"

const sub = (o = {}) => ({ key: "TASK-1", ref: "a", index: 1, title: "t", objective: "o", success_criteria: "s", status: "BACKLOG", paths: ["app/a.py"],
  depends_on: [], blocked_by: [], releasable: true, released: false, ...o })
const body = (o = {}) => ({ schema: "plan.v1", task: "TASK-0", state: "PLANNED", outcome: null, scope: ["app/"], failures: 0, reason: null,
  next_attempt_at: null, autonomous_planning: false, max_subtasks: 8, subtasks: [sub()], ...o })

test("parses a plan.v1 body", () => {
  const p = parsePlan(body())!
  assert.equal(p.subtasks[0].paths[0], "app/a.py")
  assert.equal(p.max_subtasks, 8)
})

test("refuses anything that is not plan.v1 instead of showing an empty plan", () => {
  for (const bad of [null, "x", {}, { ...body(), schema: "plan.v2" }, { ...body(), subtasks: "x" }, { ...body(), subtasks: [{ title: "no key" }] }, { detail: "forbidden" }])
    assert.equal(parsePlan(bad), null)
})

test("unknown optional fields stay null or empty, never invented", () => {
  const p = parsePlan(body({ scope: undefined, reason: 5, subtasks: [{ key: "K", status: "BACKLOG" }] }))!
  assert.equal(p.scope, null)
  assert.equal(p.reason, null)
  assert.deepEqual(p.subtasks[0].paths, [])
  assert.equal(p.subtasks[0].releasable, false)
})

test("scope text is split on lines and commas", () => {
  assert.deepEqual(parseScope("app/\n tests/ ,docs/notes.md\n\n"), ["app/", "tests/", "docs/notes.md"])
  assert.deepEqual(parseScope("  "), [])
})

test("release is offered only when the API says releasable and the subtask is still BACKLOG", () => {
  assert.equal(canRelease(sub()), true)
  assert.equal(canRelease(sub({ releasable: false })), false)
  assert.equal(canRelease(sub({ status: "READY" })), false)
})

test("a plan can be requested only before one exists", () => {
  assert.equal(canRequestPlan({ state: "NONE" }), true)
  for (const s of ["PLANNED", "FAILED", "RETRY"]) assert.equal(canRequestPlan({ state: s }), false)
})

test("state lines say what happens next and never claim success for a refusal", () => {
  const base = { outcome: null, failures: 1, reason: "plan_refused: cycle", autonomous_planning: false }
  assert.match(stateLine({ ...base, state: "REQUESTED" }), /nothing will plan it/)
  assert.match(stateLine({ ...base, state: "REQUESTED", autonomous_planning: true }), /next tick/)
  assert.match(stateLine({ ...base, state: "RETRY" }), /refused \(1 of 3\): plan_refused: cycle/)
  assert.match(stateLine({ ...base, state: "FAILED", failures: 3 }), /A person decides/)
  assert.match(stateLine({ ...base, state: "WAT" }), /Unknown plan state/)
})

test("the release digest equals the API's view_digest (vector computed with app/stage_c_handoff.canonical)", async () => {
  const view = releaseView({ title: "Make the metrics test pass", objective: "tests/test_metrics.py asserts the right value",
    success_criteria: "tests/test_metrics.py passes", project: null, context: { write: true, stage_c: { paths: ["tests/test_metrics.py"] } } })
  assert.equal(await releaseDigest(view), "5a3cb44a85cb7d0d1ff235a34dad1bd2bc8878d51d97d018d8179a7f1f7ee8ed")
})

test("a released subtask waits for the Stage C grant", () => {
  assert.equal(awaitingGrant({ status: "WAITING_EXTERNAL" }), true)
  assert.equal(awaitingGrant({ status: "BACKLOG" }), false)
})
