// R4b review: a read that failed (403 included) or belongs to another task key must leave nothing of the earlier read
// on screen. The pages are React; these source checks pin the three clearing points. `npm test`.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"

const src = (p: string) => readFileSync(new URL(`../pages/${p}.tsx`, import.meta.url), "utf8")

test("the Handoffs reads clear their value on a key change and on any failed read", () => {
  const s = src("handoffs")
  assert.match(s, /const value = held !== null && held\.path === path \? held\.value : null/)
  assert.match(s, /const kind = loadError\(e\)\n\s+setHeld\(null\)/)
  assert.doesNotMatch(s, /showing the last read/)
})

test("the Send to Stage C page clears the list and the open task on a failed read", () => {
  const s = src("handoff")
  assert.match(s, /\.catch\(e => \{ setList\(null\); setFounder\(/)
  assert.match(s, /e => \{ if \(keyRef\.current === k\) setTask\(null\); throw e \}/)
})

test("the confirm dialog sends the binding frozen when it opened and closes when the live one changes", () => {
  const s = readFileSync(new URL("../components/controls.tsx", import.meta.url), "utf8")
  assert.match(s, /frozen\.key !== liveKey/)
  assert.match(s, /const handoff = frozen \? frozen\.handoff : liveHandoff, sha = frozen \? frozen\.sha : liveSha/)
  assert.match(s, /open=\{frozen !== null\}/)
})
