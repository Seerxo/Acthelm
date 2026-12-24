import assert from "node:assert/strict"
import { test } from "node:test"
import { canAuthorize, mainBaseline, mainCall, mainChange, hostLabel, reviewProblem, mergeBody, mergeNeedsYou, nextStep, readyHead, revokeOutcome, type MergeEvidence } from "./merge.ts"

const H = "a".repeat(40)
const ctx = (stage: string, commit: unknown = H) => ({ improvement: { stage, history: [
  { stage: "PR_OPEN", evidence: { commit: "b".repeat(40) } }, { stage: "READY_TO_MERGE", evidence: { commit } }] } })

test("the head comes from the READY_TO_MERGE evidence only", () => {
  assert.equal(readyHead(ctx("READY_TO_MERGE")), H)
  for (const bad of [ctx("CI"), ctx("MERGED"), ctx("READY_TO_MERGE", "short"), ctx("READY_TO_MERGE", 5), null, {}, { improvement: { stage: "READY_TO_MERGE" } }])
    assert.equal(readyHead(bad), null)
})

test("authorize needs the exact head typed", () => {
  assert.equal(canAuthorize(H, H), true)
  assert.equal(canAuthorize(H, ` ${H} `), true)
  assert.equal(canAuthorize(H, H.slice(0, 39)), false)
  assert.equal(canAuthorize(null, H), false)
})

test("the revoke stays reachable for an unsettled merge of an abandoned task", () => {
  const need = (key: string, evidence: string) => ({ evidence, target: { page: "tasks", key } })
  assert.equal(mergeNeedsYou([need("TASK-1", "merge_token"), need("TASK-1", "merge_outcome")], "TASK-1"), true)
  for (const n of [undefined, [], [null], [need("TASK-2", "merge_outcome")], [need("TASK-1", "merge_token")]])
    assert.equal(mergeNeedsYou(n, "TASK-1"), false)
})

test("the request names the head twice", () => assert.deepEqual(mergeBody(H, H), { head_sha: H, typed_head: H, minutes: 15 }))

test("the next step says whether a merge executor exists", () => {
  assert.match(nextStep({ executor: "enabled", expires_at: "t" }), /merge host tries it/)
  assert.match(nextStep({ executor: "disabled", expires_at: "t" }), /merge the PR yourself/)
  // Never promises a merge the host will not make.
  assert.match(nextStep({ executor: "paused", expires_at: "t" }), /agents are paused: nothing merges/)
  assert.match(nextStep({ executor: "github_unreadable", expires_at: "t" }), /cannot read GitHub: nothing merges/)
  assert.match(nextStep({ executor: "cooling", expires_at: "t" }), /failed to authenticate/)
  for (const s of ["paused", "github_unreadable", "cooling", "disabled"] as const)
    assert.doesNotMatch(nextStep({ executor: s, expires_at: "t" }), /usually within a minute/)
})

test("a revocation reports what happened to a merge already started, never assumes it", () => {
  assert.match(revokeOutcome({ revoked: true, attempt: null }), /before any merge started/)
  // A spent grant: a call not yet made will not be made; one made is settled from GitHub. Never "it merged" or "it didn't".
  for (const a of ["IN_FLIGHT", "UNRESOLVED"]) {
    assert.match(revokeOutcome({ revoked: true, attempt: a }), /not yet made will not be made/)
    assert.match(revokeOutcome({ revoked: true, attempt: a }), /settled from GitHub/)
    assert.match(revokeOutcome({ revoked: false, attempt: a }), /settled from GitHub/)
  }
  assert.match(revokeOutcome({ revoked: true, attempt: "RETIRED" }), /abandoned and accepts no new merge authorization/)
  assert.match(revokeOutcome({ revoked: true, attempt: "MERGED_UNRECORDED" }), /Handed to your merge review/)
  assert.match(revokeOutcome({ revoked: true, attempt: "MERGED" }), /already completed/)
  assert.match(revokeOutcome({ revoked: true, attempt: "NOT_MERGED" }), /was not made/)
  assert.match(revokeOutcome({ revoked: false, attempt: null }), /Nothing to revoke/)
  // Revoked, but the API could not read the attempt (or names a state this Desk does not know): neither "not started" nor "not made".
  for (const attempt of ["UNKNOWN", "NEW_STATE"]) {
    assert.match(revokeOutcome({ revoked: true, attempt }), /^Merge authorization revoked\. Whether a merge had already started could not be read/)
    assert.match(revokeOutcome({ revoked: false, attempt }), /^No live merge authorization was found\. Whether a merge had already started could not be read/)
  }
})

