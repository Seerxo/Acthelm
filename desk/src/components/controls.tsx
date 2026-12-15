// The founder's controls, one implementation wherever they appear (Approvals, the Command Center, Automation), so a
// decision always asks the same confirmation. Nothing is shown as done before the API answers; the refetch after it
// (state.tsx kick) is the truth.
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { AlertTriangle, Check, Loader2, Pause, Play, RotateCw, ShieldCheck, ShieldOff, X } from "lucide-react"
import type { Approval, StageCHandoff } from "@/lib/api"
import { authorizeBody, bindingKey, importDenial, standingRevokeMessage } from "@/lib/stage-c"
import { closeBody, closeNote, standingRequest } from "@/lib/founder-actions"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"
import { useData, useDesk } from "@/state"
import { Facts, Status } from "@/components/desk"
import { Confirm } from "@/components/detail"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog"

export const HIGH_RISK = ["HIGH", "CRITICAL"]

/** High-risk approval: materially different — warning frame and the key must be typed. */
function HighRiskApprove({ a, onConfirm, trigger }: { a: Approval; onConfirm: () => void; trigger: React.ReactNode }) {
  const [typed, setTyped] = useState("")
  return (
    <AlertDialog onOpenChange={() => setTyped("")}>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent className="border-warning/40">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2"><AlertTriangle className="size-4 text-warning" />High-risk approval</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="grid gap-3 text-sm">
              <p className="text-foreground">{a.action}</p>
              <Facts items={[["Risk", <Status key="risk" value={a.risk} />], ["If approved", a.expected_effect || "Not recorded"], ["Rollback", a.rollback || "Not recorded"]]} />
              <label className="grid gap-1.5 text-muted-foreground"><span>Type <span className="font-mono text-foreground">{a.key}</span> to approve</span>
                <Input value={typed} onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} aria-label={`Type ${a.key} to approve`} />
              </label>
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction className="min-h-10" disabled={typed.trim() !== a.key} onClick={onConfirm}>Approve {a.key}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** Reject and Approve for one approval record. `compact` is the one-line row form used on the Command Center. */
export function ApprovalDecision({ a, compact }: { a: Approval; compact?: boolean }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null)
  const decide = async (granted: boolean) => {
    setBusy(granted ? "approve" : "reject")
    await act(`/approvals/${encodeURIComponent(a.key)}`, { granted, decided_by: "founder", notes: "decided from Founder Desk" }, `${a.key} ${granted ? "approved" : "rejected"}`)
    setBusy(null)
  }
  const size = compact ? "h-8 px-2.5 text-xs" : "h-10 px-4"
  const spin = <Loader2 className="animate-spin" />
  const approve = <Button className={size} disabled={!!busy} aria-label={compact ? `Approve ${a.key}` : undefined}>
    {busy === "approve" ? spin : <Check />}Approve</Button>
  return (
    <span className={cn("flex gap-2", !compact && "max-sm:[&>*]:flex-1")}>
      <Confirm title={`Reject ${a.key}?`} description={<p>{a.action}. Nothing changes; the requester sees it was rejected.</p>} action="Reject" destructive onConfirm={() => void decide(false)}>
        <Button variant="outline" className={size} disabled={!!busy} aria-label={compact ? `Reject ${a.key}` : undefined}>
          {busy === "reject" ? spin : <X />}Reject</Button>
      </Confirm>
      {HIGH_RISK.includes(a.risk) ? <HighRiskApprove a={a} onConfirm={() => void decide(true)} trigger={approve} />
        : <Confirm title={`Approve ${a.key}?`} action="Approve" onConfirm={() => void decide(true)}
            description={<Facts items={[["Action", a.action], ["Risk", a.risk], ["If approved", a.expected_effect || "Not recorded"], ["Rollback", a.rollback || "Not recorded"]]} />}>
            {approve}
          </Confirm>}
    </span>
  )
}

