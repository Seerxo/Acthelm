import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import { afterFailure, afterPause, liveNote, canAuthorize, mainBaseline, mainCall, mainChange, hostLabel, reviewProblem, mergeBody, mergeNeedsYou, nextStep, readyHead, reported, revokeOutcome, type MergeEvidence } from "./merge.ts"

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
  assert.match(nextStep({ executor: "paused", expires_at: "t" }), /not yet seen that agents run again/)     // the API authorizes nothing during a pause
  for (const s of ["enabled", "paused", "cooling", "github_unreadable", "disabled"] as const)
    assert.match(nextStep({ executor: s, expires_at: "t" }), /Pausing agents or an API restart withdraws it earlier\./)
  assert.match(nextStep({ executor: "github_unreadable", expires_at: "t" }), /cannot read GitHub: nothing merges/)
  assert.match(nextStep({ executor: "cooling", expires_at: "t" }), /failed to authenticate/)
  for (const s of ["github_unreadable", "cooling", "disabled"] as const)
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
  const e: MergeEvidence = { host: "enabled", pr: 7, head: H, reviews: [], denial: null, authorized_until: null, calls: [], rejected_elsewhere: [] }
  assert.equal(reviewProblem(e, H), null)
  assert.match(reviewProblem(null, H) ?? "", /could not be read/)
  assert.match(reviewProblem({ ...e, head: "b".repeat(40) }, H) ?? "", /could not be read/)
  for (const d of ["merge_review_missing", "merge_review_rejected", "merge_review_changed", "merge_review_interrupted", "anything_else"])
    assert.notEqual(reviewProblem({ ...e, denial: d }, H), null)
  assert.match(reviewProblem({ ...e, denial: "merge_review_missing", reviews: [{ provider: "claude", verdict: null, why: "NOT_ASKED (the answer of codex under TASK-0001 was lost, so a rejection may be: this change is not reviewed again, under any commit, PR or task. A changed one is)" }] }, H) ?? "", /may have been a rejection/)
  for (const why of ["NOT_ASKED (the same change was rejected under TASK-0001, PR #5)", "NOT_ASKED (this head was rejected under TASK-0001)"])       // merge_review.obtain
    assert.match(reviewProblem({ ...e, denial: "merge_review_missing", reviews: [{ provider: "claude", verdict: null, why }] }, H) ?? "", /^A reviewer rejected this change/)
  assert.match(reviewProblem({ ...e, calls: [{ head: H, state: "NOT_READ_YET" }] }, H) ?? "", /already on record/)
  assert.equal(reviewProblem({ ...e, calls: [{ head: "b".repeat(40), state: "CLOSED" }] }, H), null)
})

test("a missing review says what to do when none will come", () => {
  const e: MergeEvidence = { host: "enabled", pr: 7, head: H, reviews: [], denial: "merge_review_missing", authorized_until: null, calls: [], rejected_elsewhere: [] }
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

test("an authorization this page did not give is shown while it is live", () => {
  const e: MergeEvidence = { host: "enabled", pr: 7, head: H, reviews: [], denial: null, authorized_until: "2030-01-01T00:00:00Z", calls: [], rejected_elsewhere: [] }
  assert.match(reported(e, H, false, false, 0) ?? "", /^A merge of this head is authorized until .+ withdraws it\.$/)
  assert.equal(reported(e, H, true, false, 0), null)                                         // a pause withdraws it
  assert.equal(reported(e, H, false, true, 0), null)                                         // beside a failed action nothing is claimed
  assert.equal(reported(e, H, false, false, Date.parse("2030-01-01T00:00:00Z")), null)      // over
  assert.equal(reported(e, "b".repeat(40), false, false, 0), null)
  assert.equal(reported(e, null, false, false, 0), null)
  for (const none of [undefined, null, { ...e, authorized_until: null }]) assert.equal(reported(none, H, false, false, 0), null)
  const panel = readFileSync(new URL("../pages/merge.tsx", import.meta.url), "utf8")
  assert.match(panel, /\?\? reported\(evidence, head, data\?\.control\.agents_paused === true, error !== null, Date\.now\(\)\)/)
})

test("a note of an authorization ends with a pause, a failed revocation or an unknown outcome", () => {
  const live = { text: "Merge authorized until", head: H, until: "2030-01-01T00:00:00Z", stop: null }, done = { text: "revoked", head: H, until: null }
  assert.equal(liveNote(live, H, 0), live.text)
  assert.equal(afterPause(live, true, null), null)                 // gone, not hidden: a resume does not bring it back
  assert.equal(afterPause(live, false, null), live)
  assert.equal(afterPause(live, false, { why: "the pause is not stored" }), null)       // withdrawn all the same
  assert.equal(afterPause(done, true, null), done)
  for (const unknown of [true, false]) assert.equal(afterFailure(live, "revoke", unknown), null)
  assert.equal(afterFailure(live, "authorize", true), null)
  assert.equal(afterFailure(live, "authorize", false), live)       // refused: the earlier authorization is as it was
  const panel = readFileSync(new URL("../pages/merge.tsx", import.meta.url), "utf8")
  assert.match(panel, /const kept = afterPause\(note, data\?\.control\.agents_paused === true, switchProblem\)\n\s+if \(kept !== note\) setNote\(kept\)\n\s+const said = liveNote\(kept,/)
  assert.match(panel, /until: g\.expires_at, stop: switchProblem \}/)
  assert.match(panel, /setError\(refusal\(e, kind === "revoke"\)\)\n\s+setNote\(n => afterFailure\(n, kind, outcomeUnknown\(e\)\)\)/)
})
