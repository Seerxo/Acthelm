// The founder's controls, one implementation wherever they appear (Approvals, the Command Center, Automation), so a
// decision always asks the same confirmation. Nothing is shown as done before the API answers; the refetch after it
// (state.tsx kick) is the truth.
import { useState } from "react"
import { AlertTriangle, Check, Loader2, Pause, Play, RotateCw, ShieldCheck, ShieldOff, X } from "lucide-react"
import type { Approval } from "@/lib/api"
import { CALL_SEEN, type MainCall } from "@/lib/merge"
import { standingRevokeMessage } from "@/lib/stage-c"
import { acceptancePreview, codexNote, confirmedGrantRequest, grantPreview, scopeChanged, type GrantPreview } from "@/lib/stage-c-grant"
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
  const { act, switchProblem } = useDesk()
  const paused = d.control.agents_paused
  const [busy, setBusy] = useState(false)
  const flip = async () => {
    setBusy(true)
    await act("/control/agents", { paused: !paused, actor: "founder", reason: `${paused ? "resume" : "pause"} from Founder Desk` }, `Agents ${paused ? "resumed" : "paused"}`)
    setBusy(false)
  }
  const label = paused ? "Resume agents" : "Pause agents"
  return <>
    <Confirm key={String(paused)} title={`${paused ? "Resume" : "Pause"} autonomous agents?`} action={paused ? "Resume agents" : "Pause agents"} destructive={!paused}
      description={<><p>{paused ? "Agents may pick up READY work again. Resuming needs your verified founder sign-in." : "Autonomous execution stops; queued work waits. Every unused merge authorization is withdrawn."} Production services keep running either way.</p>
        {paused && switchProblem && <p className="text-warning">{switchProblem.why}</p>}</>}
      onConfirm={() => void flip()}>
      <Button variant={paused ? "default" : "outline"} disabled={busy} aria-label={iconOnPhone ? label : undefined}
        className={cn("h-10", !paused && "text-destructive hover:text-destructive", iconOnPhone && "max-sm:w-10 max-sm:px-0", className)}>
        {busy ? <Loader2 className="animate-spin" /> : paused ? <Play /> : <Pause />}<span className={cn(iconOnPhone && "max-sm:sr-only")}>{label}</span></Button>
    </Confirm>
    {switchProblem && <p role="alert" className="order-last max-w-prose basis-full text-[13px] text-destructive [overflow-wrap:anywhere]">{switchProblem.why}</p>}
  </>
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
 *  nothing by itself: the global flag, host acceptance and readiness still apply. The answer is shown as returned.
 *  Before confirming, the founder sees what it binds (lib/stage-c-grant): the exact deployed commit, the task's files
 *  and the expiry; nothing unknown can be confirmed. */
