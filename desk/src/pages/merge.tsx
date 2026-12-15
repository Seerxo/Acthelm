// C6 merge authority panel for ONE Stage C task: shown only while the task is READY_TO_MERGE. The founder types the exact
// head again; POST /tasks/{key}/merge records a short-lived grant for that head and the Stage C worker's executor merges.
// Mounted by the task detail: <MergePanel taskKey={t.key} context={t.context} />.
import { useState } from "react"
import { toast } from "sonner"
import { api, ApiError } from "@/lib/api"
import { canAuthorize, mergeBody, nextStep, readyHead, type MergeGrant } from "@/lib/merge"
import { Muted, Panel } from "@/components/desk"
import { Button } from "@/components/ui/button"

export function MergePanel({ taskKey, context }: { taskKey: string; context: unknown }) {
  const head = readyHead(context)
  const [typed, setTyped] = useState("")
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  if (head === null) return null
  const authorize = async () => {
    if (!canAuthorize(head, typed) || busy) return
    setBusy(true); setError(null)
    try {
      const g = await api<MergeGrant>(`/tasks/${taskKey}/merge`, mergeBody(head, typed))
      setDone(nextStep(g)); toast.success(`${taskKey} merge authorized`)
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not reach the API") } finally { setBusy(false) }
  }
  return (
    <Panel title="Merge" description="Authorizes the merge of exactly this head. Nothing merges without it.">
      <p className="font-mono text-xs break-all">{head}</p>
      {done ? <p className="text-[13px] text-muted-foreground">{done}</p> : <div className="grid gap-2">
        <label htmlFor="merge-typed" className="text-xs font-medium">Type the exact head to confirm</label>
        <input id="merge-typed" className="rounded-md border border-border bg-background p-2 font-mono text-xs" value={typed}
          onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
        <div><Button size="sm" disabled={busy || !canAuthorize(head, typed)} onClick={authorize}>Authorize merge</Button></div>
        <Muted>The merge is refused unless the independent review, CI on this exact head and the delivery evidence all hold.</Muted>
      </div>}
      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
    </Panel>
  )
}
