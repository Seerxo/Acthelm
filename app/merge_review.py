"""The review a merge relies on, obtained by the merge host itself (app/stage_c_merge_host.py).

The worker records its own review in the database, and a compromised worker can write any row there. So before a merge
is authorized or made, the merge host has the PR's diff for the exact head read from GitHub (read_diff), asks the reviewers it is
given, and keeps each verdict in the merge authority ledger, which the worker cannot write.

Both providers must approve. Which provider wrote the code is a database claim too; two approvals mean one of them is
independent of the coder whoever that was. The objective and criteria also come from the database: the record keeps the
text that was reviewed, and while the task's text differs the record does not count.
A recorded verdict is not asked for again. A rejection counts for its head and for its change (digest) under every task, PR and
head: an amended commit with the same change stays rejected, one that changes the diff is reviewed anew. A run with
no sign of an answer (quota, login, a timeout), or an approval of another change, records nothing and is asked again, each
time after a longer wait (_wait): whatever the cause was, a provider that is
back is asked again, and one that never answers usably is not asked on every pass. An ask whose answer is not known is the exception:
it is in the ledger before the call, and when the host stopped before it ended, the model's answer did not arrive here
(AnswerLost), or the answer held no verdict, a rejection may be lost, so that head and that change are not asked about again and cannot be merged (interrupted).
What a merge brings equals the reviewed diff only while the branch still leaves main at the reviewed base (reviewed_base): the
caller reads that again right before the merge call, and its read_diff refuses a branch containing a merge commit
(its base is ambiguous)."""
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
    """The change cannot be shown to a reviewer completely. The message is ours, for the founder."""


class ChecksNotGreen(Exception):
    """GitHub does not show every required check of this commit as passed: nobody is asked yet. The message is ours."""


def contract(task) -> dict:
    return {"objective": task.objective or task.title, "success_criteria": task.success_criteria}


def fingerprint(number: int, base: str, head: str, asked: dict, diff: str) -> str:
    return hashlib.sha256(json.dumps([number, base, head, asked, diff], sort_keys=True).encode()).hexdigest()


def digest(diff: str) -> str:
    """The change itself: the diff without its blob ids and line numbers. Its context lines stay: where the lines beside it differ,
    the same edit is another change, and is reviewed anew."""
    same = re.sub(r"(?m)^index [0-9a-f]+\.\.[0-9a-f]+", "index", diff)
    return hashlib.sha256(re.sub(r"(?m)^@@ -[0-9,]+ \+[0-9,]+ @@", "@@", same).encode()).hexdigest()


def write_kept() -> None:
    """Write the rejections the ledger did not take. Raises Unavailable while it still does not."""
    for kept, body in list(_UNWRITTEN.items()):
        merge_authority.write_review(*kept, body)
        _UNWRITTEN.pop(kept, None)
        task, head, provider = kept
        try:                                                     # only so that no closed ask reads as open: interrupted() reads the verdict
            tried = merge_authority.read_try(task, head) or {}
            if provider in (asks := tried.get("asks") or {}):
                merge_authority.write_try(task, head, {**tried, "asks": {**asks, provider: {**asks[provider], "open": False}}})
        except merge_authority.Unavailable:
            pass


def rejections(head: str, change: str | None = None) -> list[tuple[str, str, dict]]:
    """(task, provider, record) of every recorded verdict on this head, or on this change (digest) at any head, that is not an
    approval, whatever the task and PR: which task a head belongs to is a database claim."""
    # Memory first: one that is written meanwhile leaves the memory only after it is in the ledger.
    kept = [(task, provider, body) for (task, sha, provider), body in list(_UNWRITTEN.items())
            if sha == head or change is not None and body.get("diff") == change]
    found = (merge_authority.head_reviews(head) if change is None else
             [(task, provider, r) for task, provider, sha, r in merge_authority.all_reviews() if sha == head or r.get("diff") == change])
    return kept + [r for r in found if r[2].get("verdict") != "APPROVE"]


def _open_asks(tries) -> list[tuple[str, str, str, dict]]:
    """(task, provider, head, ask) of every ask in these tries whose end is not known: it was begun, no verdict is recorded, and
    this process did not see it end without a rejection. Also true while an ask is under way."""
    return [(task, provider, sha, ask) for task, sha, body in tries for provider, ask in (body.get("asks") or {}).items()
            if ask.get("open") and (task, sha, provider) not in _ENDED
            and merge_authority.read_review(task, sha, provider) is None]


def interrupted(head: str, change: str | None = None) -> list[tuple[str, str]]:
    """(task, provider) of every ask about this head, or about this change (digest) at any head, whose end is not known,
    whatever the task and PR."""
    tries = ([(task, head, body) for task, body in merge_authority.head_tries(head)] if change is None
             else merge_authority.all_tries())
    return [(task, provider) for task, provider, sha, ask in _open_asks(tries)
            if sha == head or change is not None and ask.get("diff") == change]


