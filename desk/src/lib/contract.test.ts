// The Desk's requests and readings against the API's real answers. desk.contract.json is written and
// checked by tests/test_desk_api.py: it posts `sent` through the real routes and compares `answers` with the live ones.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import { api, refusal, type DeskState, type TaskDetail } from "./api.ts"
import { codeChoice, codeFields, NONE, taskBody } from "./code-task.ts"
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
  const task = checkTaskDetail(as<TaskDetail>("code_task"), "TASK-0002")
  assert.ok(isCodeWrite(task) && canOfferReady(task))
  const shown = grantPreview(task, state.runtime, 30)
  assert.deepEqual([shown.problem, shown.paths], [null, sent.create.code_paths])
  assert.deepEqual(confirmedGrantRequest(shown, grantPreview(task, state.runtime, 30), 30), sent.authorize)
})

test("the host is accepted for the commit the API reports", () => {
  const p = acceptancePreview(as<{ runtime: Parameters<typeof acceptancePreview>[0] }>("stage_c").runtime)
  assert.deepEqual([p.problem, { expected_sha: p.sha }], [null, sent.accept])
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
