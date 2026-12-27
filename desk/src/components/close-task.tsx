// "Accept result" and "Cancel task" on the task detail. lib/close-task.ts decides when each is offered and what is sent;
// a refusal by the API is shown in its own words, and nothing is shown as closed before it answers.
import { useState } from "react"
import { Check, Loader2, X } from "lucide-react"
import type { TaskDetail } from "@/lib/api"
import { acceptBody, cancelBody, closeOffer, hasResult } from "@/lib/close-task"
import { useDesk } from "@/state"
import { Confirm } from "@/components/detail"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"

const Note = ({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) => (
  <label className="grid gap-1.5"><span>{label}</span>
    <Textarea value={value} onChange={e => onChange(e.target.value)} className="max-h-40" /></label>
)

export function CloseTask({ t }: { t: TaskDetail }) {
  const { act, reload } = useDesk()
  const [note, setNote] = useState("")
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const { accept: canAccept, cancel: canCancel, why, confirm } = closeOffer(t)
  // What the open dialog showed when it opened. The task is read again while it is open: a statement that arrives then is
  // not acknowledged by a click meant for the earlier list.
  const [shown, setShown] = useState<string | null>(null)
  const listed = JSON.stringify(confirm), moved = shown !== null && shown !== listed
  const onOpenChange = (open: boolean) => setShown(open ? listed : null)
  const send = (body: object | null, done: string) => {
    if (!body || busy) return
    setBusy(true); setRefused(null)
    void act(`/tasks/${encodeURIComponent(t.key)}/status`, body, done, setRefused)
      .then(ok => { if (!ok) void reload() })                  // a refusal means this page is behind: read the task again
      .finally(() => setBusy(false))
  }
  const icon = (i: React.ReactNode) => busy ? <Loader2 className="animate-spin" /> : i
  const accept = acceptBody(t, note, confirm), cancel = cancelBody(reason, confirm)
  const optional = hasResult(t) && !confirm.length
  const unfinished = moved ? <p role="alert" className="text-destructive">What is unfinished changed while this was open. Close this dialog and open it again.</p> : confirm.length > 0 && <div className="grid gap-1.5 text-warning">
    <p>Not settled. Closing the task confirms that you have checked this:</p>
    <ul className="grid max-h-60 list-disc gap-1 overflow-y-auto pl-5 [overflow-wrap:anywhere]">{confirm.map(c => <li key={c}>{c}</li>)}</ul>
  </div>
  return <>
    {(canAccept || canCancel) && <div className="flex flex-wrap items-center gap-2">
      {canAccept && <Confirm title={`Accept the result of ${t.key}?`} action="Accept result" disabled={!accept || moved} onOpenChange={onOpenChange} onConfirm={() => send(accept, `${t.key} is DONE`)}
        description={<>
          {hasResult(t) ? <p className="max-h-60 overflow-y-auto rounded-lg border p-3 whitespace-pre-wrap text-foreground [overflow-wrap:anywhere]">{t.result}</p>
            : <p className="text-warning">No result is recorded. Say why this task is done; your note is kept as the evidence.</p>}
          {t.error && !confirm.length && <p className="text-destructive [overflow-wrap:anywhere]">Recorded error: {t.error}</p>}
          {unfinished}
          <p>The task becomes DONE. Tasks that wait for it may start.</p>
          <Note label={optional ? "Note (optional)" : "Note (required)"} value={note} onChange={setNote} />
        </>}>
        <Button size="sm" className="h-9" disabled={busy}>{icon(<Check />)}Accept result</Button>
      </Confirm>}
      {canCancel && <Confirm title={`Cancel ${t.key}?`} action="Cancel task" dismiss="Keep task" destructive disabled={!cancel || moved} onOpenChange={onOpenChange} onConfirm={() => send(cancel, `${t.key} is CANCELLED`)}
        description={<>
          {unfinished}
          <p>The task becomes CANCELLED and no agent will work on it. Tasks that wait for it will not start on their own.</p>
          <Note label="Reason (required)" value={reason} onChange={setReason} />
        </>}>
        <Button size="sm" variant="outline" className="h-9 text-destructive hover:text-destructive" disabled={busy}>{icon(<X />)}Cancel task</Button>
      </Confirm>}
    </div>}
    {why && <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">This task cannot be closed here now. {why}{" "}
      <button type="button" className="underline underline-offset-2" onClick={() => { setRefused(null); void reload() }}>Check again</button></p>}
    {refused && <p role="alert" className="text-[13px] text-destructive [overflow-wrap:anywhere]">The API did not confirm this: {refused}</p>}
  </>
}
