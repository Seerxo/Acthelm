import assert from "node:assert/strict"
import { test } from "node:test"
import { canAuthorize, mergeBody, nextStep, readyHead, revokeOutcome } from "./merge.ts"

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

test("the request names the head twice", () => assert.deepEqual(mergeBody(H, H), { head_sha: H, typed_head: H, minutes: 15 }))

test("the next step says whether a merge executor exists", () => {
  assert.match(nextStep({ executor: "enabled", expires_at: "t" }), /merge host merges it/)
  assert.match(nextStep({ executor: "disabled", expires_at: "t" }), /merge the PR yourself/)
})

test("a revocation reports what happened to a merge already started, never assumes it", () => {
  assert.match(revokeOutcome({ revoked: true, attempt: null }), /before any merge started/)
  assert.match(revokeOutcome({ revoked: true, attempt: "IN_FLIGHT" }), /not settled yet/)
  assert.match(revokeOutcome({ revoked: true, attempt: "UNRESOLVED" }), /not settled yet/)
  assert.match(revokeOutcome({ revoked: true, attempt: "MERGED" }), /already completed/)
  assert.match(revokeOutcome({ revoked: true, attempt: "NOT_MERGED" }), /was not made/)
  assert.match(revokeOutcome({ revoked: false, attempt: null }), /Nothing to revoke/)
})
