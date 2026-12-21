import assert from "node:assert/strict"
import { test } from "node:test"
import { canAuthorize, mergeBody, mergeNeedsYou, nextStep, readyHead, revokeOutcome } from "./merge.ts"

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
  assert.match(nextStep({ executor: "enabled", expires_at: "t" }), /merge host merges it/)
  assert.match(nextStep({ executor: "disabled", expires_at: "t" }), /merge the PR yourself/)
  // Never promises a merge the host will not make.
  assert.match(nextStep({ executor: "paused", expires_at: "t" }), /agents are paused: nothing merges/)
  assert.match(nextStep({ executor: "github_unreadable", expires_at: "t" }), /cannot read GitHub: nothing merges/)
  assert.match(nextStep({ executor: "cooling", expires_at: "t" }), /failed to authenticate/)
  for (const s of ["paused", "github_unreadable", "cooling", "disabled"] as const)
    assert.doesNotMatch(nextStep({ executor: s, expires_at: "t" }), /merges it within a minute/)
})

test("a revocation reports what happened to a merge already started, never assumes it", () => {
  assert.match(revokeOutcome({ revoked: true, attempt: null }), /before any merge started/)
  // A spent grant: a call not yet made will not be made; one made is settled from GitHub. Never "it merged" or "it didn't".
  for (const a of ["IN_FLIGHT", "UNRESOLVED"]) {
    assert.match(revokeOutcome({ revoked: true, attempt: a }), /not yet made will not be made/)
    assert.match(revokeOutcome({ revoked: true, attempt: a }), /settled from GitHub/)
  }
  assert.match(revokeOutcome({ revoked: true, attempt: "RETIRED" }), /abandoned and accepts no new merge authorization/)
  assert.match(revokeOutcome({ revoked: true, attempt: "MERGED_UNRECORDED" }), /Handed to your merge review/)
  assert.match(revokeOutcome({ revoked: true, attempt: "MERGED" }), /already completed/)
  assert.match(revokeOutcome({ revoked: true, attempt: "NOT_MERGED" }), /was not made/)
  assert.match(revokeOutcome({ revoked: false, attempt: null }), /Nothing to revoke/)
})
