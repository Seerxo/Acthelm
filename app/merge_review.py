"""The review a merge relies on, obtained by the merge host itself (activation blocker A).

The worker records its own review in the database, and a compromised worker can write any row there. So before a merge
grant can be issued or used, the merge host reads the PR's diff for the exact head from GitHub, asks the reviewers through
company-reasoner, and keeps each verdict in the merge authority ledger, which the worker cannot write.

Both providers must approve. Which provider wrote the code is a database claim too; two approvals mean one of them is
independent of the coder whoever that was. The objective and criteria also come from the database: the record keeps the
text that was reviewed, while the task's text differs the record does not count, and the Desk shows the founder the recorded text.
A recorded verdict is not asked for again, and a rejection of a head counts under every task that names that head. A run with
no sign of an answer (quota, login, a timeout), or a complete answer that is no verdict on this change, records nothing and is asked again, each time after a longer wait (_wait): whatever the cause was, a provider that is
back is asked again, and one that never answers usably is not asked on every pass. An ask whose end is not known is the exception:
it is in the ledger before the call, and when the host stopped before it ended or the model's answer did not arrive here
(AnswerLost), a rejection may be lost, so that head is not asked again and cannot be merged (interrupted).
What a merge brings equals the reviewed diff only while the branch still leaves main at the reviewed base: the executor reads
that again right before the call, and a branch containing a merge commit is not reviewed at all (its base is ambiguous)."""
import hashlib
import json
import re
from datetime import datetime, timedelta

from app import merge_authority, stage_c_runner

PROVIDERS = ("claude", "codex")
MAX_DIFF = 400_000                                # characters; a larger change is not reviewable here, so not mergeable
FIRST_WAIT, LONGEST_WAIT = timedelta(minutes=5), timedelta(hours=4)     # between two asks of one provider for one head
MAX_CONTRACT = 20_000                             # encoded bytes; with it and at most 20 redacted findings a verdict fits merge_authority.MAX_REVIEW
MAX_REQUEST = 1_500_000                           # bytes of the packet encoded twice, as it is sent (reasoner.MAX_BODY is 2,000,000)
_BARE_CR = re.compile(r"\r(?!\n)")                # a line break to Python but not to a diff: it can hide an added line
_UNSEEN = ("Binary files ", "GIT binary patch")   # content a diff does not show the reviewer


_UNWRITTEN: dict[tuple[str, str, str], dict] = {}  # (task, head, provider) -> a rejection the ledger did not take yet, in the merge host's memory
_ENDED: set[tuple[str, str, str]] = set()         # asks this process saw end without a rejection, also when the ledger could not take that


class Unreviewable(Exception):
    """The change cannot be shown to a reviewer completely. The message is ours and is shown in the Desk."""


def contract(task) -> dict:
    return {"objective": task.objective or task.title, "success_criteria": task.success_criteria}


def fingerprint(number: int, base: str, head: str, asked: dict, diff: str) -> str:
    return hashlib.sha256(json.dumps([number, base, head, asked, diff], sort_keys=True).encode()).hexdigest()


def write_kept() -> None:
    """Write the rejections the ledger did not take. Raises Unavailable while it still does not."""
    for kept, body in list(_UNWRITTEN.items()):
        merge_authority.write_review(*kept, body)
        _UNWRITTEN.pop(kept, None)
        task, head, provider = kept
        try:                                                     # for the runbook's list only: interrupted() reads the verdict
            tried = merge_authority.read_try(task, head) or {}
            if provider in (asks := tried.get("asks") or {}):
                merge_authority.write_try(task, head, {**tried, "asks": {**asks, provider: {**asks[provider], "open": False}}})
        except merge_authority.Unavailable:
            pass


def rejections(head: str) -> list[tuple[str, str, dict]]:
    """(task, provider, record) of every recorded verdict on this head that is not an approval, whatever the task: which
    task a head belongs to is a database claim."""
    # Memory first: one that is written meanwhile leaves the memory only after it is in the ledger.
    kept = [(task, provider, body) for (task, sha, provider), body in list(_UNWRITTEN.items()) if sha == head]
    return kept + [r for r in merge_authority.head_reviews(head) if r[2].get("verdict") != "APPROVE"]


