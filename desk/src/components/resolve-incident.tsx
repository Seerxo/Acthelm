// "Resolve incident" on the Incidents page. lib/resolve-incident.ts decides what may be sent; a refusal by the API is
// shown in its own words, and the incident leaves the list only when the next read of the Desk no longer has it.
import { useState } from "react"
import { Check, Loader2 } from "lucide-react"
import type { Incident } from "@/lib/api"
import { MAX_TEXT, MIN_TEXT, resolveBody } from "@/lib/resolve-incident"
import { useDesk } from "@/state"
import { Confirm } from "@/components/detail"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"

const Field = ({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) => (
  <label className="grid gap-1.5"><span>{label}</span>
    <Textarea value={value} onChange={e => onChange(e.target.value)} className="max-h-32" />
    {[...value.trim()].length > MAX_TEXT && <span className="text-destructive">Too long: at most {MAX_TEXT} characters.</span>}</label>
)

export function ResolveIncident({ i }: { i: Incident }) {
  const { act } = useDesk()
  const [typed, setTyped] = useState<string | null>(null)
  const cause = typed ?? i.root_cause ?? ""   // the recorded one, also when it arrives later, until the founder types
  const [fix, setFix] = useState("")
  const [lesson, setLesson] = useState("")
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const body = resolveBody(cause, fix, lesson)
  const send = () => {
    if (!body || busy) return
    setBusy(true); setRefused(null)
    void act(`/incidents/${encodeURIComponent(i.key)}/resolve`, body, `${i.key} is resolved`, setRefused).finally(() => setBusy(false))
  }
  return <div className="grid gap-2">
    <Confirm title={`Resolve ${i.key}?`} action="Resolve incident" disabled={!body} onConfirm={send}
      description={<>
        <p className="text-foreground [overflow-wrap:anywhere]">{i.title}</p>
        <p>This records the incident as resolved. It does not repair or check anything.</p>
        <Field label={`Root cause (required, at least ${MIN_TEXT} characters)`} value={cause} onChange={setTyped} />
        <Field label={`What resolved it (required, at least ${MIN_TEXT} characters)`} value={fix} onChange={setFix} />
        <Field label="Lesson (optional, saved as a candidate learning)" value={lesson} onChange={setLesson} />
      </>}>
      <Button size="sm" variant="outline" className="h-9 w-fit" disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <Check />}Resolve incident</Button>
    </Confirm>
    {refused && <p role="alert" className="text-[13px] text-destructive [overflow-wrap:anywhere]">The API did not confirm this: {refused}</p>}
  </div>
}