/** The agent kill switch (§114): pausing stops autonomous execution only, never production services. Pausing works for
 *  any authorized caller; resuming needs the verified founder session (the API refuses others). */
/** `iconOnPhone` keeps the header on one row on a phone; the accessible name stays. */
export function AgentsSwitch({ className, iconOnPhone }: { className?: string; iconOnPhone?: boolean }) {
  const d = useData()
  const { act } = useDesk()
  const paused = d.control.agents_paused
  const [busy, setBusy] = useState(false)
  const flip = async () => {
    setBusy(true)
    await act("/control/agents", { paused: !paused, actor: "founder", reason: `${paused ? "resume" : "pause"} from Founder Desk` }, `Agents ${paused ? "resumed" : "paused"}`)
    setBusy(false)
  }
  const label = paused ? "Resume agents" : "Pause agents"
  return (
    <Confirm title={`${paused ? "Resume" : "Pause"} autonomous agents?`} action={paused ? "Resume agents" : "Pause agents"} destructive={!paused}
      description={<p>{paused ? "Agents may pick up READY work again. Resuming needs your verified founder sign-in." : "Autonomous execution stops; queued work waits."} Production services keep running either way.</p>}
      onConfirm={() => void flip()}>
      <Button variant={paused ? "default" : "outline"} disabled={busy} aria-label={iconOnPhone ? label : undefined}
        className={cn("h-10", !paused && "text-destructive hover:text-destructive", iconOnPhone && "max-sm:w-10 max-sm:px-0", className)}>
        {busy ? <Loader2 className="animate-spin" /> : paused ? <Play /> : <Pause />}<span className={cn(iconOnPhone && "max-sm:sr-only")}>{label}</span></Button>
    </Confirm>
  )
}

/** Retry one unconfirmed alert delivery (POST /notifications/{id}/retry, verified founder only). The backend stopped
 *  automatic retries to avoid duplicates, so the dialog says to check Telegram first. */
export function RetryDelivery({ eventId, compact }: { eventId: number; compact?: boolean }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title={`Retry delivery of event ${eventId}?`} action="Retry delivery"
      description={<p>Telegram may already have received this alert; a retry can send it twice. Check Telegram first, then retry only if it did not arrive.</p>}
      onConfirm={() => { setBusy(true); void act(`/notifications/${eventId}/retry`, {}, `Delivery of event ${eventId} retried`).finally(() => setBusy(false)) }}>
      <Button variant="outline" disabled={busy} className={compact ? "h-8 px-2.5 text-xs" : "h-10"}>
        {busy ? <Loader2 className="animate-spin" /> : <RotateCw />}Retry delivery</Button>
    </Confirm>
  )
}

/** Approve a candidate learning (POST /learnings/{id}/approve, verified founder only). Agents then load it as an
 *  instruction, so the dialog shows the exact lesson. `onDone` lets the caller re-read memory. */
export function ApproveLearning({ id, title, lesson, onDone }: { id: number; title: string; lesson: string; onDone: () => void }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title="Approve this learning?" action="Approve learning"
      description={<><p className="font-medium text-foreground">{title}</p><p>{lesson}</p><p>Agents load approved learnings as instructions.</p></>}
      onConfirm={() => { setBusy(true); void act(`/learnings/${id}/approve`, { actor: "founder", reason: "approved from Founder Desk" }, "Learning approved")
        .then(ok => { if (ok) onDone() }).finally(() => setBusy(false)) }}>
      <Button size="sm" disabled={busy} className="w-fit">{busy ? <Loader2 className="animate-spin" /> : <Check />}Approve</Button>
    </Confirm>
  )
}

/** Authorize one Stage C attempt for one task (POST /stage-c/authorization): high risk, so the task key is typed. The
 *  server binds it to the deployed SHA, caps it at 60 minutes and refuses if API and worker disagree. It enables
 *  nothing by itself: the global flag, host acceptance and readiness still apply. The answer is shown as returned. */