def interrupted(head: str) -> list[tuple[str, str]]:
    """(task, provider) of every ask about this head whose end is not known, whatever the task: it was begun, no verdict is
    recorded, and this process did not see it end without a rejection. Also true while an ask is under way."""
    return [(task, provider) for task, body in merge_authority.head_tries(head) for provider, ask in (body.get("asks") or {}).items()
            if ask.get("open") and (task, head, provider) not in _ENDED
            and merge_authority.read_review(task, head, provider) is None]


def _lost(task: str, provider: str) -> str:
    return (f"NOT_ASKED (the answer of {provider} under {task} was lost, so a rejection may be: this commit is not reviewed again. "
            "Close the PR and continue in a new task)")


def rejected_heads(number: int, head: str | None) -> list[tuple[str, str, str, dict]]:
    """(task, provider, head, record) of the verdicts on this PR's other heads that are not approvals. For display only: an
    amended commit is a new head and is reviewed anew."""
    return [r for r in merge_authority.other_reviews(head) if r[3].get("pr") == number and r[3].get("verdict") != "APPROVE"]


def denial(task, number: int | None, head: str) -> str | None:
    """None only when every provider approved exactly this PR, head, objective and criteria, and no provider rejected this
    head under any task."""
    bases: dict = {}
    try:
        if rejections(head):
            return "merge_review_rejected"
        for provider in PROVIDERS:
            r = merge_authority.read_review(task.key, head, provider)
            if r is None:
                return "merge_review_missing"
            if r.get("verdict") != "APPROVE":                # written since rejections() was read
                return "merge_review_rejected"
            if not isinstance(r.get("base"), str) or r.get("base") != bases.setdefault("base", r.get("base")):
                return "merge_review_changed"                # both reviewers judged the same change
            if r.get("pr") != number or r.get("head") != head or r.get("contract") != contract(task):
                return "merge_review_changed"
        if interrupted(head):                                # under another task: this task's own verdicts are complete here
            return "merge_review_interrupted"
        if rejections(head):                                 # again, after interrupted(): one that ended meanwhile is on record now
            return "merge_review_rejected"
    except (merge_authority.Unavailable, TypeError, ValueError, AttributeError, KeyError, RecursionError):   # or of another shape
        return "merge_authority_unavailable"
    return None


def reviewed_base(task_key: str, head: str) -> str | None:
    """The commit the reviewed diff starts from. Meaningful only when denial() is None (both records name one base)."""
    return (merge_authority.read_review(task_key, head, PROVIDERS[0]) or {}).get("base")


def _unseen(diff: str, packet: dict) -> str | None:
    """Why a reviewer would not see the complete change, or None."""
    if not diff.strip():
        return "the change is empty"
    if any(line.startswith(_UNSEEN) for line in diff.splitlines()):
        return "it changes a binary file"
    if _BARE_CR.search(diff):
        return "it contains a carriage return without a line feed"
    if len(diff) > MAX_DIFF or len(json.dumps(json.dumps(packet))) > MAX_REQUEST:
        return "the change is too large"
    return None


def _wait(asked: int) -> timedelta:
    """After the given number of asks without a usable verdict: 5, 10, 20, 40, 80, 160 minutes, then every 4 hours."""
    return min(FIRST_WAIT * 2 ** min(asked - 1, 10), LONGEST_WAIT)


