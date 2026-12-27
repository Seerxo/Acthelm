// What "Resolve incident" sends (POST /incidents/{key}/resolve). The API refuses a root cause or a resolution shorter
// than 10 characters and any text over 4000 (app/schemas.py IncidentResolve), so the Desk does not offer to send one.
export const MIN_TEXT = 10

export interface ResolveBody { root_cause: string; resolution: string; learning?: string; status: "RESOLVED"; resolved_by: string }

export const MAX_TEXT = 4000

/** Lengths as the API counts them: code points, not UTF-16 units. */
const fits = (s: string, min = MIN_TEXT): boolean => { const n = [...s].length; return n >= min && n <= MAX_TEXT }

/** The request, or null while a text is too short or too long. An empty lesson is not sent. */
export function resolveBody(rootCause: string, resolution: string, lesson: string): ResolveBody | null {
  const root_cause = rootCause.trim(), fix = resolution.trim(), learning = lesson.trim()
  if (!fits(root_cause) || !fits(fix) || !fits(learning, 0)) return null
  return { root_cause, resolution: fix, ...(learning && { learning }), status: "RESOLVED", resolved_by: "founder" }
}
