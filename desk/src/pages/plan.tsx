// C3 objective planner panel for ONE task (GET/POST /tasks/{key}/plan; Release = the founder-only POST /tasks/{key}/handoff). The
// backend owns every rule; this panel parses the stable plan.v1 shape (lib/plan.ts), offers "Request plan" before a
// plan exists and "Release" only for a subtask the API marked releasable, and shows the API's refusal verbatim.
// Mounted by the task detail view: <PlanPanel taskKey={task.key} />.
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { api, ApiError } from "@/lib/api"
import { awaitingGrant, canRelease, canRequestPlan, GRANT_STEP, parsePlan, parseScope, RELEASE_NOTE, releaseDigest, releaseView, stateLine, type Plan } from "@/lib/plan"
import type { TaskDetail } from "@/lib/api"
import { Muted, Panel, PanelEmpty, Status } from "@/components/desk"
import { Button } from "@/components/ui/button"

const message = (e: unknown) => e instanceof ApiError ? e.message : "Could not reach the API"

export function PlanPanel({ taskKey, onChange }: { taskKey: string; onChange?: () => void }) {
  const [plan, setPlan] = useState<Plan | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [scope, setScope] = useState("")
  const [busy, setBusy] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)

  const accept = (raw: unknown) => {
    const p = parsePlan(raw)
    if (!p) { setError("The API returned an unreadable plan; reload."); return }
    setPlan(p); setError(null)
  }
  const read = useCallback(async () => {
    try { accept(await api<unknown>(`/tasks/${taskKey}/plan`)) } catch (e) { setError(message(e)) }
  }, [taskKey])
  useEffect(() => { void read() }, [read])

  const request = async () => {
    setBusy("plan")
    try { accept(await api<unknown>(`/tasks/${taskKey}/plan`, { paths: parseScope(scope) })); onChange?.() }
    catch (e) { setError(message(e)) } finally { setBusy(null) }
  }
  const release = async (key: string) => {
    setBusy(key); setConfirming(null)
    try {
      // The digest of the task as stored now: the API refuses (409) if it changed since.
      const task = await api<TaskDetail>(`/tasks/${key}`)
      await api<unknown>(`/tasks/${key}/handoff`, { source_sha256: await releaseDigest(releaseView(task)) })
      toast.success(`${key} released to Stage C`)
      await read(); onChange?.()
    } catch (e) { setError(`${key}: ${message(e)}`) } finally { setBusy(null) }
  }

  return (
    <Panel title="Plan" description="Splits this objective into ordered code subtasks. Nothing runs until you release each one.">
      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
      {!plan ? (error ? null : <Muted>Loading plan</Muted>) : <>
        <p className="text-[13px] text-muted-foreground">{stateLine(plan)}</p>
        {canRequestPlan(plan) && (
          <div className="grid gap-2">
            <label className="text-xs font-medium" htmlFor="plan-scope">Allowed files or directories (one per line, directories end with /)</label>
            <textarea id="plan-scope" className="min-h-20 rounded-md border border-border bg-background p-2 font-mono text-xs"
              value={scope} onChange={e => setScope(e.target.value)} placeholder={"app/\ntests/"} />
            <div><Button size="sm" disabled={busy !== null || parseScope(scope).length === 0} onClick={request}>Request plan</Button></div>
          </div>
        )}
        {plan.subtasks.length === 0 && plan.state === "PLANNED" && <PanelEmpty title="No subtasks" />}
        <ol className="grid gap-2">
          {plan.subtasks.map(s => (
            <li key={s.key} className="grid gap-1 rounded-lg border border-border/70 px-3 py-2.5 text-sm">
              <div className="flex items-center justify-between gap-3">
                <span className="font-medium">{s.index ?? "?"}. {s.title} <Muted className="font-mono text-xs">{s.key}</Muted></span>
                <Status value={s.status} pill />
              </div>
              <p className="text-[13px] text-muted-foreground">{s.objective}</p>
              <p className="font-mono text-xs text-muted-foreground">writes: {s.paths.join(", ") || "none"}</p>
              {s.depends_on.length > 0 && (
                <p className="text-xs text-muted-foreground">after {s.depends_on.join(", ")}{s.blocked_by.length > 0 && <> (waiting for {s.blocked_by.join(", ")})</>}</p>
              )}
              {awaitingGrant(s) && <p className="text-xs text-muted-foreground">{GRANT_STEP}</p>}
              {canRelease(s) && (confirming === s.key ? (
                <div className="grid gap-1.5">
                  <p className="text-xs text-muted-foreground">{RELEASE_NOTE}</p>
                  <div className="flex gap-2">
                    <Button size="sm" disabled={busy !== null} onClick={() => release(s.key)}>Confirm release</Button>
                    <Button size="sm" variant="ghost" onClick={() => setConfirming(null)}>Cancel</Button>
                  </div>
                </div>
              ) : <div><Button size="sm" variant="outline" disabled={busy !== null} onClick={() => setConfirming(s.key)}>Release</Button></div>)}
            </li>
          ))}
        </ol>
      </>}
    </Panel>
  )
}
