// The goals and the one form that creates or edits them. lib/goals.ts decides what may be sent; a refusal by the API is
// shown in its own words and keeps what was typed.
import { useState, type ComponentProps } from "react"
import { ChevronRight, Plus } from "lucide-react"
import { UNKNOWN, type Goal } from "@/lib/api"
import { blocked, effect, goalBody, goalForm, GOAL_STATUS, isClosedGoal, NO_SERIES, readAs, seriesOptions, standing, warnings, type GoalForm, type UnitProjects } from "@/lib/goals"
import { humanize } from "@/lib/format"
import { useReturnFocus } from "@/lib/return-focus"
import { useData, useDesk } from "@/state"
import { Calm, ListRow, Status } from "@/components/desk"
import { Pick } from "@/pages/tasks"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"

const FIELD = "grid content-start gap-1.5 text-[13px] font-medium"

function GoalDialog({ g, unit, onClose }: { g: Goal | null; unit?: UnitProjects; onClose: () => void }) {
  const d = useData()
  const { act } = useDesk()
  const returnFocus = useReturnFocus()
  const [start] = useState(g)                    // compared with what the form opened with, not with a later read
  const [f, setF] = useState(() => goalForm(g, unit))
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const set = (k: keyof GoalForm) => (v: string) => setF(x => ({ ...x, [k]: v }))
  const body = goalBody(f, start, reason, unit), why = blocked(f, start, unit), warn = why ? [] : warnings(f)   // what cannot be saved has one reason, not two
  const projects = unit ?? d.catalog?.projects ?? []
  const remeasured = start?.selector != null && f.series !== goalForm(start).series
  const submit: ComponentProps<"form">["onSubmit"] = async e => {
    e.preventDefault()
    if (!body || busy) return
    setBusy(true); setRefused(null)
    const ok = await act(start ? `/goals/${start.id}` : "/goals", body, start ? "Goal saved" : "Goal recorded", setRefused, start ? "PATCH" : "POST")
    setBusy(false)
    if (ok) onClose()
  }
  return (
    <Dialog open onOpenChange={o => { if (!o && !busy) onClose() }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl" onCloseAutoFocus={returnFocus} showCloseButton={!busy}>
        <form onSubmit={submit} className="grid gap-5">
          <DialogHeader>
            <DialogTitle>{start ? "Edit goal" : "New goal"}</DialogTitle>
            <DialogDescription>{start ? `Goal ${start.id}${start.project ? ` · project ${start.project}` : " · no project"}. The project of a goal cannot be changed.`
              : "An outcome to work towards. Its project cannot be changed later."}</DialogDescription>
          </DialogHeader>
          <fieldset disabled={busy} className="grid min-w-0 gap-4">
            <label className={FIELD}>Title<Input value={f.title} onChange={e => set("title")(e.target.value)} className="font-normal" autoFocus={!start} /></label>
            <label className={FIELD}>Why it matters (optional)<Textarea value={f.description} onChange={e => set("description")(e.target.value)} rows={2} className="max-h-40 font-normal" /></label>
            <Pick label="Measured by" value={f.series} onChange={set("series")} none="Nothing yet" options={seriesOptions(d.portfolio ?? [], goalForm(start).series)} />
            <label className={FIELD}>What is measured, in words<Input value={f.metric} onChange={e => set("metric")(e.target.value)} placeholder="e.g. Videos on the channel" className="font-normal" /></label>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className={FIELD}>Start value<Input value={f.baseline} onChange={e => set("baseline")(e.target.value)} className="font-normal" /><span className="text-xs font-normal text-muted-foreground">{readAs(f.baseline, start?.baseline ?? null)}</span></label>
              <label className={FIELD}>Target<Input value={f.target} onChange={e => set("target")(e.target.value)} className="font-normal" /><span className="text-xs font-normal text-muted-foreground">{readAs(f.target, start?.target ?? null)}</span></label>
              <label className={FIELD}>Deadline (optional)<Input type="date" max="9999-12-31" value={f.deadline} onChange={e => set("deadline")(e.target.value)} className="font-normal" /><span className="text-xs font-normal text-muted-foreground">{f.deadline && "End of that day, UTC"}</span></label>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <Pick label="Status" value={f.status} onChange={set("status")} options={GOAL_STATUS.map(s => [s, humanize(s)])} />
              <Pick label="Priority" value={f.priority} onChange={set("priority")} options={["P0", "P1", "P2", "P3", "P4"].map(p => [p, p])} />
              {!start && <Pick label="Project" value={f.project} onChange={set("project")} none={unit ? "Choose a project" : "None"} options={projects.map(p => [p.key, p.name])} />}
            </div>
            <p className="text-[13px] text-muted-foreground">{effect(f, g?.open_tasks ?? 0)}</p>
            {remeasured && <p className="text-[13px] text-warning">{f.series === NO_SERIES ? "Without a measurement no progress is shown." : "Progress is then counted on the new measurement."} An experiment linked to this goal cannot be approved, started or accepted once its measurement changed.</p>}
            {warn.length > 0 && <ul className="grid gap-1 text-[13px] text-warning [overflow-wrap:anywhere]">{warn.map(w => <li key={w}>{w}</li>)}
              {f.status === "ACTIVE" && <li>Until that is corrected, Company OS cannot evaluate this goal and will ask you to repair it.</li>}</ul>}
            {start && <label className={FIELD}>Reason (optional, kept in the record)<Input value={reason} onChange={e => setReason(e.target.value)} className="font-normal" /></label>}
          </fieldset>
          {why && f.title.trim() !== "" && <p className="text-[13px] text-muted-foreground">{why}</p>}
          {refused && <p role="alert" className="text-[13px] text-destructive [overflow-wrap:anywhere]">The API did not confirm this: {refused}{!start && refused.includes(UNKNOWN) && " Look for it in the goal list first: a second try can create it twice."}</p>}
          <DialogFooter><Button type="submit" disabled={busy || !body} className="h-10 px-4">{busy ? "Saving…" : start ? "Save goal" : "Create goal"}</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** On a unit's page the new goal belongs to that unit; a unit without a project cannot have one. */
export function NewGoal({ unit }: { unit?: UnitProjects }) {
  const [open, setOpen] = useState(false)
  const d = useData()
  if (!d.goals || unit?.length === 0) return null     // an older API has no list to show the new goal in
  return <><Button size="sm" variant="outline" className="h-9" onClick={() => setOpen(true)}><Plus />New goal</Button>
    {open && <GoalDialog g={null} unit={unit} onClose={() => setOpen(false)} />}</>
}

function Rows({ goals, onOpen }: { goals: Goal[]; onOpen: (g: Goal) => void }) {
  return <ul className="grid grid-cols-1" aria-label="Goals">{goals.map(g => (
    <li key={g.id} className="min-w-0"><ListRow onClick={() => onOpen(g)}>
      <div className="grid min-w-0 flex-1 gap-0.5 text-left"><span className="font-medium break-words">{g.title}</span>
        <span className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{g.priority} · {standing(g)} · target {g.target}{g.deadline && ` · by ${goalForm(g).deadline}`}</span></div>
      <Status value={g.status} />
    </ListRow></li>))}</ul>
}

export function GoalList({ goals }: { goals: Goal[] }) {
  const [editing, setEditing] = useState<Goal | null>(null)
  const open = goals.filter(g => !isClosedGoal(g)), closed = goals.filter(isClosedGoal)
  return <>
    {open.length ? <Rows goals={open} onOpen={setEditing} /> : <Calm title="No open goal">Set a goal so work is measured against an outcome.</Calm>}
    {closed.length > 0 && <Collapsible>
      <CollapsibleTrigger className="group flex min-h-9 items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground">
        <ChevronRight className="size-4 transition-transform group-data-[state=open]:rotate-90" />Closed goals <span className="num">{closed.length}</span></CollapsibleTrigger>
      <CollapsibleContent><Rows goals={closed} onOpen={setEditing} /></CollapsibleContent>
    </Collapsible>}
    {editing && <GoalDialog key={editing.id} g={editing} onClose={() => setEditing(null)} />}
  </>
}
