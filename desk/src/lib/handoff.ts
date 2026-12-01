// B5 Desk -> Stage C handoff, as pure functions for pages/handoff.tsx (app/stage_c_handoff.py is the authority).
// The page records a code task (POST /stage-c/tasks), shows its approval state (GET /tasks/{key}) and lets only the
// verified founder release it (POST /tasks/{key}/handoff). The API re-checks everything; this only refuses early.
import type { Tone } from "./api.ts"
import { liveFreshness } from "./handoffs.ts"

/** app/stage_c_handoff.py desk_view: the handoff as production stored it, plus the last authenticated Stage C report. */
export interface HandoffView {
  id: string; payload_sha256: string; delivery: string | null; remote_task_key: string | null
  released_at: string | null; expires_at: string | null; last_error_code: string | null
  freshness: "FRESH" | "UNKNOWN"
  snapshot: { generated_at?: string | null; authorization?: { status?: string; expires_at?: string | null } | null } | null
}
/** GET /desk/handoffs (founder only): `enabled` is the sender's fail-closed configuration. */
export interface HandoffList { enabled: boolean; handoffs: { key: string; title: string; status: string; handoff: HandoffView }[] }

/** stage_c_handoff.RELEASABLE */
export const RELEASABLE = ["BACKLOG", "READY", "BLOCKED"] as const

/** Why the founder cannot release now (the button stays off and says so), or null when the API would accept it.
 *  `founder`: GET /desk/handoffs answered (it is founder only); null while unknown. A SUSPENDED or REFUSED delivery
 *  may be retried with the same text (the API restarts it; different text is RELEASE_CONFLICT). */
export function releaseBlock(o: {
  founder: boolean | null; enabled: boolean; status: string | null; risk?: string; handoff: HandoffView | null; bodyError: string | null
}): string | null {
  if (o.founder === null) return "Checking who is signed in…"
  if (!o.founder) return "Only the verified founder may release a task to Stage C."
  if (!o.enabled) return "The Stage C handoff is off on this host, so nothing can be sent."
  if (o.status === null) return "Record the task first."
  // LOW only, for a first release and a retry alike; a risk not reported is not LOW. The server enforces the same
  // (stage_c_handoff._eligible_text at release; a retry re-sends the released packet only while source_digest, which
  // covers the risk, is unchanged: delivery_denial TASK_CHANGED).
  if (o.risk !== "LOW") return o.risk ? `A ${o.risk}-risk task cannot be sent to Stage C (LOW only).` : "The task's risk is not reported; only a LOW-risk task can be sent to Stage C."
  if (o.handoff) {
    if (o.handoff.delivery === "SUSPENDED" || o.handoff.delivery === "REFUSED") return o.bodyError
    return "Already released."
  }
  if (!(RELEASABLE as readonly string[]).includes(o.status)) return `A ${o.status} task cannot be released (BACKLOG, READY or BLOCKED only).`
  return o.bodyError
}

/** The founder's release (production) and the one-time coding approval (Stage C's own Access page), each as a label.
 *  The coding approval is what Stage C last reported; without a fresh report it is unknown, never "authorized". */
export function approvalState(h: HandoffView | null): { release: [string, Tone]; coding: [string, Tone] } {
  if (!h) return { release: ["Not released", "neutral"], coding: ["Not requested: release first", "neutral"] }
  const release: [string, Tone] = h.delivery === "DELIVERED" ? ["Released · delivered to Stage C", "success"]
    : h.delivery === "PENDING" ? ["Released · delivery pending", "info"]
    : [`Released · delivery ${(h.delivery ?? "unknown").toLowerCase()}${h.last_error_code ? ` (${h.last_error_code})` : ""}`, "danger"]
  const grant = h.snapshot?.authorization?.status
  const coding: [string, Tone] = h.freshness !== "FRESH" || !grant ? ["Unknown: no fresh Stage C report", "warning"]
    : grant === "ACTIVE" ? ["Approved on Stage C", "success"]
    : grant === "CONSUMED" ? ["Approved and used", "success"]
    : grant === "NONE" ? ["Waiting for your approval on Stage C", "warning"]
    : [`${grant[0]}${grant.slice(1).toLowerCase()}: approve again on Stage C`, "danger"]
  return { release, coding }
}

/** A handoff view with its freshness re-derived in the browser from the report's own time (lib/handoffs.ts):
 *  every screen calls approvalState on this, never on the server's cached value. */
export const liveView = (h: HandoffView, now: number): HandoffView =>
  ({ ...h, freshness: liveFreshness(h.freshness, h.snapshot?.generated_at, now) })

/** The task the Handoff screen shows and releases: only the answer for the key it currently has open. A read for a
 *  task opened earlier (a 30s poll in flight across "Start another" or opening another key) is dropped, so the shown
 *  status, the release check and the POST all name the same task. */
export const shownTask = <T extends { key: string }>(key: string | null, task: T | null): T | null =>
  key !== null && task !== null && task.key === key ? task : null

/** The digest of what the founder sees before releasing, exactly as the API re-derives it under the task lock
 *  (app/stage_c_handoff.py view_digest): SHA-256 of the sorted-key compact JSON of the task's title, objective,
 *  success criteria, write paths, project, repository and branch. The release names it; a stale view is refused. */
export async function viewDigest(t: { title: string; objective: string | null; success_criteria: string | null
  project: string | null; context: unknown }): Promise<string> {
  const ctx = (t.context && typeof t.context === "object" ? t.context : {}) as Record<string, unknown>
  const scope = (ctx.stage_c && typeof ctx.stage_c === "object" ? ctx.stage_c : {}) as Record<string, unknown>
  const view: Record<string, unknown> = { title: t.title, objective: t.objective, success_criteria: t.success_criteria,
    paths: scope.paths ?? null, project: t.project, repository: ctx.repository ?? null, branch: ctx.branch ?? null }
  const sorted = JSON.stringify(Object.fromEntries(Object.keys(view).sort().map(k => [k, view[k]])))
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(sorted))
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("")
}