def _lost(task: str, provider: str) -> str:
    return (f"NOT_ASKED (the answer of {provider} under {task} was lost, so a rejection may be: this change is not reviewed again, "
            "under any commit, PR or task. A changed one is)")


def known_change(task_key: str, head: str) -> str | None:
    """The digest of this head's change, as the merge host noted it; None before it read the diff."""
    tried = merge_authority.read_try(task_key, head) or {}
    asked = [merge_authority.read_review(task_key, head, p) for p in PROVIDERS] + list((tried.get("asks") or {}).values())
    return next((r["diff"] for r in [*asked, tried] if r and isinstance(r.get("diff"), str)), None)


def refused_elsewhere(task_key: str, number: int | None, head: str | None, change: str | None = None) -> list[tuple[str, str, str, dict]]:
    """(task, provider, head, record) of the verdicts on other heads that are not approvals: of this change, of this task under any
    PR, and of this PR under any task. And of the asks of those, and of this head under other tasks, whose answer may be lost: the
    record is then {"verdict": None, "pr", "at", "diff"}. For display only: rejections() and interrupted() decide."""
    def ours(task, body):
        return task == task_key or number is not None and body.get("pr") == number or change is not None and body.get("diff") == change
    tries = [t for t in merge_authority.other_tries(None) if isinstance(t[2].get("asks"), dict)      # denial() reports a malformed one
             and all(isinstance(ask, dict) for ask in t[2]["asks"].values())]
    return ([r for r in merge_authority.other_reviews(head) if ours(r[0], r[3]) and r[3].get("verdict") != "APPROVE"]
            + [(task, provider, sha, {"verdict": None, "pr": ask.get("pr"), "at": ask.get("last"), "diff": ask.get("diff")})
               for task, provider, sha, ask in _open_asks(tries)
               if (task, sha) != (task_key, head) and (sha == head or ours(task, ask))])


def denial(task, number: int | None, head: str) -> str | None:
    """None only when every provider approved exactly this PR, head, objective and criteria, and no provider rejected this
    head or this change, or may have (interrupted), under any task, PR or head."""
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
            for k in ("base", "diff"):
                if not isinstance(r.get(k), str) or r[k] != bases.setdefault(k, r[k]):
                    return "merge_review_changed"            # both reviewers judged the same change
            if r.get("pr") != number or r.get("head") != head or r.get("contract") != contract(task):
                return "merge_review_changed"
        if interrupted(head, bases["diff"]):                 # elsewhere: this task's own verdicts on this head are complete here
            return "merge_review_interrupted"
        if rejections(head, bases["diff"]):                                 # again, after interrupted(): one that ended meanwhile is on record now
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


def obtain(task, number: int, head: str, read_checks, read_diff, reviewers: dict, now, paused=lambda: False) -> dict:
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
    change = digest(diff)
    rejected, lost = rejections(head, change), interrupted(head, change)
    if rejected or lost:                                         # for the Desk, which lists what refuses this change (known_change)
        merge_authority.write_try(task.key, head, {**(merge_authority.read_try(task.key, head) or {}), "diff": change})
    if rejected:
        return {**out, **{p: f"NOT_ASKED (the same change was rejected under {rejected[0][0]}, PR #{rejected[0][2].get('pr')})" for p in todo}}
    if lost:
        return {**out, **{p: _lost(*lost[0]) for p in todo}}
    try:
        checks = read_checks()                                   # what GitHub shows for this commit now: evidence, not a promise
    except ChecksNotGreen as exc:
        return {**out, **{p: f"NOT_ASKED ({exc})" for p in todo}}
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
        asks[provider] = {"n": asks.get(provider, {}).get("n", 0) + 1, "last": now.isoformat(), "pr": number, "diff": change}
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
        # Any other answer may have been a rejection: it counts as a lost one, and the ask stays open.
        if not isinstance(answer, dict) or answer.get("verdict") not in ("APPROVE", "REJECT"):
            out[provider] = _lost(task.key, provider)
            continue
        # An approval must name the change it was asked about. A rejection counts whatever fingerprint it repeats: asking
        # again would let a later approval replace it.
        if answer["verdict"] == "APPROVE" and answer.get("fingerprint") != fp:
            out[provider] = "NO_VERDICT (it approved another change)"
            ended()
            continue
        said = answer.get("findings") or []
        findings = [str(f)[:2000] for f in (said if isinstance(said, list) else [said])[:20]]
        body = {
            "pr": number, "base": base, "head": head, "contract": asked, "fingerprint": fp, "verdict": answer["verdict"],
            "findings": stage_c_runner._redact_items(findings), "provider": provider, "at": now.isoformat(), "diff": change}
        if answer["verdict"] == "REJECT":
            _UNWRITTEN[task.key, head, provider] = body
        else:
            _ENDED.add(this)
        merge_authority.write_review(task.key, head, provider, body)
        _UNWRITTEN.pop((task.key, head, provider), None)
        out[provider] = answer["verdict"]
        try:
            note(False)                                          # only so that no closed ask reads as open: interrupted() reads the verdict
        except merge_authority.Unavailable:
            pass
    return out
