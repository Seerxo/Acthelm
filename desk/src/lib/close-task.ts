// When the Desk offers "Accept result" (DONE) and "Cancel task" (CANCELLED) on a task, and what it sends (POST
// /tasks/{key}/status, verified founder only). Whether a task may be closed is the API's rule alone (app/task_closing.py):
// the task detail reports it as `close_check`, and the route asks it again under the task row lock. Here is only which of
// the two actions fits. What must be confirmed is sent back word for word, so a change in between is refused.
import type { TaskDetail } from "./api"
import { improvementStage } from "./ready.ts"

/** The open statuses. FAILED is not open for the API or the goal engine, so it needs no closing. */
const CANCEL_FROM = ["IDEA", "BACKLOG", "READY", "QUEUED", "WAITING_EXTERNAL", "WAITING_APPROVAL", "IN_PROGRESS", "BLOCKED", "REVIEW"]

export interface CloseOffer { accept: boolean; cancel: boolean; /** Why neither is offered, for the founder. */ why: string | null
  /** What the founder must confirm to close it; a note is then required. */ confirm: string[] }

export function closeOffer(t: Pick<TaskDetail, "status" | "context" | "error" | "close_check">): CloseOffer {
  const no = (why: string | null): CloseOffer => ({ accept: false, cancel: false, why, confirm: [] })
  if (["DONE", "CANCELLED", "FAILED"].includes(t.status)) return no(null)
  if (!t.close_check) return no("This API version does not say whether it may be closed.")
  const { hold, confirm } = t.close_check
  if (hold !== null) return no(`${hold.charAt(0).toUpperCase()}${hold.slice(1)}.`)
  if (!CANCEL_FROM.includes(t.status)) return no(null)
  const stage = improvementStage(t.context), stopped = t.status === "REVIEW" || t.status === "BLOCKED"
  // Merged code is on main whatever becomes of the task, so its result can be accepted also when it stopped.
  const merged = ["MERGED", "VERIFYING", "MEASURED"].includes(stage ?? "") || !!t.error?.startsWith("Merge not recorded")
  // A film is produced outside the worker, whose reports may not set REVIEW (app/film.py): it is accepted once it is ready.
  // A block stays a hold: whoever lifts it with "Mark READY" gets the offer then. Only a person can put a film in READY or REVIEW.
  const film = (t.context as { film_state?: unknown } | null)?.film_state
  const accept = film !== undefined ? film === "ready" && ["IN_PROGRESS", "READY", "REVIEW"].includes(t.status)
    : stopped && merged || t.status === "REVIEW" && stage === null
  return { accept, cancel: !(accept && stage === "MEASURED"), why: null, confirm }       // finished work is not cancelled
}

export const hasResult = (t: Pick<TaskDetail, "result">): boolean => !!t.result?.trim()

/** The DONE request, or null while a needed note is missing. The audit row keeps `reason` instead of the evidence when both
 *  are sent, so they are the same text. It sends no `result` or `error`: what the agent recorded stays. */
export function acceptBody(t: Pick<TaskDetail, "result">, note: string, confirm: string[] = []) {
  const n = note.trim()
  if (!n && (!hasResult(t) || confirm.length)) return null
  const evidence = hasResult(t) ? `The founder accepted the recorded result in the Desk.${n && ` Note: ${n}`}` : n
  return { status: "DONE", actor: "founder", evidence, ...(confirm.length ? { reason: evidence, acknowledged: confirm } : {}) }
}

/** The CANCELLED request, or null while the reason is missing. */
export function cancelBody(reason: string, confirm: string[] = []) {
  const r = reason.trim()
  return r ? { status: "CANCELLED", actor: "founder", reason: r, ...(confirm.length ? { acknowledged: confirm } : {}) } : null
}
