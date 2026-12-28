// What the goal form shows and sends (POST /goals, PATCH /goals/{id}; both are the founder's only). An edit sends only the
// fields that changed. The API decides; app/goals.py says when a goal can be evaluated, and `readNumber` reads the same way.
import type { Goal, Unit } from "./api"

export const NO_SERIES = "none"
export const CLOSED_GOAL = ["ACHIEVED", "MISSED", "ABANDONED"]
export const GOAL_STATUS = ["PROPOSED", "ACTIVE", ...CLOSED_GOAL]
export const isClosedGoal = (g: { status: string }) => CLOSED_GOAL.includes(g.status)

export interface GoalForm {
  title: string; description: string; metric: string; baseline: string; target: string
  deadline: string; priority: string; status: string; project: string; series: string
}
type Selector = { subject: string; metric: string; window?: string; source?: string }

/** The projects of the business unit whose page the form was opened from: the new goal must belong to one of them. */
export type UnitProjects = { key: string; name: string }[]

/** One measured series as a stable option value. */
const seriesKey = (s: Selector) => JSON.stringify([s.subject, s.metric, s.window ?? "", s.source ?? ""])
const selectorOf = (key: string): Selector => {
  const [subject, metric, window, source] = JSON.parse(key) as string[]
  return { subject, metric, window, ...(source ? { source } : {}) }
}
/** The stored end of day is UTC; the viewer's zone must not move the date. */
const day = (iso: string | null) => (iso ? new Date(iso).toISOString().slice(0, 10) : "")

export const goalForm = (g: Goal | null, unit?: UnitProjects): GoalForm => g === null
  ? { title: "", description: "", metric: "", baseline: "", target: "", deadline: "", priority: "P2", status: "PROPOSED", project: unit?.length === 1 ? unit[0].key : NO_SERIES, series: NO_SERIES }
  : { title: g.title, description: g.description ?? "", metric: g.metric, baseline: g.baseline ?? "", target: g.target, deadline: day(g.deadline),
      priority: g.priority, status: g.status, project: g.project ?? NO_SERIES, series: g.selector ? seriesKey(g.selector) : NO_SERIES }

/** What can measure a goal: the series the Desk state carries (the newest 60 of each unit), but not single videos. The goal's own stays listed even
 *  when nothing reports it any more. [value, label] */
export function seriesOptions(units: Unit[], current: GoalForm["series"] = NO_SERIES): [string, string][] {
  const out = new Map<string, string>()
  for (const u of units) for (const m of u.metrics) {
    if (m.subject.startsWith("youtube:") && m.subject !== "youtube:channel") continue
    out.set(seriesKey(m), `${u.name}: ${m.metric.replaceAll("_", " ")}${m.window ? ` · ${m.window}` : ""} (${m.source}, now ${m.value})`)
  }
  if (current !== NO_SERIES && !out.has(current)) {
    const s = selectorOf(current)
    out.set(current, `${s.subject}: ${s.metric}${s.window ? ` · ${s.window}` : ""} (${s.source ?? "source not fixed"}; the current choice)`)
  }
  return [...out].sort((a, b) => a[1].localeCompare(b[1]))
}

/** Python's str.strip: unlike trim() it also takes U+001C to U+001F and U+0085, and leaves U+FEFF. */
const strip = (text: string) => text.replace(/^(?:[^\S\ufeff]|[\x1c-\x1f\x85])+|(?:[^\S\ufeff]|[\x1c-\x1f\x85])+$/g, "")
/** Python's float() takes the decimal digits of every script. Unicode keeps each set 0 to 9 in one run, so the place in the run is the digit. */
const latinDigits = (text: string) => text.replace(/\p{Nd}/gu, d => {
  let before = 0
  while (/\p{Nd}/u.test(String.fromCodePoint(d.codePointAt(0)! - before - 1))) before++
  return String(before % 10)
})

/** The number app/goals.py `number` reads, or null. Both drop every comma and underscore first: "1__0" is 10, "39,98" is 3998
 *  (see `unclear`). goal-numbers.json is the test table of both. */
export function readNumber(text: string): number | null {
  const plain = latinDigits(strip(text.replace(/[,_]/g, "")))
  return /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(plain) && Number.isFinite(Number(plain)) ? Number(plain) : null
}

/** A number whose comma does not group thousands (goals.py `unclear`): the API refuses it when it is entered, a stored one stays. */
export const unclear = (text: string) => text.includes(",") && !/^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$/.test(strip(text)) && readNumber(text) !== null

/** Why the goal could not be evaluated as typed; it can still be saved. Only a measured goal needs numbers. */
export function warnings(f: GoalForm): string[] {
  if (f.series === NO_SERIES) return []
  const from = readNumber(f.baseline), to = readNumber(f.target)
  const unread = (what: string, text: string) => `${what} ${text.trim() ? `“${text.trim()}” cannot be read as a number` : "is empty"}. Write it like 39.98 or 12,400.`
  return [...(from === null ? [unread("The start value", f.baseline)] : []), ...(to === null ? [unread("The target", f.target)] : []),
    ...(from !== null && from === to ? ["The start value and the target are the same."] : [])]
}

