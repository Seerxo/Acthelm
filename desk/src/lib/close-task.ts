// When the Desk offers "Accept result" (DONE) and "Cancel task" (CANCELLED) on a task, and what it sends (POST
// /tasks/{key}/status, verified founder only). The API itself refuses neither while an agent runs, nor for a code task
// whose PR is open, and the worker stops following a PR once its task is closed (stage_c_worker.reconcile reads REVIEW,
// BLOCKED and READY only). So those rules are here: whatever cannot be read is not offered.
import type { TaskDetail } from "./api"
import type { OneTask } from "./stage-c"
import { improvementStage, isCodeWrite } from "./ready.ts"

type Task = Pick<TaskDetail, "status" | "runs" | "context" | "error">

/** Open and not running. FAILED is not open for the API or the goal engine, so it needs no closing. */
const CANCEL_FROM = ["IDEA", "BACKLOG", "READY", "QUEUED", "WAITING_EXTERNAL", "WAITING_APPROVAL", "BLOCKED", "REVIEW"]

const ctx = (t: Pick<TaskDetail, "context">) => (t.context ?? {}) as { stage_c?: unknown; improvement?: { history?: unknown } | null }

export const isCodeTask = (t: Pick<TaskDetail, "context">): boolean => isCodeWrite(t) || ctx(t).stage_c != null || ctx(t).improvement != null

/** Why the pull request (or coding job) of a code task still needs the task open, or null when nothing does. */
function unsettled(t: Task): string | null {
  const stage = improvementStage(t.context), error = t.error ?? ""
  if (stage === "MEASURED" || stage === "ABANDONED" || error.startsWith("PR closed without merge")) return null
  if (error.startsWith("Merge not recorded: ")) return "Its pull request was merged but the merge is not recorded."
  if (error.startsWith("PR_FAILED")) return "Its branch was pushed and its pull request is not confirmed. Check it on GitHub."
  if (error.startsWith("STAGE_C_JOB_UNFINISHED:")) return "Its coding job on the host is unfinished. Inspect it there first."
  if (stage === "MERGED" || stage === "VERIFYING") return "Its merge is still being verified."
  if (ctx(t).improvement == null) return null
  const history = ctx(t).improvement?.history
  if (stage === null || !Array.isArray(history) || !history.length) return "Its pull request record cannot be read."
  return ["PR_OPEN", "CI", "READY_TO_MERGE"].includes(stage) || history.some(h => h?.stage === "PR_OPEN")
    ? "The end of its pull request is not recorded yet. Merge or close it on GitHub; this updates a few minutes later, while agents are running." : null
}

export interface CloseOffer { accept: boolean; cancel: boolean; /** Why neither is offered, for the founder. */ why: string | null }

/** `mergeOpen`: Needs you shows an unsettled merge of this task (lib/merge.ts mergeNeedsYou). */
export function closeOffer(t: Task, mergeOpen: boolean): CloseOffer {
  const no = (why: string | null): CloseOffer => ({ accept: false, cancel: false, why })
  if (t.status === "IN_PROGRESS" || t.runs.some(r => r.status === "STARTED")) return no("An agent run is still open.")
  if (!CANCEL_FROM.includes(t.status)) return no(null)
  const why = mergeOpen ? "An earlier merge of it is not settled (see Needs you)." : isCodeTask(t) ? unsettled(t) : null
  if (why) return no(why)
  const stage = improvementStage(t.context)
  // MEASURED: merged, live and verified, so cancelling would record finished work as abandoned. Any other stage
  // delivered nothing that could be accepted.
  return { accept: t.status === "REVIEW" && (stage === null || stage === "MEASURED"), cancel: stage !== "MEASURED", why: null }
}

/** Why a Stage C authorization still holds a code task, or null. undefined: the authorizations could not be read. */
export function grantHolds(one: OneTask | null | undefined, taskKey: string, now: number): string | null {
  if (one === undefined || (one && one.task_key === null)) return "The Stage C authorizations could not be read."
  if (one === null || one.task_key !== taskKey || ["CONSUMED", "EXPIRED", "REVOKED"].includes(one.status)) return null
  return one.expires_at !== null && Date.parse(one.expires_at) <= now ? null
    : "It has a live Stage C authorization. Revoke it under Automation, or wait until it expires."
}

export const hasResult = (t: Pick<TaskDetail, "result">): boolean => !!t.result?.trim()

/** The DONE request, or null while a needed note is missing. It sends no `reason`: the audit row keeps the reason
 *  instead of the evidence when both are sent. It sends no `result` or `error`, so what the agent recorded stays. */
export function acceptBody(t: Pick<TaskDetail, "result">, note: string): { status: "DONE"; actor: string; evidence: string } | null {
  const n = note.trim()
  if (!hasResult(t)) return n ? { status: "DONE", actor: "founder", evidence: n } : null
  return { status: "DONE", actor: "founder", evidence: `The founder accepted the recorded result in the Desk.${n && ` Note: ${n}`}` }
}

/** The CANCELLED request, or null while the reason is missing. */
export function cancelBody(reason: string): { status: "CANCELLED"; actor: string; reason: string } | null {
  const r = reason.trim()
  return r ? { status: "CANCELLED", actor: "founder", reason: r } : null
}
