// "Accept result" and "Cancel task" on the task detail. lib/close-task.ts decides when each is offered and what is sent;
// a refusal by the API is shown in its own words, and nothing is shown as closed before it answers.
import { useEffect, useState } from "react"
import { Check, Loader2, X } from "lucide-react"
import { api, refusal, type TaskDetail } from "@/lib/api"
import { acceptBody, cancelBody, closeOffer, grantHolds, hasResult, isCodeTask } from "@/lib/close-task"
import { mergeNeedsYou } from "@/lib/merge"
import { parseStageC } from "@/lib/stage-c"
import { useDesk } from "@/state"
import { Confirm } from "@/components/detail"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"

const Note = ({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) => (
  <label className="grid gap-1.5"><span>{label}</span>
    <Textarea value={value} onChange={e => onChange(e.target.value)} className="max-h-40" /></label>
)

export function CloseTask({ t }: { t: TaskDetail }) {
  const { act, data } = useDesk()
  const [note, setNote] = useState("")
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const offer = closeOffer(t, mergeNeedsYou(data?.needs_you, t.key))
  const offered = offer.accept || offer.cancel
  // A code task may hold a live Stage C authorization, which its detail does not say: read again with every Desk update.
  const code = isCodeTask(t)
  const [held, setHeld] = useState<string | null>("Checking its Stage C authorization…")
  useEffect(() => {
    if (!code || !offered) return
    let live = true
    api<unknown>("/stage-c/state").then(raw => { if (live) setHeld(grantHolds(parseStageC(raw).authorizations.one_task, t.key, Date.now())) },
      e => { if (live) setHeld(`Its Stage C authorization could not be read: ${refusal(e)}`) })
    return () => { live = false }
  }, [code, offered, t.key, data])
  const why = offer.why ?? (offered && code ? held : null)
  const send = (body: object | null, done: string) => {
    if (!body || busy) return
    setBusy(true); setRefused(null)
    void act(`/tasks/${encodeURIComponent(t.key)}/status`, body, done, setRefused).finally(() => setBusy(false))
  }
  const icon = (i: React.ReactNode) => busy ? <Loader2 className="animate-spin" /> : i
  const accept = acceptBody(t, note), cancel = cancelBody(reason)
  return <>
    {offered && !why && <div className="flex flex-wrap items-center gap-2">
      {offer.accept && <Confirm title={`Accept the result of ${t.key}?`} action="Accept result" disabled={!accept} onConfirm={() => send(accept, `${t.key} is DONE`)}
        description={<>
          {hasResult(t) ? <p className="max-h-60 overflow-y-auto rounded-lg border p-3 whitespace-pre-wrap text-foreground [overflow-wrap:anywhere]">{t.result}</p>
            : <p className="text-warning">No result is recorded. Say why this task is done; your note is kept as the evidence.</p>}
          {t.error && <p className="text-destructive [overflow-wrap:anywhere]">Recorded error: {t.error}</p>}
          <p>The task becomes DONE. Tasks that wait for it may start.</p>
          <Note label={hasResult(t) ? "Note (optional)" : "Note (required)"} value={note} onChange={setNote} />
        </>}>
        <Button size="sm" className="h-9" disabled={busy}>{icon(<Check />)}Accept result</Button>
      </Confirm>}
      {offer.cancel && <Confirm title={`Cancel ${t.key}?`} action="Cancel task" dismiss="Keep task" destructive disabled={!cancel} onConfirm={() => send(cancel, `${t.key} is CANCELLED`)}
        description={<>
          <p>The task becomes CANCELLED and no agent will work on it. Tasks that wait for it will not start on their own.</p>
          <Note label="Reason (required)" value={reason} onChange={setReason} />
        </>}>
        <Button size="sm" variant="outline" className="h-9 text-destructive hover:text-destructive" disabled={busy}>{icon(<X />)}Cancel task</Button>
      </Confirm>}
    </div>}
    {why && <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">This task cannot be closed here now. {why}</p>}
    {refused && <p role="alert" className="text-[13px] text-destructive [overflow-wrap:anywhere]">The API did not confirm this: {refused}</p>}
  </>
}
