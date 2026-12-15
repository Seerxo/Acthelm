// C3 objective planner, as GET /tasks/{key}/plan serves it (app/planner_api.py, schema "plan.v1"). The backend owns
// every rule (ordering, scope, grant, founder-only release); this file only parses the response and decides what the
// page may OFFER. Anything the API did not state is shown as unknown, never filled in.

export interface PlanSubtask {
  key: string; ref: string | null; index: number | null; title: string; objective: string; success_criteria: string
  status: string; paths: string[]; depends_on: string[]; blocked_by: string[]; releasable: boolean; released: boolean
}
export interface Plan {
  task: string
  state: "NONE" | "REQUESTED" | "RETRY" | "PLANNED" | "FAILED" | string
  outcome: string | null; scope: string[] | null; failures: number; reason: string | null; next_attempt_at: string | null
  autonomous_planning: boolean; max_subtasks: number; subtasks: PlanSubtask[]
}

const str = (v: unknown): string | null => typeof v === "string" ? v : null
const strs = (v: unknown): string[] => Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []

/** Parse a plan.v1 body; anything else is refused (null), so a changed or error body never renders as an empty plan. */
export function parsePlan(raw: unknown): Plan | null {
  const r = raw as Record<string, unknown> | null
  if (!r || typeof r !== "object" || r.schema !== "plan.v1" || typeof r.task !== "string" || typeof r.state !== "string") return null
  if (!Array.isArray(r.subtasks)) return null
  const subtasks: PlanSubtask[] = []
  for (const s of r.subtasks as Record<string, unknown>[]) {
    if (!s || typeof s.key !== "string" || typeof s.status !== "string") return null
    subtasks.push({
      key: s.key, ref: str(s.ref), index: typeof s.index === "number" ? s.index : null, title: str(s.title) ?? s.key,
      objective: str(s.objective) ?? "", success_criteria: str(s.success_criteria) ?? "", status: s.status,
      paths: strs(s.paths), depends_on: strs(s.depends_on), blocked_by: strs(s.blocked_by),
      releasable: s.releasable === true, released: s.released === true,
    })
  }
  return {
    task: r.task, state: r.state, outcome: str(r.outcome), scope: Array.isArray(r.scope) ? strs(r.scope) : null,
    failures: typeof r.failures === "number" ? r.failures : 0, reason: str(r.reason), next_attempt_at: str(r.next_attempt_at),
    autonomous_planning: r.autonomous_planning === true, max_subtasks: typeof r.max_subtasks === "number" ? r.max_subtasks : 8, subtasks,
  }
}

/** One path per line (or comma separated), blanks dropped. Validation is the API's; this only splits. */
export function parseScope(text: string): string[] {
  return text.split(/[\n,]/).map(s => s.trim()).filter(Boolean)
}

/** The plan can be requested when none exists yet, or a previous attempt is waiting to be retried by the API. */
export const canRequestPlan = (p: Pick<Plan, "state">) => p.state === "NONE" || p.state === "REQUESTED"

/** Release is offered only for a subtask the API marked releasable (BACKLOG, every earlier subtask DONE). */
export const canRelease = (s: Pick<PlanSubtask, "releasable" | "status">) => s.releasable && s.status === "BACKLOG"

export function stateLine(p: Pick<Plan, "state" | "outcome" | "failures" | "reason" | "autonomous_planning">): string {
  switch (p.state) {
    case "NONE": return "No plan requested."
    case "REQUESTED":
      return p.outcome === "no_reasoner" || p.outcome === null
        ? (p.autonomous_planning ? "Requested. The worker plans it on its next tick." : "Requested, but unattended planning is off: nothing will plan it until RECONCILER_AUTONOMOUS_PLANNING is enabled.")
        : `Requested (${p.outcome}).`
    case "RETRY": return `The last attempt was refused (${p.failures} of 3): ${p.reason ?? "no reason recorded"}`
    case "FAILED": return `Planning stopped after ${p.failures} failed attempts: ${p.reason ?? "no reason recorded"}. A person decides next.`
    case "PLANNED": return "Planned. Subtasks wait in BACKLOG until you release them, in order."
    default: return `Unknown plan state ${p.state}.`
  }
}

/** What releasing a subtask does, said before the founder confirms. */
export const RELEASE_NOTE = "Release sends this subtask to the Stage C host (the founder-only handoff). It is refused unless every earlier subtask is DONE. Nothing runs until you also authorize it on Stage C."

/** Said after a successful release: the next founder act is Stage C's own per-task grant. */
export const GRANT_STEP = "Released to Stage C. Next: authorize this subtask on the Stage C Desk (Start Pilot); the coder cannot run without that grant."

/** The view the release digest covers: the same values the API's view_digest hashes (app/stage_c_handoff.py), taken from
 *  one read of the task. `project` is the project key. Pinned by plan.test.ts against the Python digest. */
export interface ShownTask { title: string; objective: string | null; success_criteria: string | null; project: string | null; context: unknown }
export function releaseView(t: ShownTask): Record<string, unknown> {
  const ctx = (t.context && typeof t.context === "object" ? t.context : {}) as Record<string, unknown>
  const scope = (ctx.stage_c && typeof ctx.stage_c === "object" ? ctx.stage_c : {}) as Record<string, unknown>
  return { title: t.title, objective: t.objective, success_criteria: t.success_criteria, paths: scope.paths ?? null,
    project: t.project, repository: ctx.repository ?? null, branch: ctx.branch ?? null }
}
export async function releaseDigest(view: Record<string, unknown>): Promise<string> {
  const json = JSON.stringify(Object.fromEntries(Object.keys(view).sort().map(k => [k, view[k]])))
  const d = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(json))
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("")
}

/** Waiting for Stage C: released, not yet granted/run. */
export const awaitingGrant = (s: Pick<PlanSubtask, "status">) => s.status === "WAITING_EXTERNAL"