test("a merge is offered only with the merge host's reviews of this very head", () => {
  const e: MergeEvidence = { host: "enabled", pr: 7, head: H, reviews: [], denial: null, calls: [], rejected_elsewhere: [] }
  assert.equal(reviewProblem(e, H), null)
  assert.match(reviewProblem(null, H) ?? "", /could not be read/)
  assert.match(reviewProblem({ ...e, head: "b".repeat(40) }, H) ?? "", /could not be read/)
  for (const d of ["merge_review_missing", "merge_review_rejected", "merge_review_changed", "merge_review_interrupted", "anything_else"])
    assert.notEqual(reviewProblem({ ...e, denial: d }, H), null)
  assert.match(reviewProblem({ ...e, denial: "merge_review_missing", reviews: [{ provider: "claude", verdict: null, why: "NOT_ASKED (the answer of codex under TASK-0001 was lost, so a rejection may be: this commit is not reviewed again.)" }] }, H) ?? "", /may have been a rejection/)
  assert.match(reviewProblem({ ...e, calls: [{ head: H, state: "NOT_READ_YET" }] }, H) ?? "", /already on record/)
  assert.equal(reviewProblem({ ...e, calls: [{ head: "b".repeat(40), state: "CLOSED" }] }, H), null)
})

test("a missing review says what to do when none will come", () => {
  const e: MergeEvidence = { host: "enabled", pr: 7, head: H, reviews: [], denial: "merge_review_missing", calls: [], rejected_elsewhere: [] }
  assert.match(reviewProblem(e, H) ?? "", /^Waiting/)
  assert.match(reviewProblem({ ...e, host: "disabled" }, H) ?? "", /enable it, or merge the PR yourself/)
  assert.match(reviewProblem({ ...e, host: "paused" }, H) ?? "", /resumed/)
  assert.match(reviewProblem({ ...e, reviews: [{ provider: "codex", verdict: null, why: "UNREVIEWABLE (too large)" }] }, H) ?? "", /new task/)
})

test("only a main change can be acknowledged", () => {
  assert.deepEqual(mainChange(`main_change ${H} 5`), { commit: H, found: 5 })
  for (const x of ["main_watch", "main_change 0123456789ab 5", `main_change ${H}`, null, 5]) assert.equal(mainChange(x), null)
})

test("a new baseline names both exact commits", () => {
  const c = "c".repeat(40)
  assert.deepEqual(mainBaseline(`main_baseline ${c} ${H} 7`), { checked: c, head: H, found: 7 })
  for (const x of ["main_watch", `main_change ${H}`, `main_baseline ${c} ${H}`, `main_baseline None ${H} 7`, null])
    assert.equal(mainBaseline(x), null)
})

test("a merge call outcome names its PR, exact head and outcome", () => {
  for (const outcome of ["closed", "other_base", "late"] as const) assert.deepEqual(mainCall(`main_call 7 ${H} ${outcome} 5`), { pr: 7, head: H, outcome, found: 5 })
  for (const x of ["main_watch", `main_call 7 ${H} closed`, `main_call 0 ${H} closed 5`, `main_call 7 ${H.slice(0, 12)} closed 5`, `main_call 7 ${H} merged 5`, null])
    assert.equal(mainCall(x), null)
})

test("the merge host line never calls a stopped or unproven host ready", () => {
  const h = { state: "disabled", running: true, github_read: "ok" } as const
  assert.equal(hostLabel(h), "Running, disabled; reads GitHub")                 // what the setup check waits for
  assert.equal(hostLabel({ ...h, running: false }), "No heartbeat: not running, or busy for more than 3 minutes")
  assert.match(hostLabel({ ...h, github_read: "failed" }), /cannot read GitHub/)
  assert.match(hostLabel({ ...h, state: "enabled", github_read: null }), /not read yet/)
  assert.equal(hostLabel({ state: "UNKNOWN", running: null, github_read: null }), "Not reported")
})
