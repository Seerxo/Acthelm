// The three founder controls the Desk adds on existing routes (verified founder only; the API decides and its refusal is
// shown as returned): Close (POST /tasks/{key}/status CANCELLED), Accept Stage C host (POST /stage-c/acceptance) and
// issue a standing Stage C grant (POST /stage-c/standing). Pure rules here, tested in founder-actions.test.ts.
import type { Standing } from "./stage-c"

/** Already closed: DONE, CANCELLED and FAILED are terminal (changing them back is not a Desk action). */
const TERMINAL = ["DONE", "CANCELLED", "FAILED"]

export const canOfferClose = (status: string) => !TERMINAL.includes(status)

/** What closing a task released to Stage C means, before the founder confirms. */
export function closeNote(released: boolean): string | null {
  return released
    ? "This task was released to Stage C. Closing it here withdraws the handoff: Stage C stops it at its next step and confirms on its next read. Handoffs shows the withdrawal as PENDING until Stage C confirms it, then CONFIRMED."
    : null
}

export const closeBody = (taskKey: string) =>
  ({ status: "CANCELLED", actor: "founder", reason: `Closed from Founder Desk (${taskKey})` })

/** Offered whenever the API does not report a valid acceptance for the deployed commit (the API re-checks everything). */
export const canOfferAcceptance = (valid: boolean | null | undefined) => valid !== true

/** Offered when no standing grant is active; never next to a live one (revoke first). */
export const canOfferStanding = (s: Standing | null | undefined) => s === null || (!!s && s.status !== "ACTIVE")

// A repository-relative file path: no absolute path, no "..", no glob, no backslash, at most 200 characters. The API
// re-checks every path against the allowed Stage C files; this only refuses what can never be one.
const PATH = /^(?!\/)(?!.*(?:^|\/)\.\.(?:\/|$))[A-Za-z0-9._\-/]{1,200}$/

export type StandingForm = { ok: true; body: { paths: string[]; days: number; max_per_day: number } } | { ok: false; error: string }

export function standingRequest(pathsText: string, days: number, maxPerDay: number): StandingForm {
  const paths = [...new Set(pathsText.split(/[\n,]/).map(p => p.trim()).filter(Boolean))]
  if (paths.length < 1 || paths.length > 20) return { ok: false, error: "Name 1 to 20 files." }
  const bad = paths.find(p => !PATH.test(p) || p.endsWith("/"))
  if (bad !== undefined) return { ok: false, error: `Not a repository file path: ${bad.slice(0, 80)}` }
  if (!Number.isInteger(days) || days < 1 || days > 7) return { ok: false, error: "Days must be 1 to 7." }
  if (!Number.isInteger(maxPerDay) || maxPerDay < 1 || maxPerDay > 3) return { ok: false, error: "Runs per day must be 1 to 3." }
  return { ok: true, body: { paths, days, max_per_day: maxPerDay } }
}
