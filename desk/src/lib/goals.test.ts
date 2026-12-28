import { test } from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import type { Goal, Unit } from "./api.ts"
import { blocked, effect, goalBody, goalForm, NO_SERIES, readAs, readNumber, seriesOptions, standing, unclear, warnings } from "./goals.ts"

const goal = (over: Partial<Goal> = {}): Goal => ({ id: 5, title: "Grow MRR", description: null, metric: "Polar MRR (USD)", baseline: "39.98", target: "200",
  deadline: "2026-12-31T23:59:59+00:00", priority: "P1", status: "ACTIVE", project: "seerxo-api", issues: [], open_tasks: 1,
  selector: { subject: "seerxo", metric: "mrr", window: "", source: "polar-api" }, baseline_value: 39.98, target_value: 200,
  latest: { value: 19.99, unit: "USD", source: "polar-api", observed_at: "2026-12-27T21:17:07+00:00" }, freshness: "VERIFIED", progress: -0.1249, ...over })
const unmeasured = goal({ id: 2, selector: null, baseline: "0 backups exist", target: "5 targets green", deadline: null, latest: null, progress: null, issues: ["SELECTOR_INVALID"] })
const reading = (subject: string, metric: string, window = "") => ({ subject, metric, window, value: 86, unit: null, source: "youtube-data-api", observed_at: "x", freshness: "VERIFIED" })
const units = [{ key: "youtube", name: "Axiom Tales", metrics: [reading("youtube:channel", "videos"), reading("youtube:AbC", "views", "7d")] }] as unknown as Unit[]

test("an edit sends only what changed, and nothing when nothing did", () => {
  for (const g of [goal(), unmeasured]) {
    assert.equal(goalBody(goalForm(g), g), null)
    assert.equal(goalBody(goalForm(g), g, "only a reason"), null)
    assert.deepEqual(goalBody({ ...goalForm(g), priority: "P3" }, g, " later "), { priority: "P3", reason: "later" })
  }
  assert.deepEqual(goalBody({ ...goalForm(goal()), deadline: "2027-03-31" }, goal()), { deadline: "2027-03-31T23:59:59+00:00" })
  assert.deepEqual(goalBody({ ...goalForm(goal()), deadline: "", baseline: " " }, goal()), { baseline: null, deadline: null })
  assert.deepEqual(goalBody({ ...goalForm(goal()), status: "ACHIEVED" }, goal()), { status: "ACHIEVED" })
})

test("the stored end of day keeps its date in every time zone", () => {
  const zone = process.env.TZ
  try {
    for (const tz of ["Europe/Istanbul", "America/Los_Angeles", "UTC"]) { process.env.TZ = tz; assert.equal(goalForm(goal()).deadline, "2026-12-31", tz) }
  } finally { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone }
})

test("a new goal is sent whole, with the measured series fixed to its source", () => {
  const [[key]] = seriesOptions(units)
  const f = { ...goalForm(null), title: "Three videos a week", metric: "Videos on the channel", baseline: "86", target: "99", series: key, status: "ACTIVE", project: "youtube-auto" }
  assert.deepEqual(goalBody(f, null), { title: "Three videos a week", description: null, metric: "Videos on the channel", baseline: "86", target: "99", deadline: null,
    priority: "P2", status: "ACTIVE", project: "youtube-auto", selector: { subject: "youtube:channel", metric: "videos", window: "", source: "youtube-data-api" } })
})

test("single videos are not offered, and the goal's own series stays listed when nothing reports it", () => {
  assert.equal(seriesOptions(units).length, 1)
  const own = goalForm(goal()).series
  assert.ok(seriesOptions(units, own).some(([k]) => k === own))
  assert.ok(seriesOptions([], goalForm(goal({ selector: { subject: "a", metric: "b" } })).series)[0][1].includes("source not fixed"))
})

// The same table as tests/test_goals.py test_the_api_and_the_form_read_a_number_alike: the form promises what the API reads.
test("a number is read as the API reads it", () => {
  const rows = JSON.parse(readFileSync(new URL("./goal-numbers.json", import.meta.url), "utf8")) as { text: string; number: number | null; unclear: boolean }[]
  assert.ok(rows.length > 30)
  for (const r of rows) assert.deepEqual([readNumber(r.text), unclear(r.text)], [r.number, r.unclear], JSON.stringify(r.text))
})

