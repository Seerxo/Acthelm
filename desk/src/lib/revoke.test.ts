// R4b review finding 2: the Automation page hid the combined Stage C revoke unless the runtime flag read true, so a live
// one-task grant lost its Desk revoke control whenever the flag was false or not reported. `npm test`.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"

test("the Automation page always offers the combined Stage C revoke", () => {
  const src = readFileSync(new URL("../pages/automation.tsx", import.meta.url), "utf8")
  assert.match(src, /action=\{<RevokeStageC \/>\}/)
  assert.doesNotMatch(src, /\?\s*<RevokeStageC \/>\s*:/)   // never behind a condition
})
