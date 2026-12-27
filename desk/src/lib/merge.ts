// C6 Desk merge authority (POST /tasks/{key}/merge, app/stage_c_merge_grant.py). The founder types the exact head
// again (scripts/merge-pr's prompt); the API checks it against the head the task is READY_TO_MERGE for, issues a
// short-lived grant for that head only, and the merge host's executor merges through the existing merge gate.
// This file only reads the recorded head and decides what the page may offer; every rule is the API's.

import type { Tone } from "./api.ts"
import { when } from "./format.ts"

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

/** Whether Needs you shows an unsettled merge of this task (app/stage_c_merge_view.py attention, kind merge_outcome).
 *  A retired attempt leaves its task ABANDONED, so the revoke that acknowledges a late merge cannot depend on the stage. */
export const mergeNeedsYou = (needs: unknown, taskKey: string): boolean => Array.isArray(needs) && needs.some(n =>
  n && n.evidence === "merge_outcome" && n.target?.key === taskKey)

/** Authorize is offered only when the typed text is exactly the head shown. */
export const canAuthorize = (head: string | null, typed: string): boolean => head !== null && typed.trim() === head

export interface MergeReview { provider: string; verdict: "APPROVE" | "REJECT" | null; findings?: string[] | null; why?: string | null; base?: string; at?: string
  contract?: { objective: string | null; success_criteria: string | null } }
export interface MergeEvidence { host: MergeHostState; pr: number | null; head: string | null; reviews: MergeReview[]; denial: string | null
  /** The end of the live authorization of this head; null without one. */
  authorized_until: string | null
  /** Verdicts that are not approvals, recorded elsewhere: against this head under other tasks (they count here too), of
   *  the same change at any head (they count too), and against other heads of this task or PR. same_change: whether that change is the
   *  one of this head, null while that is not known. verdict null: the answer was lost. */
  rejected_elsewhere: { task: string; provider: string; head: string; pr?: number | null; same_change?: boolean | null; verdict: string | null; findings?: string[] | null }[]
  calls: { head: string; state: string; by?: string | null; at?: string | null; commit?: string | null }[] }

export const verdictTone = (v: string | null | undefined): Tone => (v === "APPROVE" ? "success" : v === "REJECT" ? "danger" : "warning")

/** Where a verdict of rejected_elsewhere was recorded, and whether it counts for the head the panel is about. */
export const elsewhere = (r: { task: string; head: string; pr?: number | null; same_change?: boolean | null }, head: string | null): string => {
  if (r.head === head) return `This head, under ${r.task}: it counts here too`
  const at = `Head ${r.head.slice(0, 12)}, under ${r.task}${r.pr ? `, PR #${r.pr}` : ""}`
  if (head === null) return at
  return r.same_change === true ? `${at}: the same change, so it counts here too` : r.same_change === false ? `${at}: another change, so it does not count here`
    : `${at}: it counts here too if the change is the same`
}

/** Why the merge host's own reviews (kept where the worker cannot write) do not yet allow a merge; null when they do.
 *  undefined: the first answer has not arrived. */
