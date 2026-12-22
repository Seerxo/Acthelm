// A code task from the Desk: the founder names the files it may change. It is recorded in BACKLOG and runs nothing until
// the founder authorizes it (AuthorizeStageC) and marks it READY. The API checks everything again (main.py _code_context).
export interface CodeChoice { project: string; files: string[] }

/** The project code tasks belong to and its files, or null when the backend offers none (or more than one project). */
export function codeChoice(codeFiles: Record<string, string[]> | undefined): CodeChoice | null {
  const all = Object.entries(codeFiles ?? {})
  return all.length === 1 && all[0][1].length ? { project: all[0][0], files: all[0][1] } : null
}

/** The fields a code task adds to the request, or null while it is incomplete. */
export function codeFields(choice: CodeChoice | null, picked: string[], success: string) {
  const paths = choice ? choice.files.filter(f => picked.includes(f)) : []
  if (!choice || !paths.length || success.trim().length < 10) return null
  return { agent: "developer", project: choice.project, business_unit: undefined, goal: undefined, risk_level: "LOW", code_paths: paths }
}
