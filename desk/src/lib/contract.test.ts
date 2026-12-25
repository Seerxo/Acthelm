// The Desk's requests and readings against the API's real answers. desk.contract.json is written and
// checked by tests/test_desk_api.py: it posts `sent` through the real routes and compares `answers` with the live ones.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import { api, refusal, type DeskState, type TaskDetail } from "./api.ts"
import { codeChoice, codeFields, NONE, taskBody } from "./code-task.ts"
import { when } from "./format.ts"
import { elsewhere, liveNote, mainBaseline, mainChange, mainCall, mergeBody, mergeIntro, nextStep, readyHead, reviewProblem, revokeOutcome, revokeTitle,
  type MergeEvidence, type MergeGrant } from "./merge.ts"
import { canOfferReady, isCodeWrite } from "./ready.ts"
import { acceptancePreview, confirmedGrantRequest, grantPreview } from "./stage-c-grant.ts"
import { checkTaskDetail } from "./validate.ts"

const { sent, answers } = JSON.parse(readFileSync(new URL("./desk.contract.json", import.meta.url), "utf8")) as {
  sent: Record<string, Record<string, unknown>>; answers: Record<string, unknown> }
const as = <T>(name: string) => answers[name] as T
const posted = (body: unknown) => JSON.parse(JSON.stringify(body))            // what fetch sends: undefined is dropped
const state = as<DeskState>("state")

const typed = { title: "Hidden title", text: sent.create.text as string, objective: "Hidden objective", success: sent.create.success_criteria as string,
  unit: "hidden", project: "hidden", goal: "7", agent: "ceo", priority: "P0", risk: "HIGH" }

test("a code task sends the files and nothing that the form no longer shows", () => {
  const code = codeFields(codeChoice(state.catalog?.code_files), sent.create.code_paths as string[], typed.success)
  assert.notEqual(code, null)
  assert.deepEqual(posted(taskBody(typed, code)), sent.create)
  const ordinary = posted(taskBody({ ...typed, unit: NONE, project: NONE, goal: NONE, success: "" }, null))
  assert.deepEqual(ordinary, { text: typed.text, title: "Hidden title", objective: "Hidden objective", agent: "ceo", priority: "P0", risk_level: "HIGH" })
})

test("the founder can authorize the code task the API returns, for exactly its files", () => {
  const task = checkTaskDetail(as<TaskDetail>("code_task"), "TASK-0003")
  assert.ok(isCodeWrite(task) && canOfferReady(task))
  const shown = grantPreview(task, state.runtime, 30)
  assert.deepEqual([shown.problem, shown.paths], [null, sent.create.code_paths])
  assert.deepEqual(confirmedGrantRequest(shown, grantPreview(task, state.runtime, 30), 30), sent.authorize)
})

test("the host is accepted for the commit the API reports", () => {
  const p = acceptancePreview(as<{ runtime: Parameters<typeof acceptancePreview>[0] }>("stage_c").runtime)
  assert.deepEqual([p.problem, { expected_sha: p.sha }], [null, sent.accept])
})

test("a merge is authorized for the head of the API's task, and what follows is said as it is", () => {
  const head = readyHead(as<TaskDetail>("merge_task").context)
  assert.equal(reviewProblem(as<MergeEvidence>("merge"), head), null)
  assert.match(reviewProblem(undefined, head) ?? "", /^Reading/)
  assert.deepEqual(mergeBody(head!, ` ${head} `), sent.merge)
  const g = as<MergeGrant>("granted")
  assert.equal(g.executor, "disabled")
  // "disabled" is a host that is not enabled or whose heartbeat stopped: neither alone may be claimed. The time is local.
  assert.ok(nextStep(g).startsWith(`Merge authorized until ${when(g.expires_at)}. Pausing agents or an API restart withdraws it earlier. The merge host is not enabled or not running`))
  assert.doesNotMatch(nextStep(g), /\d{4}-\d\d-\d\dT|no merge host is running/)
})

test("a revocation that found nothing is not reported as a success", () => {
  type Revoked = { revoked: boolean; attempt: string | null }
  assert.deepEqual([as<Revoked>("revoked").revoked, as<Revoked>("nothing_revoked").revoked], [true, false])
  assert.equal(revokeTitle("TASK-0070", as<Revoked>("revoked")), "TASK-0070: merge authorization revoked")
  assert.equal(revokeTitle("TASK-0070", as<Revoked>("nothing_revoked")), "TASK-0070: nothing to revoke")
  assert.match(revokeOutcome(as<Revoked>("nothing_revoked")), /^Nothing to revoke/)
})

test("what an action did is shown for its head and its time only", () => {
  const g = as<MergeGrant>("granted"), before = Date.parse(g.expires_at) - 1000, other = "b".repeat(40)
  const granted = { text: "authorized", head: g.head_sha, until: g.expires_at }, revoked = { text: "revoked", head: g.head_sha, until: null }
  assert.equal(liveNote(granted, g.head_sha, before), "authorized")
  assert.equal(liveNote(granted, g.head_sha, before + 2000), null)          // expired: the form is all that is left
  assert.equal(liveNote(granted, null, before), null)                        // merged: no head is ready any more
  assert.equal(liveNote(granted, other, before), null)
  assert.equal(liveNote(revoked, other, before), null)
  assert.equal(liveNote(revoked, null, before), "revoked")                   // a retired attempt leaves no ready head
  assert.match(mergeIntro(null, true), /earlier merge of this task needs you/)
  for (const [head, unsettled] of [[g.head_sha, false], [null, false]] as const) assert.doesNotMatch(mergeIntro(head, unsettled), /needs you/)
})

test("a rejection recorded elsewhere says whether it counts here", () => {
  const h = "a".repeat(40)
  assert.match(elsewhere({ task: "TASK-1", head: h }, h), /TASK-1: it counts here/)
  assert.match(elsewhere({ task: "TASK-1", head: "b".repeat(40) }, h), /^Head bbbbbbbbbbbb, under TASK-1: it counts here too if the change is the same$/)
  assert.match(elsewhere({ task: "TASK-1", head: "b".repeat(40), pr: 9, same_change: true }, h), /under TASK-1, PR #9: the same change, so it counts/)
  assert.match(elsewhere({ task: "TASK-1", head: "b".repeat(40), same_change: false }, h), /does not count here/)
  assert.equal(elsewhere({ task: "TASK-1", head: h }, null), "Head aaaaaaaaaaaa, under TASK-1")      // no head to compare with
})

test("the main warnings are answered with the exact commits the API named", () => {
  const evidence = (state.needs_you ?? []).map(n => n.evidence)
  assert.deepEqual(evidence.map(mainChange).filter(Boolean), [sent.acknowledge])
  assert.deepEqual(evidence.map(mainBaseline).filter(Boolean), [sent.baseline])
  assert.deepEqual(evidence.map(mainCall).filter(Boolean), [sent.call])
})

test("a refused duplicate names the active task, at creation and at READY", async () => {
  const real = globalThis.fetch
  try {
    for (const name of ["not_created", "not_ready"]) {
      globalThis.fetch = async () => new Response(JSON.stringify(answers[name]), { status: 409, headers: { "content-type": "application/json" } })
      const why = await api("/x", {}).then(() => "accepted", refusal)
      assert.match(why, /TASK-\d{4}, which is still active; wait until it ends, or close its pull request and try again in a few minutes \(agents must be running\)$/)
      assert.doesNotMatch(why, /409|[{}]/)
    }
  } finally { globalThis.fetch = real }
})
