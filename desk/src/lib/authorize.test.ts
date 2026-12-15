// B5 on Stage C: an imported task's authorization names its handoff id, digest and the deployed SHA the founder was
// shown (POST /stage-c/authorization requires all three); a native task's body is unchanged. `npm test`.
import assert from "node:assert/strict"
import { test } from "node:test"
import { authorizeBody, bindingKey, importDenial } from "./stage-c.ts"

const SHA = "c".repeat(40), H = { id: "11111111-1111-4111-8111-111111111111", payload_sha256: "a".repeat(64) }

test("an import's authorization is bound to its handoff and the SHA shown; a native one is unchanged", () => {
  assert.deepEqual(authorizeBody("TASK-0002", 30, null, SHA), { task_key: "TASK-0002", minutes: 30 })
  assert.deepEqual(authorizeBody("TASK-0002", 30, H, SHA),
    { task_key: "TASK-0002", minutes: 30, handoff_id: H.id, payload_sha256: H.payload_sha256, expected_source_sha: SHA })
  for (const [h, sha] of [[{ ...H, id: null }, SHA], [H, null], [H, "abc"]] as const)
    assert.equal(authorizeBody("TASK-0002", 30, h, sha), null)
})

test("the confirm dialog's binding: any change of id, digest, SHA or Stage C's refusal is a different binding", () => {
  const k = bindingKey(H, SHA)
  for (const [h, sha] of [[{ ...H, id: "22222222-2222-4222-8222-222222222222" }, SHA], [{ ...H, payload_sha256: "b".repeat(64) }, SHA],
    [H, "d".repeat(40)], [{ ...H, denial: "stage_c_handoff_withdrawn" }, SHA], [null, SHA]] as const)
    assert.notEqual(bindingKey(h, sha), k)
  assert.equal(bindingKey({ ...H }, SHA), k)
  assert.equal(authorizeBody("TASK-0002", 30, { ...H, denial: "stage_c_handoff_open_stale" }, SHA), null)   // Stage C refuses: nothing sent
  assert.match(importDenial("stage_c_handoff_open_stale")!, /Production confirmation stale/)
  assert.match(importDenial("stage_c_handoff_withdrawn")!, /withdrew/)
})
