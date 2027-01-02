// When the Desk offers "Mark READY" on a task (POST /tasks/{key}/status, verified founder only). READY hands the task to
// the worker, so it is never offered while work may still be running or once it is finished: not for IN_PROGRESS,
// REVIEW, DONE, CANCELLED, not for READY itself, and not while any agent run is still STARTED. The API checks the same
// and, for code-writing tasks, every Stage C condition (worker.ready_refusal); its refusal is what the founder sees.
import type { TaskDetail } from "./api"

const FROM = ["BACKLOG", "IDEA", "BLOCKED", "FAILED", "WAITING_EXTERNAL"]

/** A stopped code task whose PR is published: the API never makes it READY again (worker.ready_refusal). */
export const stoppedWithPr = (t: Pick<TaskDetail, "status"> & { context?: unknown }): boolean =>
  t.status === "BLOCKED" && ["PR_OPEN", "CI", "READY_TO_MERGE"].includes(improvementStage(t.context) ?? "")

/** A stopped code task whose change is merged: the API never makes it READY again. "ci": CI then failed on main (the error
 *  stage_c_verify.step writes), and the same request may be made again; "other": it was stopped by hand. */
export const stoppedMerged = (t: Pick<TaskDetail, "status"> & { context?: unknown; error?: string | null }): "ci" | "other" | null =>
  t.status !== "BLOCKED" || !["MERGED", "VERIFYING"].includes(improvementStage(t.context) ?? "") ? null
    : t.error?.startsWith("main CI failed on merge commit") ? "ci" : "other"

export const improvementStage = (context: unknown): string | null => {
  const stage = (context as { improvement?: { stage?: unknown } } | null | undefined)?.improvement?.stage
  return typeof stage === "string" ? stage : null
}

/** How the PR of a stopped task ended, from the markers the API writes into its error (stage_c_worker.PR_CLOSED,
 *  stage_c_ci.MERGE_NOT_RECORDED). It is never made READY after either. */
export const prEnded = (t: Pick<TaskDetail, "status"> & { error?: string | null }): "closed" | "merged" | null =>
  t.status !== "BLOCKED" ? null : t.error?.startsWith("PR closed without merge") ? "closed" : t.error?.startsWith("Merge not recorded: ") ? "merged" : null

/** The review of a stopped task gave no usable answer (the marker is stage_c_worker.REVIEW_ANSWER_LOST). */
export const reviewLost = (t: Pick<TaskDetail, "status"> & { error?: string | null }): boolean =>
  t.status === "BLOCKED" && !!t.error?.startsWith("REVIEW_ANSWER_LOST:")

export function canOfferReady(t: Pick<TaskDetail, "status" | "runs"> & { context?: unknown; error?: string | null }): boolean {
  return FROM.includes(t.status) && !stoppedWithPr(t) && stoppedMerged(t) === null && prEnded(t) === null && !t.runs.some(r => r.status === "STARTED")
}

/** What READY will not change, said before the founder confirms: the worker skips a task whose attempts are used up
 *  or that is not opted in to unattended execution, even once it is READY. */
export function readyNote(t: Pick<TaskDetail, "context"> & { retry_count?: number; max_attempts?: number }): string | null {
  const ctx = (t.context as { autonomous?: unknown; web_question?: unknown; film_step?: unknown; film_state?: unknown } | null) ?? {}
  const film = ctx.film_step === true
  if (typeof t.retry_count === "number" && typeof t.max_attempts === "number" && t.retry_count >= t.max_attempts)
    return `All ${t.max_attempts} attempts are used; the worker will not retry it on its own.`
  if (ctx.web_question) return "Web research: the worker takes one approved public question to the web."
  if (ctx.film_state === "ready") return "This film is finished: accept it once you have watched it; it needs no READY."
  if (ctx.film_state !== undefined) return "Film in production: it goes on with the film runner's next report, not with the worker."
  if (film) return "Film step: the worker tries the stopped step again; after that, or if it was finished, the next request is taken."
  if (ctx.autonomous !== true) return "Not opted in to unattended work: READY makes it available to an attended run, not the worker."
  return null
}

export const isCodeWrite = (t: Pick<TaskDetail, "context">) => (t.context as { write?: unknown } | null)?.write === true

/** Whether a coding attempt can still follow, so that a Stage C authorization has a use. Not from READY_TO_MERGE on. While CI
 *  judges the PR it can: a CI repair runs under a new authorization. */
export const mayCodeAgain = (t: Pick<TaskDetail, "status" | "context">): boolean =>
  isCodeWrite(t) && !["DONE", "CANCELLED"].includes(t.status)
  && !["READY_TO_MERGE", "MERGED", "VERIFYING", "MEASURED", "ABANDONED"].includes(improvementStage(t.context) ?? "")
