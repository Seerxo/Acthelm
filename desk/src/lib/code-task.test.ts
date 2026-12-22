import assert from "node:assert/strict"
import { test } from "node:test"
import { codeChoice, codeFields } from "./code-task.ts"

const files = { "company-os": ["app/goals.py", "tests/test_goals.py"] }

test("a code task is offered only for the one project the backend lists files for", () => {
  assert.deepEqual(codeChoice(files), { project: "company-os", files: files["company-os"] })
  assert.equal(codeChoice(undefined), null)
  assert.equal(codeChoice({}), null)
  assert.equal(codeChoice({ ...files, other: ["a.py"] }), null)
})

test("a code task needs a listed file and checkable success criteria", () => {
  const c = codeChoice(files)
  assert.equal(codeFields(c, [], "the new test passes"), null)
  assert.equal(codeFields(c, ["app/main.py"], "the new test passes"), null)
  assert.equal(codeFields(c, ["app/goals.py"], "  short  "), null)
  assert.deepEqual(codeFields(c, ["tests/test_goals.py"], "the new test passes"), { agent: "developer", project: "company-os",
    business_unit: undefined, goal: undefined, risk_level: "LOW", code_paths: ["tests/test_goals.py"] })
})
