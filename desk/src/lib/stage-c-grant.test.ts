import assert from "node:assert/strict"
import { test } from "node:test"
import { acceptancePreview, grantPreview } from "./stage-c-grant.ts"

const S = "a".repeat(40), T = "b".repeat(40)
const NOW = Date.parse("2026-12-21T12:00:00Z")
const rt = (api: string | null, worker: string | null) => ({ api: { git_sha: api }, worker: { git_sha: worker } })
const task = (paths: unknown) => ({ key: "TASK-12", context: { write: true, stage_c: { paths } } })

test("a grant preview shows the exact deployed commit, the files and the expiry", () => {
  const p = grantPreview(task(["app/goals.py", "tests/test_goals.py"]), rt(S, S), 30, NOW)
  assert.deepEqual(p, { taskKey: "TASK-12", sha: S, paths: ["app/goals.py", "tests/test_goals.py"],
    expiresAt: "2026-12-21T12:30:00.000Z", problem: null })
})

test("nothing unknown can be granted", () => {
  for (const [r, why] of [[rt(S, T), /do not run the same commit/], [rt(null, S), /deployed commit unknown/],
                          [rt("xyz", "xyz"), /deployed commit unknown/]] as const)
    assert.match(grantPreview(task(["app/goals.py"]), r, 30, NOW).problem ?? "", why)
  for (const paths of [undefined, [], "app/goals.py", [1], ["app/goals.py", "app/goals.py"]])
    assert.match(grantPreview(task(paths), rt(S, S), 30, NOW).problem ?? "", /files/)
  assert.match(grantPreview(task(["app/goals.py"]), rt(S, S), 61, NOW).problem ?? "", /1–60/)
  assert.match(grantPreview({ key: "nope", context: null }, rt(S, S), 30, NOW).problem ?? "", /task key/)
})

test("host acceptance is offered only for one agreed deployed commit not yet accepted", () => {
  assert.deepEqual(acceptancePreview({ api_sha: S, worker_sha: S, acceptance: { valid: false, source_sha: T } }),
    { sha: S, problem: null })
  assert.equal(acceptancePreview({ api_sha: S, worker_sha: S, acceptance: { valid: true, source_sha: S } }).problem, "already accepted")
  assert.match(acceptancePreview({ api_sha: S, worker_sha: T, acceptance: { valid: null, source_sha: null } }).problem ?? "", /same commit/)
  assert.match(acceptancePreview({ api_sha: null, worker_sha: null, acceptance: { valid: null, source_sha: null } }).problem ?? "", /unknown/)
})
