// A code task from the Desk: the founder names the files it may change. It is recorded in BACKLOG: creating it runs
// nothing. It can start once it is READY, which needs a Stage C authorization that covers it: one for this task
// (AuthorizeStageC) or a standing one. The API checks everything again (main.py _code_context).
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
  return { agent: "developer", project: choice.project, risk_level: "LOW", code_paths: paths }
}

export const NONE = "none"  // Radix Select cannot hold "": the sentinel means "not attached"
export interface TaskForm { title: string; text: string; objective: string; success: string; unit: string; project: string
  goal: string; agent: string; priority: string; risk: string }

/** The request for what the form shows. A code task hides "More options": nothing typed there before goes with it. */
export function taskBody(f: TaskForm, code: ReturnType<typeof codeFields>) {
  const success_criteria = f.success.trim() || undefined
  if (code !== null) return { text: f.text, priority: "P2", success_criteria, ...code }
  const opt = (v: string) => (v === NONE ? undefined : v)
  return {
    text: f.text, agent: f.agent, priority: f.priority, risk_level: f.risk, title: f.title.trim() || undefined,
    objective: f.objective.trim() || undefined, success_criteria, business_unit: opt(f.unit), project: opt(f.project),
    goal: f.goal === NONE ? undefined : Number(f.goal),
  }
}