export function AuthorizeStageC({ taskKey, handoff: liveHandoff, sha: liveSha }: { taskKey: string; handoff?: StageCHandoff | null; sha?: string | null }) {
  const { act } = useDesk()
  const [typed, setTyped] = useState("")
  const [minutes, setMinutes] = useState(30)
  const [busy, setBusy] = useState(false)
  // B5: an imported task's approval is bound to its exact handoff id, payload digest and the SHA shown here. The
  // binding is frozen when the dialog opens: what is displayed and what is sent are that frozen binding, and if a
  // refresh changes the live one the dialog closes, so the founder confirms again on what is then shown.
  const [frozen, setFrozen] = useState<{ handoff?: StageCHandoff | null; sha?: string | null; key: string } | null>(null)
  const liveKey = bindingKey(liveHandoff, liveSha)
  useEffect(() => {
    if (frozen !== null && frozen.key !== liveKey) {
      setFrozen(null); setTyped("")
      toast.error("The handoff binding changed while the dialog was open. Review it and confirm again.")
    }
  }, [frozen, liveKey])
  const handoff = frozen ? frozen.handoff : liveHandoff, sha = frozen ? frozen.sha : liveSha
  const body = authorizeBody(taskKey, minutes, handoff, sha)
  return (
    <AlertDialog open={frozen !== null} onOpenChange={o => { setTyped(""); setFrozen(o ? { handoff: liveHandoff, sha: liveSha, key: liveKey } : null) }}>
      <AlertDialogTrigger asChild><Button variant="outline" disabled={busy} className="h-9">{busy ? <Loader2 className="animate-spin" /> : <ShieldCheck />}Authorize Stage C</Button></AlertDialogTrigger>
      <AlertDialogContent className="border-warning/40">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2"><AlertTriangle className="size-4 text-warning" />Authorize one autonomous coding attempt</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="grid gap-3 text-sm">
              <p>One attempt on <span className="font-mono text-foreground">{taskKey}</span>, bound to the deployed commit, for at most {minutes} minutes. It enables nothing on its own: the Stage C flag, host acceptance and readiness still decide.</p>
              {handoff && <div className="grid gap-1 break-all text-xs">
                <p>Handed off from production {handoff.origin_task_key ?? ""}. This approval is bound to exactly:</p>
                <p>Handoff <span className="font-mono text-foreground">{handoff.id}</span></p>
                <p>Digest <span className="font-mono text-foreground">{handoff.payload_sha256}</span></p>
                <p>Deployed source <span className="font-mono text-foreground">{sha ?? "not reported"}</span></p>
                {body === null && <p className="text-warning">{importDenial(handoff.denial) ?? "The handoff binding or the deployed source SHA is not reported."} It cannot be authorized.</p>}
              </div>}
              <label className="grid gap-1.5 text-muted-foreground"><span>Minutes (1–60)</span>
                <Input type="number" min={1} max={60} value={minutes} onChange={e => setMinutes(Math.max(1, Math.min(60, Number(e.target.value) || 30)))} aria-label="Minutes" /></label>
              <label className="grid gap-1.5 text-muted-foreground"><span>Type <span className="font-mono text-foreground">{taskKey}</span> to authorize</span>
                <Input value={typed} onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} aria-label={`Type ${taskKey} to authorize`} /></label>
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction disabled={typed.trim() !== taskKey || body === null}
            onClick={() => { if (body === null) return; setBusy(true); void act("/stage-c/authorization", body, `Stage C authorized for ${taskKey} (${minutes} min)`).finally(() => setBusy(false)) }}>
            Authorize {taskKey}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** Withdraw Stage C authority (pilot and standing). Withdrawing is always allowed to the founder (and host operator). */
export function RevokeStageC() {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  const revoke = async () => {
    setBusy(true)
    const a = await act("/stage-c/authorization/revoke", { reason: "revoked from Founder Desk" }, "One-task Stage C authorization revoked")
    const b = await act("/stage-c/standing/revoke", { reason: "revoked from Founder Desk" }, "Standing Stage C authorization revoked")
    setBusy(false)
    return a && b
  }
  return (
    <Confirm title="Revoke all Stage C authority?" action="Revoke" destructive
      description={<p>Withdraws the one-task and the standing Stage C authorizations, so no new autonomous coding attempt can start under them.</p>}
      onConfirm={() => void revoke()}>
      <Button variant="outline" disabled={busy} className="h-9 text-destructive hover:text-destructive">{busy ? <Loader2 className="animate-spin" /> : <ShieldOff />}Revoke Stage C authority</Button>
    </Confirm>
  )
}

/** Emergency stop for the standing Stage C authorization only (POST /stage-c/standing/revoke). Always offered while a
 *  grant may be live, even on stale data. The toast uses the API's {revoked: bool}; `onDone` re-reads the Stage C
 *  state. Issuing a new grant is IssueStanding (offered only when none is active). */
export function RevokeStanding({ onDone }: { onDone: () => void }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title="Revoke the standing Stage C authorization?" action="Revoke standing authorization" destructive
      description={<p>No new autonomous coding attempt can start under the standing grant. A run already in progress is not stopped by this; pause agents for that. A new grant can be issued afterwards.</p>}
      onConfirm={() => { setBusy(true); void act("/stage-c/standing/revoke", { reason: "emergency revoke from Founder Desk" }, standingRevokeMessage)
        .then(ok => { if (ok) onDone() }).finally(() => setBusy(false)) }}>
      <Button variant="outline" disabled={busy} className="h-11 text-destructive hover:text-destructive">
        {busy ? <Loader2 className="animate-spin" /> : <ShieldOff />}Revoke</Button>
    </Confirm>
  )
}

