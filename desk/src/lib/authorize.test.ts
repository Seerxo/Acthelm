// B5 on Stage C: an imported task's authorization names its handoff id, digest and the deployed SHA the founder was
// shown (POST /stage-c/authorization requires all three); a native task's body is unchanged. `npm test`.
import assert from "node:assert/strict"
import { test } from "node:test"
import { authorizeBody } from "./stage-c.ts"

const SHA = "c".repeat(40), H = { id: "11111111-1111-4111-8111-111111111111", payload_sha256: "a".repeat(64), activation: "ACTIVATED" }

test("an import's authorization is bound to its handoff and the SHA shown; a native one is unchanged", () => {
  assert.deepEqual(authorizeBody("TASK-0002", 30, null, SHA), { task_key: "TASK-0002", minutes: 30 })
  assert.deepEqual(authorizeBody("TASK-0002", 30, H, SHA),
    { task_key: "TASK-0002", minutes: 30, handoff_id: H.id, payload_sha256: H.payload_sha256, expected_source_sha: SHA })
  for (const [h, sha] of [[{ ...H, activation: "IMPORTED" }, SHA], [H, null], [H, "abc"]] as const)
    assert.equal(authorizeBody("TASK-0002", 30, h, sha), null)
})
