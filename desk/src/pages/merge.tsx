// C6 merge authority panel for ONE Stage C task: shown while the task is READY_TO_MERGE, or while an earlier merge of it
// needs the founder (then only the revoke, which acknowledges it, is offered). The founder types the exact
// head again; POST /tasks/{key}/merge records a short-lived grant for that head and the merge host's executor merges.
// Mounted by the task detail: <MergePanel taskKey={t.key} context={t.context} />.
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { api, ApiError } from "@/lib/api"
import { canAuthorize, mergeBody, mergeNeedsYou, nextStep, readyHead, reviewProblem, revokeOutcome, type MergeEvidence, type MergeGrant } from "@/lib/merge"
import { Muted, Panel } from "@/components/desk"
import { Button } from "@/components/ui/button"
import { useDesk } from "@/state"

export function MergePanel({ taskKey, context }: { taskKey: string; context: unknown }) {
  const { data } = useDesk()
  const head = readyHead(context)
  const unsettled = mergeNeedsYou(data?.needs_you, taskKey)
  const [typed, setTyped] = useState("")
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [evidence, setEvidence] = useState<MergeEvidence | null>(null)
  const shown = head !== null || unsettled
  useEffect(() => {                                        // re-read with every Desk update; an old answer is never kept
    let live = true
    if (shown) api<MergeEvidence>(`/tasks/${taskKey}/merge`).then(e => { if (live) setEvidence(e) }, () => { if (live) setEvidence(null) })
    return () => { live = false }
  }, [taskKey, head, shown, data])
  if (!shown && done === null) return null
  const problem = reviewProblem(evidence, head)
  const judged = evidence?.reviews.find(r => r.contract)?.contract
  const revoke = async () => {
    if (busy) return
    setBusy(true); setError(null)
    try {
      const r = await api<{ revoked: boolean; attempt: string | null }>(`/tasks/${taskKey}/merge/revoke`, {})
      setDone(revokeOutcome(r)); toast.success(`${taskKey} merge authorization revoked`)
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not reach the API") } finally { setBusy(false) }
  }
  const authorize = async () => {
    if (head === null || problem !== null || !canAuthorize(head, typed) || busy) return
    setBusy(true); setError(null)
    try {
      const g = await api<MergeGrant>(`/tasks/${taskKey}/merge`, mergeBody(head, typed))
      setDone(nextStep(g)); toast.success(`${taskKey} merge authorized`)
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not reach the API") } finally { setBusy(false) }
  }
  return (
    <Panel title="Merge" description={head === null ? "An earlier merge of this task needs you (see Needs you). No new merge can be authorized here."
      : "Authorizes the merge of exactly this head. Nothing merges without it."}>
      {head !== null && <p className="font-mono text-xs break-all">{head}</p>}
      {evidence?.pr != null && <a className="text-xs underline" href={`https://github.com/Seerxo/Acthelm/pull/${evidence.pr}`} target="_blank" rel="noreferrer">PR #{evidence.pr} on GitHub</a>}
      {head !== null && <div className="grid gap-1 text-xs" aria-label="Merge host reviews">
        {evidence?.reviews.map(r => <div key={r.provider}><span className="font-medium">{r.provider}: {r.verdict ?? r.why ?? "no verdict yet"}</span>
          {r.findings?.map((f, i) => <p key={i} className="text-muted-foreground">{f}</p>)}</div>)}
        {evidence?.rejected_elsewhere.map(r => <div key={`${r.task}-${r.provider}`}><span className="font-medium">{r.provider} under {r.task}: {r.verdict ?? "unreadable verdict"}</span>
          {r.findings?.map((f, i) => <p key={i} className="text-muted-foreground">{f}</p>)}</div>)}
        {judged && <p className="text-muted-foreground">Reviewed against: {judged.objective} · {judged.success_criteria}</p>}
        {problem && <p className="text-destructive">{problem}</p>}
      </div>}
      {evidence?.calls.map(c => <p key={c.head} className="text-xs text-muted-foreground">Merge call for {c.head.slice(0, 12)}: {c.state}{c.by ? ` by ${c.by}` : ""}</p>)}
      {done ? <p className="text-[13px] text-muted-foreground">{done}</p> : head !== null && <div className="grid gap-2">
        <label htmlFor="merge-typed" className="text-xs font-medium">Type the exact head to confirm</label>
        <input id="merge-typed" className="rounded-md border border-border bg-background p-2 font-mono text-xs" value={typed}
          onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
        <div><Button size="sm" disabled={busy || problem !== null || !canAuthorize(head, typed)} onClick={authorize}>Authorize merge</Button></div>
        <Muted>The merge is refused unless the independent review, CI on this exact head and the delivery evidence all hold.</Muted>
      </div>}
      {/* Always offered: withdrawing authority is the safe direction, and the API says what it found. */}
      <div><Button size="sm" variant="outline" disabled={busy} onClick={revoke}>Revoke merge authorization</Button></div>
      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
    </Panel>
  )
}
