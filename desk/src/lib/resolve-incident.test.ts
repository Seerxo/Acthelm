import assert from "node:assert/strict"
import { test } from "node:test"
import { resolveBody } from "./resolve-incident.ts"

const CAUSE = "The disk filled up", FIX = "Old renders were removed"

test("nothing is sent without a root cause and a resolution the API accepts", () => {
  assert.equal(resolveBody("", FIX, ""), null)
  assert.equal(resolveBody(CAUSE, "", ""), null)
  assert.equal(resolveBody("  short   ", FIX, ""), null)
  assert.equal(resolveBody(CAUSE, "123456789", ""), null)
  for (const [c, f, l] of [["x".repeat(4001), FIX, ""], [CAUSE, "x".repeat(4001), ""], [CAUSE, FIX, "x".repeat(4001)]]) assert.equal(resolveBody(c, f, l), null)
  assert.notEqual(resolveBody(CAUSE, "x".repeat(4000), ""), null)
  assert.notEqual(resolveBody("1234567890", "1234567890", ""), null)
  assert.equal(resolveBody("😀😀😀😀😀", FIX, ""), null)   // ten UTF-16 units, five characters for the API
})

test("the request is trimmed, names RESOLVED, and leaves an empty lesson out", () => {
  assert.deepEqual(resolveBody(` ${CAUSE} `, ` ${FIX}\n`, "  "),
    { root_cause: CAUSE, resolution: FIX, status: "RESOLVED", resolved_by: "founder" })
  assert.equal(resolveBody(CAUSE, FIX, " Watch the disk ")?.learning, "Watch the disk")
})