/** "Mark READY": hand a stopped or not-yet-released task to the worker (POST /tasks/{key}/status, verified founder
 *  only; lib/ready.ts decides when it is offered). The dialog names the task, its current status and what READY does;
 *  the API's refusal (an open run, or for code writes a missing Stage C condition) is shown as returned, never as done. */
export function MarkReady({ taskKey, status, codeWrite, note }: { taskKey: string; status: string; codeWrite: boolean; note?: string | null }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title={`Mark ${taskKey} READY?`} action="Mark READY"
      description={<>
        <Facts items={[["Task", <span key="k" className="font-mono">{taskKey}</span>], ["Now", <Status key="s" value={status} />], ["After", "READY: the worker may pick it up on its next pass"]]} />
        {note && <p className="text-warning">{note}</p>}
        {codeWrite && <p>This task writes code. The API makes it READY only if agents are running, autonomous code writing is on, the host acceptance and preflight are current for the deployed commit, an unexpired Stage C authorization covers it, and no published pull request owns it. Otherwise it refuses and says why.</p>}
      </>}
      onConfirm={() => { setBusy(true); void act(`/tasks/${encodeURIComponent(taskKey)}/status`, { status: "READY", actor: "founder", reason: "Marked READY from Founder Desk" }, `${taskKey} is READY`).finally(() => setBusy(false)) }}>
      <Button size="sm" className="h-9" disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <Play />}Mark READY</Button>
    </Confirm>
  )
}

/** Close a task: POST /tasks/{key}/status CANCELLED (verified founder only; lib/founder-actions.ts decides when it is
 *  offered). For a task released to Stage C the dialog says what happens to the handoff; the Handoffs page shows the
 *  withdrawal as PENDING until Stage C confirms it. The API's refusal is shown as returned, never as done. */
