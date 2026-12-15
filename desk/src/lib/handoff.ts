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
  /** NONE; PENDING: closed here, Stage C has not confirmed the withdrawal; CONFIRMED: Stage C recorded it. */
  withdrawal?: string
  snapshot: { generated_at?: string | null; authorization?: { status?: string; expires_at?: string | null } | null
    /** Whether Stage C holds a recent signed "still open" statement from production (it grants only then). */
    production_open?: string } | null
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
  changed?: boolean
}): string | null {
  if (o.changed) return "The task changed since it was shown here. Reload it and review the new values before releasing."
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
export function approvalState(h: HandoffView | null, now: number = Date.now()): { release: [string, Tone]; coding: [string, Tone] } {
  if (!h) return { release: ["Not released", "neutral"], coding: ["Not requested: release first", "neutral"] }
  // Closed here: never "cancelled" or safe until Stage C confirmed the signed withdrawal.
  if (h.withdrawal === "PENDING") return { release: ["Closed here · withdrawal not confirmed by Stage C", "danger"],
    coding: ["Unknown: withdrawal not confirmed by Stage C", "warning"] }
  if (h.withdrawal === "CONFIRMED") return { release: ["Closed here · withdrawn on Stage C", "neutral"],
    coding: ["Withdrawn: Stage C refuses it", "neutral"] }
  const release: [string, Tone] = h.delivery === "DELIVERED" ? ["Released · delivered to Stage C", "success"]
    : h.delivery === "PENDING" ? ["Released · delivery pending", "info"]
    : [`Released · delivery ${(h.delivery ?? "unknown").toLowerCase()}${h.last_error_code ? ` (${h.last_error_code})` : ""}`, "danger"]
  const reported = h.snapshot?.authorization?.status
  // An ACTIVE grant counts only until its own reported end: a report can be minutes old.
  const grant = reported === "ACTIVE" && !grantLive(h.snapshot?.authorization?.expires_at, now) ? "EXPIRED" : reported
  const coding: [string, Tone] = h.freshness !== "FRESH" || !grant ? ["Unknown: no fresh Stage C report", "warning"]
    : grant === "ACTIVE" && h.snapshot?.production_open !== "CURRENT" ? ["Production confirmation stale: Stage C will not start it", "warning"]
    : grant === "ACTIVE" ? ["Approved on Stage C", "success"]
    : grant === "CONSUMED" ? ["Approved and used", "success"]
    : grant === "NONE" ? ["Waiting for your approval on Stage C", "warning"]
    : [`${grant[0]}${grant.slice(1).toLowerCase()}: approve again on Stage C`, "danger"]
  return { release, coding }
}

/** An ACTIVE grant is live only with a reported end time that is still ahead. */
export const grantLive = (expiresAt: string | null | undefined, now: number): boolean => {
  const at = expiresAt ? Date.parse(expiresAt) : NaN
  return Number.isFinite(at) && now < at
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

/** What the founder is shown before releasing, and exactly what the release digest covers (the API's view_digest:
 *  app/stage_c_handoff.py). The screen renders these values and hashes these same values, never a later read. */
export interface ShownView { title: string; objective: string | null; success_criteria: string | null
  paths: unknown; project: string | null; repository: unknown; branch: unknown }

/** The view of one task read (GET /tasks/{key}). The API serves a code task's write paths only; it never serves a
 *  repository, branch or read-only context list, and refuses to release a task that names a repository or branch
 *  (NOT_ELIGIBLE), so both are null here and in the server's digest. Read-only context is never sent to Stage C. */
export function taskView(t: { title: string; objective: string | null; success_criteria: string | null
  project: string | null; context: unknown }): ShownView {
  const ctx = (t.context && typeof t.context === "object" ? t.context : {}) as Record<string, unknown>
  const scope = (ctx.stage_c && typeof ctx.stage_c === "object" ? ctx.stage_c : {}) as Record<string, unknown>
  return { title: t.title, objective: t.objective, success_criteria: t.success_criteria, paths: scope.paths ?? null,
    project: t.project, repository: ctx.repository ?? null, branch: ctx.branch ?? null }
}

/** The sorted-key compact JSON the API hashes (json.dumps(sort_keys=True, separators=(",", ":"))). */
export const viewJson = (v: ShownView): string =>
  JSON.stringify(Object.fromEntries(Object.keys(v).sort().map(k => [k, (v as unknown as Record<string, unknown>)[k]])))

/** The release digest of the view SHOWN (never of a newer read): SHA-256 of viewJson. A stored task that no longer
 *  matches is refused by the API (409). */
export async function viewDigest(shown: ShownView): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(viewJson(shown)))
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("")
}

/** A later read of the open task differs from what is shown: the screen says so and Release stays off until the
 *  founder reloads and sees the new values. */
export const viewChanged = (shown: ShownView | null, latest: Parameters<typeof taskView>[0] | null): boolean =>
  shown !== null && latest !== null && viewJson(taskView(latest)) !== viewJson(shown)
