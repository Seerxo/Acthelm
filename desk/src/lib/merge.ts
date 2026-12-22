// C6 Desk merge authority (POST /tasks/{key}/merge, app/stage_c_merge_executor.py). The founder types the exact head
// again (scripts/merge-pr's prompt); the API checks it against the head the task is READY_TO_MERGE for, issues a
// short-lived grant for that head only, and the merge host's executor merges through the existing merge gate.
// This file only reads the recorded head and decides what the page may offer; every rule is the API's.

const SHA = /^[0-9a-f]{40}$/

/** The head a task is READY_TO_MERGE for, from its recorded improvement history; null in any other state. */
export function readyHead(context: unknown): string | null {
  const imp = ((context && typeof context === "object" ? context : {}) as Record<string, unknown>).improvement as
    { stage?: unknown; history?: unknown } | undefined
  if (!imp || imp.stage !== "READY_TO_MERGE" || !Array.isArray(imp.history)) return null
  for (let i = imp.history.length - 1; i >= 0; i--) {
    const row = imp.history[i] as { stage?: unknown; evidence?: { commit?: unknown } } | null
    if (row && row.stage === "READY_TO_MERGE") {
      const c = row.evidence?.commit
      return typeof c === "string" && SHA.test(c) ? c : null
    }
  }
  return null
}

/** Whether Needs you shows an unsettled merge of this task (app/stage_c_merge_executor.py attention, kind merge_outcome).
 *  A retired attempt leaves its task ABANDONED, so the revoke that acknowledges a late merge cannot depend on the stage. */
export const mergeNeedsYou = (needs: unknown, taskKey: string): boolean => Array.isArray(needs) && needs.some(n =>
  n && n.evidence === "merge_outcome" && n.target?.key === taskKey)

/** Authorize is offered only when the typed text is exactly the head shown. */
export const canAuthorize = (head: string | null, typed: string): boolean => head !== null && typed.trim() === head

export interface MergeReview { provider: string; verdict: "APPROVE" | "REJECT" | null; findings?: string[] | null; why?: string | null; base?: string; at?: string
  contract?: { objective: string | null; success_criteria: string | null } }
export interface MergeEvidence { pr: number | null; head: string | null; reviews: MergeReview[]; denial: string | null
  /** Verdicts against this head recorded under other tasks: they count here too. */
  rejected_elsewhere: { task: string; provider: string; verdict: string | null; findings?: string[] | null }[]
  calls: { head: string; state: string; by?: string | null; commit?: string | null }[] }

/** Why the merge host's own reviews (kept where the worker cannot write) do not yet allow a merge; null when they do. */
export const reviewProblem = (e: MergeEvidence | null, head: string | null): string | null => {
  if (e === null || e.head !== head) return "The merge host's reviews could not be read."
  switch (e.denial) {
    case null: return null
    case "merge_review_missing": return "Waiting for the merge host's own reviews of this head."
    case "merge_review_rejected": return "A reviewer rejected this head: it needs a new commit."
    case "merge_review_changed": return "The task's objective, criteria or PR changed after the review."
    default: return "The merge authority records cannot be read."
  }
}

/** The commit a "main changed" warning is about (app/main_watch.py), so it can be acknowledged; null for any other item. */
export const mainChange = (evidence: unknown): string | null =>
  typeof evidence === "string" ? /^main_change ([0-9a-f]{12})$/.exec(evidence)?.[1] ?? null : null

/** The checked commit and the head a "history does not lead back" warning names, so the founder can accept that head. */
export const mainBaseline = (evidence: unknown): { checked: string; head: string } | null => {
  const m = typeof evidence === "string" ? /^main_baseline ([0-9a-f]{40}) ([0-9a-f]{40})$/.exec(evidence) : null
  return m ? { checked: m[1], head: m[2] } : null
}

export type MergeHostView = { state: MergeHostState | "UNKNOWN"; running: boolean | null; github_read: "ok" | "failed" | null }

/** The merge host's own heartbeat in one line. "disabled" and still running is what the setup check expects before enabling. */
export const hostLabel = (h: MergeHostView): string => {
  switch (h.state) {
    case "enabled": return h.github_read === "ok" ? "Enabled" : "Enabled; GitHub not read yet"
    case "paused": return "Paused with the agents"
    case "cooling": return "Waiting after a failed App authentication"
    case "github_unreadable": return "Cannot read GitHub"
    case "disabled": return h.running !== true ? "Not running" : h.github_read === "ok" ? "Running, disabled; reads GitHub"
      : h.github_read === "failed" ? "Running, disabled; cannot read GitHub" : "Running, disabled; GitHub not read yet"
    default: return "Not reported"
  }
}

export const mergeBody = (head: string, typed: string, minutes = 15) => ({ head_sha: head, typed_head: typed.trim(), minutes })

export type MergeHostState = "enabled" | "disabled" | "paused" | "cooling" | "github_unreadable"
export interface MergeGrant { task: string; state: string; head_sha: string; expires_at: string; executor: MergeHostState }

/** What happens next, said after the grant, from the merge host's own reported state (never assumed). */
export const nextStep = (g: Pick<MergeGrant, "executor" | "expires_at">): string => {
  const until = `Merge authorized until ${g.expires_at}`
  switch (g.executor) {
    case "enabled": return `${until}. The merge host merges it within a minute if the merge gate still passes; a refusal is shown under Needs you.`
    case "paused": return `${until}, but agents are paused: nothing merges until they are resumed.`
    case "cooling": return `${until}. The merge App failed to authenticate; the host retries in a few minutes.`
    case "github_unreadable": return `${until}, but the merge host cannot read GitHub: nothing merges until it can.`
    default: return `${until}, but no merge host is running: merge the PR yourself (scripts/merge-pr).`
  }
}

/** What a revocation did (POST /tasks/{key}/merge/revoke). A call already in flight finished before the revocation
 *  landed (they serialize on the grant); its outcome is GitHub's, so it is reported, never assumed. */
export const revokeOutcome = (r: { revoked: boolean; attempt: string | null }): string =>
  !r.revoked ? "Nothing to revoke: no live merge authorization for this task."
    : r.attempt === null ? "Merge authorization revoked before any merge started."
    : r.attempt === "IN_FLIGHT" || r.attempt === "UNRESOLVED"
      ? "Revoked after the grant was spent: a merge call not yet made will not be made; one already made is settled from GitHub, and shown under Needs you until it is."
    : r.attempt === "RETIRED"
      ? "Merge attempt retired: this task is abandoned and accepts no new merge authorization. Continue in a new task and do not reopen the PR; a late merge is still shown under Needs you."
    : r.attempt === "MERGED_UNRECORDED" ? "Handed to your merge review: GitHub shows it merged, and it is held as not recorded."
    : r.attempt === "MERGED" ? "Revoked after the merge had already completed on GitHub."
    : "Revoked; the merge was not made."