export const reviewProblem = (e: MergeEvidence | null | undefined, head: string | null): string | null => {
  if (e === undefined) return "Reading the merge host's reviews…"
  if (e === null) return "The merge host's reviews could not be read. Without a merge host, merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main)."
  if (e.head !== head) return "The merge host's reviews of this head could not be read yet."
  if (e.calls.some(c => c.head === head)) return "A merge call for this head is already on record: no new authorization is accepted. Its outcome is shown above."
  switch (e.denial) {
    case null: return null
    case "merge_review_missing":
      if (e.reviews.some(r => r.why?.startsWith("UNREVIEWABLE"))) return "This change cannot be reviewed: close the PR and continue in a new task."
      if (e.reviews.some(r => /^NOT_ASKED \(.* was rejected under /.test(r.why ?? ""))) return "A reviewer rejected this change: it cannot be merged. Close the PR. Only a changed diff is reviewed anew, the same change under no commit, PR or task."
      if (e.reviews.some(r => r.why?.startsWith("NOT_ASKED (the answer of"))) return "The answer to a review of this change was lost and may have been a rejection: it cannot be merged. Close the PR. Only a changed diff is reviewed anew, the same change under no commit, PR or task."
      if (e.host === "disabled") return "The merge host is not enabled or not running, so it reviews nothing: enable it, or merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main)."
      if (e.host === "paused") return "Agents are paused: the merge host reviews this head when they are resumed."
      return "Waiting for the merge host's own reviews of this head."
    case "merge_review_rejected": return "A reviewer rejected this head or the same change: it cannot be merged. Close the PR. Only a changed diff is reviewed anew, the same change under no commit, PR or task."
    case "merge_review_interrupted": return "Another review of this commit or of the same change is under way, or its answer was lost and may have been a rejection. If this stays for 15 minutes: close the PR. Only a changed diff is reviewed anew, the same change under no commit, PR or task."
    case "merge_review_changed": return "The task's objective, criteria or PR changed after the review: restore them, or close the PR and continue in a new task."
    default: return "The merge authority records cannot be read."
  }
}

/** Said when reviewProblem is null and nothing is authorized yet: the next step is the founder's. */
export const READY_NOW = "Both reviews approved this head. To merge it, type the head below and press Authorize merge."

/** The finding a "main changed" warning is about (app/main_watch.py: the commit, and when it was found), so exactly that one
 *  can be acknowledged; null for any other item. */
export const mainChange = (evidence: unknown): { commit: string; found: number } | null => {
  const m = typeof evidence === "string" ? /^main_change ([0-9a-f]{40}) ([0-9]{1,16})$/.exec(evidence) : null
  return m ? { commit: m[1], found: Number(m[2]) } : null
}

/** The checked commit and the head a "history does not lead back" warning names, so the founder can accept that head. */
export const mainBaseline = (evidence: unknown): { checked: string; head: string; found: number } | null => {
  const m = typeof evidence === "string" ? /^main_baseline ([0-9a-f]{40}) ([0-9a-f]{40}) ([0-9]{1,16})$/.exec(evidence) : null
  return m ? { checked: m[1], head: m[2], found: Number(m[3]) } : null
}

export type MainCall = { pr: number; head: string; outcome: "closed" | "other_base" | "late"; found: number }

/** The merge call and the outcome a warning names, so the founder can put exactly that one away. */
export const mainCall = (evidence: unknown): MainCall | null => {
  const m = typeof evidence === "string" ? /^main_call ([1-9][0-9]{0,8}) ([0-9a-f]{40}) (closed|other_base|late) ([0-9]{1,16})$/.exec(evidence) : null
  return m ? { pr: Number(m[1]), head: m[2], outcome: m[3] as MainCall["outcome"], found: Number(m[4]) } : null
}

/** What the founder confirms for each outcome, before it is sent. */
export const CALL_SEEN: Record<MainCall["outcome"], string> = {
  closed: "Do this only after you saw on GitHub that the PR is closed and not merged. The warning comes back if it is reopened, or if this merge call still completes.",
  other_base: "Do this only after you reviewed that merge on GitHub. A later push of it to main is still reported.",
  late: "Do this only after you reviewed that merge on GitHub, and reverted it there if you did not want it.",
}

export type MergeHostView = { state: MergeHostState | "UNKNOWN"; running: boolean | null; github_read: "ok" | "failed" | null }

/** The merge host's own heartbeat in one line. "disabled" and still running is what the setup check expects before enabling. */
export const hostLabel = (h: MergeHostView): string => {
  switch (h.state) {
    case "enabled": return h.github_read === "ok" ? "Enabled" : "Enabled; GitHub not read yet"
    case "paused": return "Paused with the agents"
    case "cooling": return "Waiting after a failed App authentication"
    case "github_unreadable": return "Cannot read GitHub"
    case "disabled": return h.running !== true ? "No heartbeat: not running, or busy for more than 3 minutes" : h.github_read === "ok" ? "Running, disabled; reads GitHub"
      : h.github_read === "failed" ? "Running, disabled; cannot read GitHub" : "Running, disabled; GitHub not read yet"
    default: return "Not reported"
  }
}

export const hostTone = (h: MergeHostView): Tone => {
  if (h.state === "enabled") return h.github_read === "ok" ? "success" : "warning"
  if (h.state === "github_unreadable") return "danger"
  return h.state === "disabled" && h.github_read !== "failed" ? "neutral" : "warning"
}

/** The panel's one line on what it is for now. */
export const mergeIntro = (head: string | null, unsettled: boolean): string => unsettled
  ? `An earlier merge of this task needs you (see Needs you).${head === null ? " No new merge can be authorized here." : ""}`
  : head === null ? "No head of this task is ready to merge." : "Authorizes the merge of exactly this head. The merge host merges nothing without it."

/** What the founder's last action here did. It is about one head: another head, or the end of the authorization, ends
 *  it. The outcome of a revocation stays when the task then has no ready head (a retired attempt). */
export interface MergeNote { text: string; head: string | null; until: string | null; stop?: unknown }      // stop: the Desk's switchProblem when it was said
export const liveNote = (n: MergeNote | null, head: string | null, now: number): string | null =>
  n !== null && (n.until === null ? n.head === head || head === null : n.head === head && Date.parse(n.until) > now) ? n.text : null

/** The live authorization the API reports, for a page that did not give it itself (a reload, another tab, a lost answer). Not while agents
 *  are paused, and not beside a failed action: both can have withdrawn it after this answer was read. */
export const reported = (e: MergeEvidence | null | undefined, head: string | null, paused: boolean, failed: boolean, now: number): string | null =>
  e && head !== null && e.head === head && e.authorized_until && !paused && !failed && Date.parse(e.authorized_until) > now
    ? `A merge of this head is authorized until ${when(e.authorized_until)}. Pausing agents, an API restart or Revoke withdraws it.` : null

/** A pause withdraws every unused authorization, also one that then fails (`stop` is another by then), so the note about one is
 *  over for good, also after a resume. */
export const afterPause = (n: MergeNote | null, paused: boolean, stop: unknown): MergeNote | null => (n?.until && (paused || n.stop !== stop) ? null : n)

/** A revocation that failed, or an action whose outcome is unknown, leaves nothing that an earlier note could still claim. */
export const afterFailure = (n: MergeNote | null, kind: "authorize" | "revoke", unknown: boolean): MergeNote | null =>
  kind === "revoke" || unknown ? null : n

export const mergeBody = (head: string, typed: string, minutes = 15) => ({ head_sha: head, typed_head: typed.trim(), minutes })

export type MergeHostState = "enabled" | "disabled" | "paused" | "cooling" | "github_unreadable"
export interface MergeGrant { task: string; state: string; head_sha: string; expires_at: string; executor: MergeHostState }

/** What happens next, said after the grant, from the merge host's own reported state (never assumed). */
export const nextStep = (g: Pick<MergeGrant, "executor" | "expires_at">): string => {
  const until = `Merge authorized until ${when(g.expires_at)}. Pausing agents or an API restart withdraws it earlier`
  switch (g.executor) {
    case "enabled": return `${until}. The merge host tries it on its next passes, usually within a minute; a refusal is shown under Needs you.`
    case "paused": return `${until}. The merge host has not yet seen that agents run again; it tries the merge once it does, usually within a minute.`
    case "cooling": return `${until}. The merge App failed to authenticate; the host retries in a few minutes.`
    case "github_unreadable": return `${until}. The merge host cannot read GitHub: nothing merges until it can.`
    default: return `${until}. The merge host is not enabled or not running (or busy for more than 3 minutes): enable it, or merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main).`
  }
}

export const revokeTitle = (taskKey: string, r: { revoked: boolean }): string =>
  r.revoked ? `${taskKey}: merge authorization revoked` : `${taskKey}: nothing to revoke`

const ATTEMPTS: readonly (string | null)[] = [null, "IN_FLIGHT", "UNRESOLVED", "RETIRED", "MERGED_UNRECORDED", "MERGED", "NOT_MERGED"]

/** What a revocation did (POST /tasks/{key}/merge/revoke). A call already in flight finished before the revocation
 *  landed (they serialize on the grant); its outcome is GitHub's, so it is reported, never assumed. UNKNOWN: the API
 *  could not read the attempt after the revocation. */
export const revokeOutcome = (r: { revoked: boolean; attempt: string | null }): string =>
  !ATTEMPTS.includes(r.attempt)
    ? `${r.revoked ? "Merge authorization revoked" : "No live merge authorization was found"}. Whether a merge had already started could not be read: check the PR on GitHub and Needs you.`
    : !r.revoked && r.attempt !== "IN_FLIGHT" && r.attempt !== "UNRESOLVED" ? "Nothing to revoke: no live merge authorization for this task."
    : r.attempt === null ? "Merge authorization revoked before any merge started."
    : r.attempt === "IN_FLIGHT" || r.attempt === "UNRESOLVED"
      ? "The grant was already spent: a merge call not yet made will not be made; one already made is settled from GitHub, and shown under Needs you until it is."
    : r.attempt === "RETIRED"
      ? "Merge attempt retired: this task is abandoned and accepts no new merge authorization. Continue in a new task and do not reopen the PR; a late merge is still shown under Needs you."
    : r.attempt === "MERGED_UNRECORDED" ? "Handed to your merge review: GitHub shows it merged, and it is held as not recorded."
    : r.attempt === "MERGED" ? "Revoked after the merge had already completed on GitHub."
    : "Revoked; the merge was not made."
