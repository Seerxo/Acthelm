/** What a Stage C grant or host acceptance from the Desk will bind, shown before the founder confirms. The server
 *  binds the deployed commit and the task's files itself; the Desk sends what it showed (expected_sha,
 *  expected_paths) and the server refuses, writing nothing, if either changed since. Offers nothing while any part is
 *  unknown. The grant's clock starts when the server records it, so the expiry is shown as a duration, not a time. */
const SHA = /^[0-9a-f]{40}$/
const KEY = /^[A-Z]+-\d{1,6}$/

type Runtime = { api: { git_sha: string | null }; worker: { git_sha: string | null } }
type GrantTask = { key: string; context: unknown }
export type GrantPreview = { taskKey: string; sha: string | null; paths: string[] | null; problem: string | null }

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
  return [...p] as string[]     // a copy: what the founder was shown never follows a later edit of the task
}

export function grantPreview(task: GrantTask, rt: Runtime | null | undefined, minutes: number): GrantPreview {
  const d = deployed(rt?.api.git_sha, rt?.worker.git_sha)
  const paths = scopePaths(task.context)
  const okMinutes = Number.isInteger(minutes) && minutes >= 1 && minutes <= 60
  const problem = !KEY.test(task.key) ? "invalid task key" : d.problem
    ?? (paths ? null : "the task names no valid files to change")
    ?? (okMinutes ? null : "minutes must be 1–60")
  return { taskKey: task.key, sha: d.sha, paths, problem }
}

/** The request body for a confirmed preview: the founder's shown commit and files go with it, or nothing is sent. */
export function grantRequest(p: GrantPreview, minutes: number):
    { task_key: string; minutes: number; expected_sha: string; expected_paths: string[] } | null {
  return p.problem || !p.sha || !p.paths ? null : { task_key: p.taskKey, minutes, expected_sha: p.sha, expected_paths: p.paths }
}

type AcceptRuntime = { api_sha: string | null; worker_sha: string | null; acceptance: { valid: boolean | null; source_sha: string | null; without_codex?: boolean | null } }

/** Said before the founder accepts a host whose check did not prove Codex. */
export const codexNote = (rt: AcceptRuntime): string | null => rt.acceptance.without_codex !== true ? null
  : "Codex was not proven: its subscription limit was used up during the check, and a Claude probe stood in for it. While the limit is used up Claude reviews in its place. That is a weaker check: Claude also writes the code."

export function acceptancePreview(rt: AcceptRuntime): { sha: string | null; problem: string | null } {
  const d = deployed(rt.api_sha, rt.worker_sha)
  if (d.problem) return { sha: null, problem: d.problem.includes("same") ? "the API and the worker do not run the same commit" : d.problem }
  if (rt.acceptance.valid === true && rt.acceptance.source_sha === d.sha) return { sha: d.sha, problem: "already accepted" }
  return { sha: d.sha, problem: null }
}

/** The scope a confirmation covers is the one shown when the dialog opened. If the live task files or deployed commit
 *  differ from it, the founder never reviewed the new scope: nothing is sent until the dialog is reopened. */
export function scopeChanged(shown: { taskKey?: string; sha: string | null; paths?: string[] | null },
                             live: { taskKey?: string; sha: string | null; paths?: string[] | null }): boolean {
  return shown.taskKey !== live.taskKey || shown.sha !== live.sha || JSON.stringify(shown.paths ?? null) !== JSON.stringify(live.paths ?? null)
}

/** The request for what the founder saw (shown), or null if the live scope moved away from it. Only the scope is frozen:
 *  whether it is valid is judged now, because the founder may correct the minutes while the dialog is open. */
export function confirmedGrantRequest(shown: GrantPreview | null, live: GrantPreview, minutes: number):
    ReturnType<typeof grantRequest> {
  return shown === null || scopeChanged(shown, live) ? null : grantRequest({ ...shown, problem: live.problem }, minutes)
}
