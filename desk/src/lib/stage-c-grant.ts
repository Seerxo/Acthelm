/** What a Stage C grant or host acceptance from the Desk will bind, shown before the founder confirms. The server
 *  never takes a SHA from the client: it binds the deployed commit itself and refuses if API and worker disagree.
 *  The Desk shows that same commit, and offers nothing while any part is unknown. */
const SHA = /^[0-9a-f]{40}$/
const KEY = /^[A-Z]+-\d{1,6}$/

type Runtime = { api: { git_sha: string | null }; worker: { git_sha: string | null } }
type GrantTask = { key: string; context: unknown }
export type GrantPreview = { taskKey: string; sha: string | null; paths: string[] | null; expiresAt: string | null; problem: string | null }

function deployed(api: string | null | undefined, worker: string | null | undefined): { sha: string | null; problem: string | null } {
  if (!api || !worker || !SHA.test(api) || !SHA.test(worker)) return { sha: null, problem: "deployed commit unknown" }
  if (api !== worker) return { sha: null, problem: "the API and the worker do not run the same commit" }
  return { sha: api, problem: null }
}

/** The files the task may change: context.stage_c.paths as the worker requires them (1–20 distinct strings). */
function scopePaths(context: unknown): string[] | null {
  const sc = (context as { stage_c?: { paths?: unknown } } | null)?.stage_c
  const p = sc?.paths
  if (!Array.isArray(p) || p.length < 1 || p.length > 20 || !p.every(x => typeof x === "string" && x.length > 0)
      || new Set(p).size !== p.length) return null
  return p as string[]
}

export function grantPreview(task: GrantTask, rt: Runtime | null | undefined, minutes: number, now: number): GrantPreview {
  const d = deployed(rt?.api.git_sha, rt?.worker.git_sha)
  const paths = scopePaths(task.context)
  const okMinutes = Number.isInteger(minutes) && minutes >= 1 && minutes <= 60
  const problem = !KEY.test(task.key) ? "invalid task key" : d.problem
    ?? (paths ? null : "the task names no valid files to change")
    ?? (okMinutes ? null : "minutes must be 1–60")
  return { taskKey: task.key, sha: d.sha, paths, problem,
    expiresAt: okMinutes ? new Date(now + minutes * 60_000).toISOString() : null }
}

type AcceptRuntime = { api_sha: string | null; worker_sha: string | null; acceptance: { valid: boolean | null; source_sha: string | null } }

export function acceptancePreview(rt: AcceptRuntime): { sha: string | null; problem: string | null } {
  const d = deployed(rt.api_sha, rt.worker_sha)
  if (d.problem) return { sha: null, problem: d.problem.includes("same") ? "the API and the worker do not run the same commit" : d.problem }
  if (rt.acceptance.valid === true && rt.acceptance.source_sha === d.sha) return { sha: d.sha, problem: "already accepted" }
  return { sha: d.sha, problem: null }
}
