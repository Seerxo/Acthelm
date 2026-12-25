import assert from "node:assert/strict"
import { test } from "node:test"
import { readFileSync } from "node:fs"
import { api, ApiError, apiText, isStop, outcomeUnknown, refusal } from "./api.ts"

test("Access login HTML and denied API responses cannot be read as company data", async () => {
  const original = globalThis.fetch
  try {
    globalThis.fetch = async () => new Response("<html>Sign in</html>", { headers: { "content-type": "text/html" } })
    await assert.rejects(api("/desk/state"), (error: unknown) => error instanceof ApiError && error.status === 0)
    globalThis.fetch = async () => new Response('{"detail":"founder authentication required"}',
      { status: 401, headers: { "content-type": "application/json" } })
    await assert.rejects(api("/desk/state"), (error: unknown) => error instanceof ApiError && error.status === 401)
  } finally { globalThis.fetch = original }
})

/** The error of one request, answered as over HTTP/2: without a status text. */
async function failed(answer: () => Response, ask: () => Promise<unknown>): Promise<unknown> {
  const original = globalThis.fetch
  globalThis.fetch = async () => answer()
  try { return await ask().then(() => assert.fail("accepted"), e => e) } finally { globalThis.fetch = original }
}
const REVOKE = "/tasks/TASK-0001/merge/revoke", revoke = () => api(REVOKE, {})
const HOST = /run `sudo companyctl stage-c stop` on the host\.$/

test("an error without the API's own reason says that the outcome is unknown, and how to stop on the host", async () => {
  for (const [status, body, type] of [[524, "<html>a timeout occurred</html>", "text/html"], [500, "Internal Server Error", "text/plain"],
    [500, "", "text/plain"], [502, "{}", "application/json"], [500, '{"detail":""}', "application/json"], [500, "null", "application/json"]] as const) {
    const e = await failed(() => new Response(body, { status, headers: { "content-type": type } }), revoke) as ApiError
    assert.equal(e.status, status)
    assert.equal(refusal(e), `The API gave no readable answer (HTTP ${status}). It is not known whether this was done: try again.`)
    assert.equal(e.message, refusal(e))                                                 // what a toast shows
    assert.match(refusal(e, true), HOST)
    assert.ok(outcomeUnknown(e))
  }
  const read = await failed(() => new Response("", { status: 524 }), () => api("/desk/state"))
  assert.equal(refusal(read), "The API gave no readable answer (HTTP 524). Try again.")            // a read does nothing
  assert.match((await failed(() => new Response("", { status: 524 }), () => apiText("/company/brief")) as Error).message, /no readable answer \(HTTP 524\)/)
})

test("a lost connection or an unreadable success is no refusal either; the API's own reason stays as it is", async () => {
  for (const e of [new TypeError("Failed to fetch"), await failed(() => new Response("<html>"), revoke)]) {
    assert.match(refusal(e), /It is not known whether this was done: try again\.$/)
    assert.match(refusal(e, true), HOST)
  }
  const said = await failed(() => new Response('{"detail":"the revocation is not durable yet, try again: disk"}', { status: 503 }), revoke)
  assert.equal(refusal(said, true), "the revocation is not durable yet, try again: disk")
  for (const e of [said, new ApiError(0, "Sign in again, then reload", true)]) assert.equal(outcomeUnknown(e), false)
})

test("a stop is a pause or a withdrawal, never a resume or an authorization", () => {
  for (const [path, body] of [["/control/agents", { paused: true }], [REVOKE, {}], ["/stage-c/standing/revoke", {}]] as const) assert.ok(isStop(path, body), path)
  for (const [path, body] of [["/control/agents", { paused: false }], ["/tasks/TASK-0001/merge", {}], ["/control/agents", undefined]] as const) assert.ok(!isStop(path, body), path)
})

test("a pause that was not completed stays beside its control, until a pause or resume succeeds", () => {
  const src = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8")
  const state = src("../state.tsx"), control = src("../components/controls.tsx")
  assert.match(state, /const why = refusal\(e, isStop\(path, body\)\)\n\s+if \(path === "\/control\/agents"\) setSwitchProblem\(\{ why \}\)/)
  assert.match(state, /if \(path === "\/control\/agents"\) setSwitchProblem\(null\)\n\s+toast\.success/)
  assert.equal(state.match(/setSwitchProblem\(/g)?.length, 2)                             // nothing else puts it away
  assert.match(state, /toast\.error\(outcomeUnknown\(e\) \? why : /)
  assert.match(control, /\{switchProblem && <p role="alert"/)
  assert.match(control, /\{paused && switchProblem && <p/)                                // and before a resume is confirmed
  assert.match(control, /Every unused merge authorization is withdrawn\./)
})