export function AuthorizeStageC({ task }: { task: { key: string; context: unknown } }) {
  const { act, data } = useDesk()
  const taskKey = task.key
  const [typed, setTyped] = useState("")
  const [minutes, setMinutes] = useState(30)
  const [busy, setBusy] = useState(false)
  // Frozen when the dialog opens: the founder confirms what was shown, never a scope that changed while it was open.
  const [shown, setShown] = useState<GrantPreview | null>(null)
  const live = grantPreview(task, data?.runtime, minutes)
  const p = shown ? { ...shown, problem: live.problem } : live
  const moved = shown !== null && scopeChanged(shown, live)
  const req = confirmedGrantRequest(shown, live, minutes)
  return (
    <AlertDialog onOpenChange={open => { setTyped(""); setShown(open ? grantPreview(task, data?.runtime, minutes) : null) }}>
      <AlertDialogTrigger asChild><Button variant="outline" disabled={busy} className="h-9">{busy ? <Loader2 className="animate-spin" /> : <ShieldCheck />}Authorize Stage C</Button></AlertDialogTrigger>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto border-warning/40">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2"><AlertTriangle className="size-4 text-warning" />Authorize one autonomous coding attempt</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="grid w-full gap-3 text-left text-sm">
              <p>One attempt on <span className="font-mono text-foreground">{taskKey}</span>, bound to the deployed commit, for at most {minutes} minutes. It enables nothing on its own: the Stage C flag, host acceptance and readiness still decide.</p>
              <Facts items={[
                ["Deployed commit", <span key="c" className="break-all font-mono text-xs text-foreground">{p.sha ?? "unknown"}</span>],
                ["Files it may change", p.paths ? <ul key="f" className="grid gap-0.5 font-mono text-xs text-foreground">{p.paths.map(f => <li key={f}>{f}</li>)}</ul> : "none valid"],
                ["Expires", `${minutes} minutes after you confirm (the server starts the clock)`],
              ]} />
              {p.problem && <p className="text-destructive">Cannot authorize: {p.problem}.</p>}
              {moved && !p.problem && <p className="text-destructive">The task's files or the deployed commit changed since this dialog opened. Close it and open it again to review the new scope.</p>}
              <label className="grid gap-1.5 text-muted-foreground"><span>Minutes (1–60)</span>
                <Input type="number" min={1} max={60} value={minutes} onChange={e => setMinutes(Math.max(1, Math.min(60, Number(e.target.value) || 30)))} aria-label="Minutes" /></label>
              <label className="grid gap-1.5 text-muted-foreground"><span>Type <span className="font-mono text-foreground">{taskKey}</span> to authorize</span>
                <Input value={typed} onChange={e => setTyped(e.target.value)} autoComplete="off" spellCheck={false} aria-label={`Type ${taskKey} to authorize`} /></label>
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction disabled={typed.trim() !== taskKey || req === null}
            onClick={() => { if (!req) return; setBusy(true); void act("/stage-c/authorization", req, `Stage C authorized for ${taskKey} (${minutes} min)`).finally(() => setBusy(false)) }}>
            Authorize {taskKey}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** Accept the Stage C host for the deployed commit (POST /stage-c/acceptance). The body carries only the commit shown
 *  (expected_sha); the server accepts the fresh all-PASS host candidate for the commit API and worker both run, and
 *  refuses if it is not the one shown. Offered only when that commit is known, agreed and not yet accepted. */
export function AcceptHost({ rt, onDone }: {
  rt: { api_sha: string | null; worker_sha: string | null; acceptance: { valid: boolean | null; source_sha: string | null; without_codex: boolean | null } }
  onDone: () => void
}) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  const [shown, setShown] = useState<string | null>(null)     // the commit shown when the dialog opened
  const [noted, setNoted] = useState<string | null>(null)     // and what it said about Codex
  const p = acceptancePreview(rt), note = codexNote(rt)
  if (p.problem && shown === null) return null
  const moved = shown !== null && (p.problem !== null || p.sha !== shown || note !== noted)
  return (
    <Confirm title="Accept the Stage C host for this commit?" action="Accept host" disabled={moved || shown === null}
      onOpenChange={open => { setShown(open ? p.sha : null); setNoted(note) }}
      description={<><p>Records your acceptance of the host's latest all-PASS check for the deployed commit. The server refuses if
        that check is missing, stale or for another commit.</p><p className="break-all font-mono text-xs text-foreground">{shown ?? p.sha}</p>
        {(shown === null ? note : noted) && <p className="text-foreground">{shown === null ? note : noted}</p>}
        {moved && <p className="text-destructive">{p.problem ? `Cannot accept: ${p.problem}.` : "The deployed commit or its host check changed since this dialog opened. Close it and open it again."}</p>}</>}
      onConfirm={() => { if (moved || shown === null) return; setBusy(true); void act("/stage-c/acceptance", { expected_sha: shown }, "Stage C host accepted for the deployed commit")
        .then(ok => { if (ok) onDone() }).finally(() => setBusy(false)) }}>
      <Button size="sm" variant="outline" disabled={busy} className="h-9 w-fit">{busy ? <Loader2 className="animate-spin" /> : <ShieldCheck />}Accept host</Button>
    </Confirm>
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
 *  state. No issue or renew control exists on the Desk. */
export function RevokeStanding({ onDone }: { onDone: () => void }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  return (
    <Confirm title="Revoke the standing Stage C authorization?" action="Revoke standing authorization" destructive
      description={<p>No new autonomous coding attempt can start under the standing grant. A run already in progress is not stopped by this; pause agents for that. Re-issuing is done on the host, not here.</p>}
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
  const [refused, setRefused] = useState<string | null>(null)
  return <>
    <Confirm title={`Mark ${taskKey} READY?`} action="Mark READY"
      description={<>
        <Facts items={[["Task", <span key="k" className="font-mono">{taskKey}</span>], ["Now", <Status key="s" value={status} />], ["After", "READY: the worker may pick it up on its next pass"]]} />
        {note && <p className="text-warning">{note}</p>}
        {codeWrite && <p>This task writes code. The API makes it READY only if agents are running, autonomous code writing is on, the host acceptance and preflight are current for the deployed commit, an unexpired Stage C authorization covers it, and no published pull request owns it. Otherwise it refuses and says why.</p>}
      </>}
      onConfirm={() => { setBusy(true); setRefused(null); void act(`/tasks/${encodeURIComponent(taskKey)}/status`, { status: "READY", actor: "founder", reason: "Marked READY from Founder Desk" }, `${taskKey} is READY`, setRefused).finally(() => setBusy(false)) }}>
      <Button size="sm" className="h-9" disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <Play />}Mark READY</Button>
    </Confirm>
    {refused && <p role="alert" className="order-last basis-full text-[13px] text-destructive [overflow-wrap:anywhere]">READY not confirmed: {refused}</p>}
  </>
}

/** The founder's answer to a main-watch warning (Needs you): a commit they reviewed, main's current head as the new
 *  start, or the outcome of a merge call. It is recorded and cannot be taken back, so the exact commit is shown before it is sent. */
export function AnswerMainWatch({ change, base, call }: { change: { commit: string; found: number } | null; base: { checked: string; head: string; found: number } | null; call: MainCall | null }) {
  const { act } = useDesk()
  const [busy, setBusy] = useState(false)
  const sha = change?.commit ?? base?.head ?? call?.head ?? ""
  const send = () => {
    setBusy(true)
    void (change !== null ? act("/main-watch/acknowledge", change, `Commit ${sha.slice(0, 12)} acknowledged`)
      : call !== null ? act("/main-watch/call", call, `PR #${call.pr} acknowledged`)
      : act("/main-watch/baseline", base, `Head ${sha.slice(0, 12)} accepted`)).finally(() => setBusy(false))
  }
  return (
    <Confirm title={change !== null ? "Acknowledge this commit?" : call !== null ? `Acknowledge the outcome of PR #${call.pr}?` : "Accept this head of main?"} action={base === null ? "Acknowledge" : "Accept head"} onConfirm={send}
      description={<><p>{change !== null ? "Do this only after you reviewed the commit on GitHub. The warning comes back only if that commit is pushed to main again."
        : call !== null ? CALL_SEEN[call.outcome]
        : "Do this only after you reviewed every commit on main since the last checked one. Checks of main go on from this head."}</p>
        <p className="font-mono text-xs break-all text-foreground">{sha}</p></>}>
      <Button size="sm" variant="outline" disabled={busy} className="h-8 px-2.5 text-xs">{busy ? <Loader2 className="animate-spin" /> : <Check />}
        {base === null ? "Acknowledge" : "Accept head"}</Button>
    </Confirm>
  )
}