def obtain(task, number: int, head: str, checks: str, read_diff, reviewers: dict, now, paused=lambda: False) -> dict:
    """Ask every provider that has no recorded verdict for this task and head, unless the head is already rejected.
    {provider: verdict, or why there is none}."""
    write_kept()                                      # first: until the ledger takes a rejection, nothing is asked
    out, todo = {}, []
    for provider in PROVIDERS:
        r = merge_authority.read_review(task.key, head, provider)
        out[provider] = r.get("verdict") if r else None
        if r is None:
            todo.append(provider)
    if not todo:
        return out
    if rejected := rejections(head):
        return {**out, **{p: f"NOT_ASKED (this head was rejected under {rejected[0][0]})" for p in todo}}
    if lost := interrupted(head):
        return {**out, **{p: _lost(*lost[0]) for p in todo}}
    asks = dict((merge_authority.read_try(task.key, head) or {}).get("asks") or {})
    for provider in [p for p in todo if p in asks]:
        due = datetime.fromisoformat(asks[provider]["last"]) + _wait(asks[provider]["n"])
        if now < due:
            out[provider] = f"NO_VERDICT (asked {asks[provider]['n']} times without a usable verdict; asked again after {due:%Y-%m-%d %H:%M} UTC)"
            todo.remove(provider)
    if not todo:
        return out
    asked = contract(task)
    if len(json.dumps(asked)) > MAX_CONTRACT:
        return {**out, **{p: "UNREVIEWABLE (the objective and criteria are too long)" for p in todo}}
    try:
        base, diff = read_diff(number, head)              # the complete change from commit `base` to commit `head`, or raises
    except Unreviewable as exc:
        return {**out, **{p: f"UNREVIEWABLE ({exc})" for p in todo}}
    fp = fingerprint(number, base, head, asked, diff)
    packet = {**asked, "fingerprint": fp, "base": base, "head": head, "checks": checks, "diff": diff}
    if (why := _unseen(diff, packet)) is not None:
        return {**out, **{p: f"UNREVIEWABLE ({why})" for p in todo}}
    for provider in todo:
        this = (task.key, head, provider)
        if paused():
            out[provider] = "NOT_ASKED (agents are paused)"
            continue

        def note(is_open: bool) -> None:
            asks[provider] = {**asks[provider], "open": is_open}
            merge_authority.write_try(task.key, head, {**(merge_authority.read_try(task.key, head) or {}), "asks": asks})

        def ended() -> None:                                     # without a rejection: this provider can be asked again
            _ENDED.add(this)                                     # first: true also when the ledger does not take it
            note(False)
        asks[provider] = {"n": asks.get(provider, {}).get("n", 0) + 1, "last": now.isoformat()}
        _ENDED.add(this)                                         # nobody is asked if note() raises
        note(True)                                               # before the call: a host that dies in it has asked
        _ENDED.discard(this)
        try:
            answer = reviewers[provider](packet)
        except stage_c_runner.AnswerLost:                        # the ask stays open
            out[provider] = _lost(task.key, provider)
            continue
        except Exception as exc:  # noqa: BLE001 - no verdict; asked again on a later pass
            out[provider] = f"NO_VERDICT ({type(exc).__name__})"
            ended()
            continue
        # An approval must name the change it was asked about. A rejection counts whatever fingerprint it repeats: asking
        # again would let a later approval replace it.
        if (not isinstance(answer, dict) or answer.get("verdict") not in ("APPROVE", "REJECT")
                or (answer["verdict"] == "APPROVE" and answer.get("fingerprint") != fp)):
            out[provider] = "NO_VERDICT (invalid)"
            ended()
            continue
        said = answer.get("findings") or []
        findings = [str(f)[:2000] for f in (said if isinstance(said, list) else [said])[:20]]
        body = {
            "pr": number, "base": base, "head": head, "contract": asked, "fingerprint": fp, "verdict": answer["verdict"],
            "findings": stage_c_runner._redact_items(findings), "provider": provider, "at": now.isoformat()}
        if answer["verdict"] == "REJECT":
            _UNWRITTEN[task.key, head, provider] = body
        else:
            _ENDED.add(this)
        merge_authority.write_review(task.key, head, provider, body)
        _UNWRITTEN.pop((task.key, head, provider), None)
        out[provider] = answer["verdict"]
        try:
            note(False)                                          # for the runbook's list only: interrupted() reads the verdict
        except merge_authority.Unavailable:
            pass
    return out
