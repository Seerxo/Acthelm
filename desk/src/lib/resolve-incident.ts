// What "Resolve incident" sends (POST /incidents/{key}/resolve). The API refuses a root cause or a resolution shorter
// than 10 characters (app/schemas.py IncidentResolve), so the Desk does not offer to send one.
export const MIN_TEXT = 10

export interface ResolveBody { root_cause: string; resolution: string; learning?: string; status: "RESOLVED"; resolved_by: string }

/** Length as the API counts it: code points, not UTF-16 units. */
const long = (s: string): boolean => [...s].length >= MIN_TEXT

/** The request, or null while the root cause or the resolution is too short. An empty lesson is not sent. */
export function resolveBody(rootCause: string, resolution: string, lesson: string): ResolveBody | null {
  const root_cause = rootCause.trim(), fix = resolution.trim(), learning = lesson.trim()
  if (!long(root_cause) || !long(fix)) return null
  return { root_cause, resolution: fix, ...(learning && { learning }), status: "RESOLVED", resolved_by: "founder" }
}