/** The hint under a number: how the API reads it. Nothing for a newly typed unclear one, which the API refuses. */
export function readAs(text: string, stored: string | null): string {
  const n = readNumber(text)
  return text.trim() === "" || n === null || (unclear(text) && strip(text) !== strip(stored ?? "")) ? "" : `Read as ${n}`
}

/** What the API would refuse, in the founder's words; null = it can be sent. */
export function blocked(f: GoalForm, g: Goal | null, unit?: UnitProjects): string | null {
  const n = (t: string) => [...t.trim()].length
  if (n(f.title) < 3 || n(f.title) > 300) return "The title needs 3 to 300 characters."
  if (n(f.metric) < 2 || n(f.metric) > 200) return "Say in 2 to 200 characters what is measured."
  if (n(strip(f.target)) < 1 || n(f.target) > 100 || n(f.baseline) > 100) return "The target is required; it and the start value take up to 100 characters."
  const was = goalForm(g)
  const odd = [["start value", f.baseline, was.baseline], ["target", f.target, was.target]].find(([, now, old]) => unclear(now) && (g === null || strip(now) !== strip(old)))
  if (odd) return `The ${odd[0]} “${odd[1].trim()}” is unclear: a comma only groups thousands. Write it like 39.98 or 12,400.`
  if (g === null && unit && f.project === NO_SERIES) return "Choose the project of this business unit that the goal belongs to; it cannot be changed later."
  const activates = f.status === "ACTIVE" && (g?.status !== "ACTIVE" || f.series !== goalForm(g).series)
  if (activates && f.series === NO_SERIES) return "An active goal needs something that measures it. Choose it under “Measured by”, or keep the goal PROPOSED."
  return null
}

const value: { [K in keyof GoalForm]: (f: GoalForm) => [string, unknown] } = {
  title: f => ["title", f.title.trim()], description: f => ["description", f.description.trim() || null], metric: f => ["metric", f.metric.trim()],
  baseline: f => ["baseline", strip(f.baseline) || null], target: f => ["target", strip(f.target)],     // the text that was judged
  deadline: f => ["deadline", f.deadline ? `${f.deadline}T23:59:59+00:00` : null], priority: f => ["priority", f.priority], status: f => ["status", f.status],
  project: f => ["project", f.project === NO_SERIES ? null : f.project], series: f => ["selector", f.series === NO_SERIES ? null : selectorOf(f.series)],
}

/** The request body, or null when nothing may be sent (refused by the API, or an edit that changes nothing). */
export function goalBody(f: GoalForm, g: Goal | null, reason = "", unit?: UnitProjects): Record<string, unknown> | null {
  if (blocked(f, g, unit)) return null
  const was = goalForm(g)
  const same = (k: keyof GoalForm, x: GoalForm) => (k === "baseline" || k === "target" ? strip(x[k]) : x[k].trim())
  const keys = (Object.keys(value) as (keyof GoalForm)[]).filter(k => g === null || (k !== "project" && same(k, f) !== same(k, was)))
  if (!keys.length) return null
  return { ...Object.fromEntries(keys.map(k => value[k](f))), ...(reason.trim() ? { reason: reason.trim() } : {}) }
}

/** What the chosen status does, as app/business_reconciler.py and POST /tasks do it. */
export function effect(f: GoalForm, openTasks: number): string {
  const left = openTasks === 0 ? "" : openTasks === 1 ? " Its unfinished task stays open; cancel it if it is no longer needed."
    : ` Its ${openTasks} unfinished tasks stay open; cancel those no longer needed.`
  if (f.status === "PROPOSED") return `Company OS does not check it and opens no work for it on its own.${left}`
  if (f.status === "ACTIVE") return f.series === NO_SERIES ? "Nothing measures it, so Company OS cannot check it and opens no work for it on its own."
    : "Company OS checks it regularly while agents are running. It can open a task when the goal has no work, falls well behind the pace its deadline needs, loses its reading or reaches its target."
  return `Company OS stops checking it, and no new task can be attached to it by hand.${left}`
}

/** One line for the list: where the goal stands, or why that is not known. */
export function standing(g: Goal): string {
  if (!g.selector) return "Not measured"
  if (g.issues.length) return "Cannot be evaluated: check its start value, target and measurement"
  if (!g.latest) return "No verified reading"
  // 99.6% is not there yet: 100% only when the target is reached.
  const pct = g.progress === null ? "" : ` · ${g.progress < 1 ? Math.min(99, Math.round(g.progress * 100)) : Math.round(g.progress * 100)}% of the way`
  return `Now ${g.latest.value}${g.latest.unit ? ` ${g.latest.unit}` : ""}${pct}${g.freshness === "STALE" ? " · old reading" : ""}`
}