test("a comma that groups no thousands is refused when it is entered; a stored one keeps its reading and is named", () => {
  for (const text of ["39,98", "1,2345", "12,40,000", "1.234,5"]) assert.equal(unclear(text), true, text)
  for (const text of ["12,400", "1,234,567.5", "39.98", "a, b", ""]) assert.equal(unclear(text), false, text)
  const typed = { ...goalForm(goal()), target: "39,98" }
  assert.match(blocked(typed, goal()) ?? "", /The target “39,98” is unclear/)
  assert.equal(goalBody(typed, goal()), null)
  const old = goal({ target: "39,98" }), edited = { ...goalForm(old), title: "Another title" }
  assert.equal(blocked(edited, old), null)
  assert.deepEqual(goalBody(edited, old), { title: "Another title" })
  assert.deepEqual(warnings(goalForm(old)), [])                         // it is evaluated: the form must not call it broken
  assert.equal(readAs("39,98", old.target), "Read as 3998")
  assert.equal(readAs("39,98", "200"), "")                              // the API refuses it, so it is read as nothing
  assert.equal(readAs("12,400", null), "Read as 12400")
  assert.match(warnings({ ...goalForm(goal()), target: "39.98" })[0], /the same/)
  assert.deepEqual(warnings(goalForm(unmeasured)), [])                   // words are fine for a goal nothing measures
})

test("the number that is sent is the text the form judged", () => {
  const send = (target: string) => goalBody({ ...goalForm(goal()), target }, goal())
  assert.deepEqual(send(" 250 "), { target: "250" })
  assert.deepEqual(send("\u0085250\x1c"), { target: "250" })
  assert.deepEqual(send("\ufeff250"), { target: "\ufeff250" })              // unreadable for both: the form warns, the API keeps it as typed
  assert.match(warnings({ ...goalForm(goal()), target: "\ufeff250" })[0], /cannot be read/)
  assert.equal(send("\x1c"), null)                                          // empty for the API
  assert.equal(send(" 200 "), null)
})

test("a goal opened from a unit's page belongs to that unit", () => {
  const one = [{ key: "youtube-auto", name: "x" }], two = [...one, { key: "axiom", name: "y" }]
  assert.equal(goalForm(null, one).project, "youtube-auto")
  const f = { ...goalForm(null, two), title: "abc", metric: "ab", target: "1" }
  assert.match(blocked(f, null, two)!, /Choose the project/)
  assert.equal(goalBody(f, null, "", two), null)
  assert.equal(goalBody({ ...f, project: "axiom" }, null, "", two)?.project, "axiom")
  assert.equal(blocked(f, null), null)                                   // the Portfolio page: a goal may have no project
})

test("apart from the unit's project, only what the API refuses is blocked", () => {
  assert.equal(blocked({ ...goalForm(unmeasured), title: "New title" }, unmeasured), null)     // already active: other edits stay possible
  assert.match(blocked({ ...goalForm(goal()), series: NO_SERIES }, goal())!, /needs something that measures it/)
  assert.match(blocked({ ...goalForm(null), title: "abc", metric: "ab", target: "1", status: "ACTIVE" }, null)!, /needs something/)
  for (const bad of [{ title: " a " }, { metric: "" }, { target: " " }]) assert.ok(blocked({ ...goalForm(goal()), ...bad }, goal()))
})

test("the form says what a status does, and the list why a goal has no number", () => {
  assert.match(effect({ ...goalForm(goal()), status: "ABANDONED" }, 2), /2 unfinished tasks stay open/)
  assert.match(effect({ ...goalForm(goal()), status: "PROPOSED" }, 1), /unfinished task stays open/)
  assert.doesNotMatch(effect({ ...goalForm(goal()), status: "ABANDONED" }, 0), /unfinished/)
  assert.match(effect(goalForm(unmeasured), 0), /cannot check it/)
  assert.equal(standing(unmeasured), "Not measured")
  assert.match(standing(goal()), /Now 19.99 USD · -12% of the way/)
  assert.match(standing(goal({ progress: 0.996 })), / 99% of the way/)
  assert.match(standing(goal({ progress: 1 })), / 100% of the way/)
  assert.match(standing(goal({ issues: ["TARGET_INVALID"] })), /Cannot be evaluated/)
  assert.equal(standing(goal({ latest: null, progress: null, freshness: "UNAVAILABLE" })), "No verified reading")
})
