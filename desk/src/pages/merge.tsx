// C6 merge authority panel for ONE Stage C task: shown while the task is READY_TO_MERGE, or while an earlier merge of it
// needs the founder (then only the revoke, which acknowledges it, is offered). The founder types the exact
// head again; POST /tasks/{key}/merge records a short-lived grant for that head and the merge host's executor merges.
// Mounted by the task detail: <MergePanel taskKey={t.key} status={t.status} context={t.context} />.
import { useEffect, useState } from "react"
import { ExternalLink, GitMerge, Loader2, ShieldOff } from "lucide-react"
import { toast } from "sonner"
import { api, outcomeUnknown, refusal } from "@/lib/api"
import { afterFailure, afterPause, canAuthorize, elsewhere, liveNote, mergeBody, mergeIntro, mergeNeedsYou, nextStep, readyHead, reviewProblem, revokeOutcome, revokeTitle,
  verdictTone, type MergeEvidence, type MergeGrant, type MergeNote } from "@/lib/merge"
import { ago, humanize, when } from "@/lib/format"
import { Facts, Muted, Panel, Status } from "@/components/desk"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useDesk } from "@/state"

const NAME: Record<string, string> = { claude: "Claude", codex: "Codex", "claude-reviewer": "Claude, in place of Codex" }
const VERDICT: Record<string, string> = { APPROVE: "Approved", REJECT: "Rejected", LOST: "Answer lost" }

/** One reviewer: the verdict, then what it said. */
function Verdict({ provider, verdict, where, why, findings }: {
  provider: string; verdict: string | null; where?: string; why?: string | null; findings?: string[] | null
}) {
  return (
    <div className="grid gap-1 px-4 py-3 text-[13px]">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <span className="font-medium">{NAME[provider] ?? provider}</span>
        <Status value={verdict} label={verdict ? VERDICT[verdict] ?? humanize(verdict) : "No verdict yet"} tone={verdictTone(verdict)} />
      </div>
      {where && <Muted className="text-xs [overflow-wrap:anywhere]">{where}</Muted>}
      {why && <Muted className="text-xs [overflow-wrap:anywhere]">{why}</Muted>}
      {!!findings?.length && <ul className="grid list-disc gap-1 pl-4 text-xs text-muted-foreground [overflow-wrap:anywhere]">{findings.map((f, i) => <li key={i}>{f}</li>)}</ul>}
    </div>
  )
}