export function CloseTask({ taskKey, status, released }: { taskKey: string; status: string; released: boolean }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  const note = closeNote(released)
  return (
    <Confirm title={`Close ${taskKey}?`} action="Close task" destructive
      description={<>
        <Facts items={[["Task", <span key="k" className="font-mono">{taskKey}</span>], ["Now", <Status key="s" value={status} />], ["After", "CANCELLED: no further work starts on it"]]} />
        <p>A run already in progress is not killed; it stops at its next step, when it re-reads the task.</p>
        {note && <p className="text-warning">{note}</p>}
      </>}
      onConfirm={() => { setBusy(true); void act(`/tasks/${encodeURIComponent(taskKey)}/status`, closeBody(taskKey), `${taskKey} closed`).finally(() => setBusy(false)) }}>
      <Button size="sm" variant="outline" className="h-9 text-destructive hover:text-destructive" disabled={busy}>
        {busy ? <Loader2 className="animate-spin" /> : <X />}Close task</Button>
    </Confirm>
  )
}

/** Accept the Stage C host for the deployed commit: POST /stage-c/acceptance (verified founder only). Nothing is sent:
 *  the API takes the fresh all-PASS candidate the host wizard recorded and refuses on any mismatch, shown as returned. */
export function AcceptHost({ onDone }: { onDone: () => void }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title="Accept the Stage C host?" action="Accept host"
      description={<p>Records your acceptance of the Stage C host for the deployed commit, from the fresh all-PASS check the host recorded. The API refuses if the API and worker report different commits or the check is missing, stale or partial.</p>}
      onConfirm={() => { setBusy(true); void act("/stage-c/acceptance", {}, "Stage C host accepted for the deployed commit")
        .then(ok => { if (ok) onDone() }).finally(() => setBusy(false)) }}>
      <Button size="sm" variant="outline" className="h-9" disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <ShieldCheck />}Accept host</Button>
    </Confirm>
  )
}

/** Issue the standing Stage C grant: POST /stage-c/standing (verified founder only) with the named files and limits.
 *  The form refuses what can never be a repository file (lib/founder-actions.ts); the API re-checks every path against
 *  the allowed Stage C files and binds the grant to the deployed commit. */
export function IssueStanding({ onDone }: { onDone: () => void }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  const [paths, setPaths] = useState("")
  const [days, setDays] = useState("3")
  const [perDay, setPerDay] = useState("1")
  const req = standingRequest(paths, Number(days), Number(perDay))
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button size="sm" variant="outline" className="h-9" disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <ShieldCheck />}Issue standing grant</Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Issue a standing Stage C authorization?</AlertDialogTitle>
          <AlertDialogDescription asChild><div className="grid gap-3 text-sm">
            <p>Lets Stage C start autonomous code attempts on exactly these files, for the deployed commit only, a few times a day, until it expires or you revoke it. It enables nothing else.</p>
            <label className="grid gap-1"><span className="text-xs font-medium">Files (one per line)</span>
              <Textarea value={paths} onChange={e => setPaths(e.target.value)} rows={4} className="font-mono text-xs" placeholder="app/example.py" /></label>
            <div className="flex gap-3">
              <label className="grid gap-1"><span className="text-xs font-medium">Days (1–7)</span>
                <Input type="number" min={1} max={7} value={days} onChange={e => setDays(e.target.value)} className="h-9 w-24" /></label>
              <label className="grid gap-1"><span className="text-xs font-medium">Runs per day (1–3)</span>
                <Input type="number" min={1} max={3} value={perDay} onChange={e => setPerDay(e.target.value)} className="h-9 w-24" /></label>
            </div>
            {!req.ok && paths.trim() !== "" && <p role="alert" className="text-warning">{req.error}</p>}
          </div></AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="h-11">Cancel</AlertDialogCancel>
          <AlertDialogAction className="h-11" disabled={!req.ok}
            onClick={() => { if (!req.ok) return; setBusy(true); void act("/stage-c/standing", req.body, "Standing Stage C authorization issued")
              .then(ok => { if (ok) onDone() }).finally(() => setBusy(false)) }}>Issue grant</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
