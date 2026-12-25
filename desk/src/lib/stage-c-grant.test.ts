import assert from "node:assert/strict"
import { test } from "node:test"
import { acceptancePreview, codexNote, confirmedGrantRequest, grantPreview, grantRequest, scopeChanged } from "./stage-c-grant.ts"

const S = "a".repeat(40), T = "b".repeat(40)
const rt = (api: string | null, worker: string | null) => ({ api: { git_sha: api }, worker: { git_sha: worker } })
const task = (paths: unknown) => ({ key: "TASK-12", context: { write: true, stage_c: { paths } } })

test("a grant preview shows the exact deployed commit and files, and the request carries exactly those", () => {
  const p = grantPreview(task(["app/goals.py", "tests/test_goals.py"]), rt(S, S), 30)
  assert.deepEqual(p, { taskKey: "TASK-12", sha: S, paths: ["app/goals.py", "tests/test_goals.py"], problem: null })
  assert.deepEqual(grantRequest(p, 30), { task_key: "TASK-12", minutes: 30, expected_sha: S,
    expected_paths: ["app/goals.py", "tests/test_goals.py"] })
  assert.equal(grantRequest(grantPreview(task(["app/goals.py"]), rt(S, T), 30), 30), null)   // nothing unknown is sent
})

test("nothing unknown can be granted", () => {
  for (const [r, why] of [[rt(S, T), /do not run the same commit/], [rt(null, S), /deployed commit unknown/],
                          [rt("xyz", "xyz"), /deployed commit unknown/]] as const)
    assert.match(grantPreview(task(["app/goals.py"]), r, 30).problem ?? "", why)
  for (const paths of [undefined, [], "app/goals.py", [1], ["app/goals.py", "app/goals.py"]])
    assert.match(grantPreview(task(paths), rt(S, S), 30).problem ?? "", /files/)
  assert.match(grantPreview(task(["app/goals.py"]), rt(S, S), 61).problem ?? "", /1–60/)
  assert.match(grantPreview({ key: "nope", context: null }, rt(S, S), 30).problem ?? "", /task key/)
})

test("host acceptance is offered only for one agreed deployed commit not yet accepted", () => {
  assert.deepEqual(acceptancePreview({ api_sha: S, worker_sha: S, acceptance: { valid: false, source_sha: T } }),
    { sha: S, problem: null })
  assert.equal(acceptancePreview({ api_sha: S, worker_sha: S, acceptance: { valid: true, source_sha: S } }).problem, "already accepted")
  assert.match(acceptancePreview({ api_sha: S, worker_sha: T, acceptance: { valid: null, source_sha: null } }).problem ?? "", /same commit/)
  assert.match(acceptancePreview({ api_sha: null, worker_sha: null, acceptance: { valid: null, source_sha: null } }).problem ?? "", /unknown/)
})

test("a confirmation covers only the scope shown when the dialog opened", () => {
  const shown = grantPreview(task(["app/goals.py"]), rt(S, S), 30)
  assert.deepEqual(confirmedGrantRequest(shown, shown, 30)?.expected_paths, ["app/goals.py"])
  const widened = grantPreview(task(["app/goals.py", "app/main.py"]), rt(S, S), 30)
  const redeployed = grantPreview(task(["app/goals.py"]), rt(T, T), 30)
  assert.equal(scopeChanged(shown, widened), true)
  assert.equal(confirmedGrantRequest(shown, widened, 30), null)           // files changed while open: nothing sent
  assert.equal(confirmedGrantRequest(shown, redeployed, 30), null)        // commit changed while open: nothing sent
  assert.equal(confirmedGrantRequest(null, shown, 30), null)              // never shown: nothing sent
  const mine = task(["app/goals.py"]), frozen = grantPreview(mine, rt(S, S), 30)
  ;(mine.context.stage_c.paths as string[]).push("app/main.py")
  assert.deepEqual(frozen.paths, ["app/goals.py"])                        // edited in place: what was shown stays as shown
  assert.equal(confirmedGrantRequest(frozen, grantPreview(mine, rt(S, S), 30), 30), null)
})

test("minutes corrected in the open dialog count, and another task never does", () => {
  const at = (minutes: number, key = "TASK-12") => grantPreview({ ...task(["app/goals.py"]), key }, rt(S, S), minutes)
  assert.equal(confirmedGrantRequest(at(1.5), at(30), 30)?.minutes, 30)
  assert.equal(confirmedGrantRequest(at(30), at(1.5), 1.5), null)
  assert.equal(confirmedGrantRequest(at(30), at(30, "TASK-13"), 30), null)
})

test("an acceptance whose check did not prove Codex says so", () => {
  const rt = (without_codex: boolean | null) => ({ api_sha: S, worker_sha: S, acceptance: { valid: false, source_sha: null, without_codex } })
  assert.match(codexNote(rt(true)) ?? "", /Codex was not proven.*Claude probe stood in/)
  assert.equal(codexNote(rt(false)), null)
  assert.equal(codexNote(rt(null)), null)
})