export function MergePanel({ taskKey, status, context }: { taskKey: string; status: string; context: unknown }) {
  const { data, switchProblem } = useDesk()
  const head = status === "REVIEW" ? readyHead(context) : null      // the API grants a merge in REVIEW only
  const unsettled = mergeNeedsYou(data?.needs_you, taskKey)
  const [typed, setTyped] = useState("")
  const [busy, setBusy] = useState<"authorize" | "revoke" | null>(null)
  const [note, setNote] = useState<MergeNote | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [evidence, setEvidence] = useState<MergeEvidence | null>()   // undefined: not read yet; null: it could not be read
  const shown = head !== null || unsettled
  // Read again with every Desk update. The last answer stays until the new one arrives; reviewProblem refuses one for another head.
  useEffect(() => {
    let live = true
    if (shown) api<MergeEvidence>(`/tasks/${taskKey}/merge`).then(e => { if (live) setEvidence(e) }, () => { if (live) setEvidence(null) })
    return () => { live = false }
  }, [taskKey, head, shown, data])
  const kept = afterPause(note, data?.control.agents_paused === true, switchProblem)
  if (kept !== note) setNote(kept)
  const said = liveNote(kept, head, Date.now())
  if (!shown && said === null) return null
  const problem = reviewProblem(evidence, head)
  const judged = evidence?.reviews.find(r => r.contract)?.contract
  const send = async (kind: "authorize" | "revoke", call: () => Promise<void>) => {
    if (busy) return
    setBusy(kind); setError(null)
    try { await call() } catch (e) {
      setError(refusal(e, kind === "revoke"))
      setNote(n => afterFailure(n, kind, outcomeUnknown(e)))
    } finally { setBusy(null) }
  }
  const revoke = () => send("revoke", async () => {
    const r = await api<{ revoked: boolean; attempt: string | null }>(`/tasks/${taskKey}/merge/revoke`, {})
    setNote({ text: revokeOutcome(r), head, until: null })
    ;(r.revoked ? toast.success : toast)(revokeTitle(taskKey, r))
  })
  const authorize = () => {
    if (head === null || problem !== null || !canAuthorize(head, typed)) return
    void send("authorize", async () => {
      const g = await api<MergeGrant>(`/tasks/${taskKey}/merge`, mergeBody(head, typed))
      setNote({ text: nextStep(g), head, until: g.expires_at, stop: switchProblem }); setTyped("")
      toast.success(`${taskKey} merge authorized`)
    })
  }
  const pr = evidence?.pr
  return (
    <Panel title="Merge" description={mergeIntro(head, unsettled)}>
      {(head !== null || pr != null) && <div className="px-4 py-3"><Facts items={[
        ...(head !== null ? [["Head", <span key="h" className="font-mono text-xs break-all">{head}</span>] as [string, React.ReactNode]] : []),
        ...(pr != null ? [["Pull request", <a key="p" className="inline-flex items-center gap-1 rounded-sm font-medium underline-offset-2 hover:underline focus-visible:underline focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none"
          href={`https://github.com/Seerxo/Acthelm/pull/${pr}`} target="_blank" rel="noreferrer">PR #{pr}<ExternalLink className="size-3" aria-hidden /><span className="sr-only">(opens GitHub)</span></a>] as [string, React.ReactNode]] : []),
        ...(judged ? [["Reviewed against", `${judged.objective} · ${judged.success_criteria}`] as [string, React.ReactNode]] : []),
      ]} /></div>}
      {head !== null && evidence?.reviews.map(r => <Verdict key={r.provider} {...r}
        where={r.instead_of && "Codex's subscription limit was reached, so a separate Claude run reviewed instead. This is a weaker check: Claude also writes the code. If Codex rejected an earlier version under another PR and the change was edited since, that is not noticed here."} />)}
      {evidence?.rejected_elsewhere.map(r => <Verdict key={`${r.task}-${r.head}-${r.provider}`} provider={r.provider} verdict={r.verdict ?? "LOST"}
        where={elsewhere(r, head)} findings={r.findings} />)}
      {evidence?.calls.map(c => <div key={c.head} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 py-3 text-[13px]">
        <span>Merge call for <span className="font-mono text-xs">{c.head.slice(0, 12)}</span>{c.by && <Muted> by {c.by}</Muted>}{c.at && <Muted> · <span title={when(c.at)}>{ago(c.at)} ago</span></Muted>}</span>
        <Status value={c.state} tone={c.state === "MERGED" ? "success" : "warning"} /></div>)}
      <div className="grid gap-3 px-4 py-4">
        {said && <p role="status" className="text-[13px] [overflow-wrap:anywhere]">{said}</p>}
        {head !== null && problem && <p role={evidence === undefined ? "status" : undefined}
          className={evidence === undefined ? "text-[13px] text-muted-foreground" : "text-[13px] text-warning"}>{problem}</p>}
        {head !== null && <label className="grid gap-1.5 text-[13px] font-medium">Type the exact head to confirm. The authorization is valid for 15 minutes
          <Input id="merge-typed" className="font-mono font-normal" value={typed} onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} />
        </label>}
        <div className="flex flex-wrap gap-2 max-sm:[&>*]:flex-1">
          {head !== null && <Button className="h-9" disabled={busy !== null || problem !== null || !canAuthorize(head, typed)} onClick={authorize}>
            {busy === "authorize" ? <Loader2 className="animate-spin" /> : <GitMerge />}Authorize merge</Button>}
          {/* Always offered: withdrawing authority is the safe direction, and the API says what it found. */}
          <Button variant="outline" className="h-9 text-destructive hover:text-destructive" disabled={busy !== null} onClick={() => void revoke()}>
            {busy === "revoke" ? <Loader2 className="animate-spin" /> : <ShieldOff />}Revoke merge authorization</Button>
        </div>
        {error && <p role="alert" className="text-[13px] text-destructive [overflow-wrap:anywhere]">{error}</p>}
        {head !== null && <p className="text-xs text-muted-foreground">The merge is refused unless both reviews, CI on this exact head and the delivery evidence all hold.</p>}
      </div>
    </Panel>
  )
}
