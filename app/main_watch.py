"""main as the merge host sees it (app/stage_c_merge_host.py).

app/main_guard.py runs in the worker, on its own schedule, and alerts by Telegram on every merge the founder did not make
himself; its checkpoint is in the shared database. Here the same check runs a second time, in the merge host (run). Its
checkpoint, its findings and the outcome of every merge call are kept in the merge authority ledger, which the worker cannot
write. attention() and merge_view() read them for the Desk, with the GitHub tokens that may still be valid and the rows the
merge host could not handle.

The merge App's login is accepted only for a PR and head the ledger holds a call record for. The merge history is GitHub's
answer for each of those calls; the database's own merge rows are never evidence here."""
from datetime import datetime, timedelta, timezone

from app import main_guard, merge_authority, merge_review

STALE = timedelta(minutes=45)
REVIEWS_STALE = timedelta(minutes=30)             # for one head: two reviewers of up to 6 minutes and a short question, 5 after the last pass
JUDGED = 1000                                   # commits already found on main; a check follows fewer than this
AHEAD = timedelta(minutes=5)                     # how far another clock may be ahead; a later time is not fresh
KEEP = 500                                      # unacknowledged changes; more stop the check instead of dropping one


def run(fetch, app_login: str, now: datetime) -> dict:
    """One check. GitHub errors are recorded, and the checkpoint does not move past what was not checked."""
    old = merge_authority.read_state() or {}
    found = int(now.timestamp() * 1_000_000)       # names each finding, so an answer to one never covers a later one

    def ours(who, number, sha) -> bool:                  # the ledger is read after GitHub: a call precedes its merge
        return who == app_login and (number, sha) in merge_authority.calls()
    try:
        start, judged = _start(old), list(old.get("judged") or [])
        head, problems = main_guard.check(fetch, start, ours, judged)
        if old.get("unlinked") and start == old.get("head"):       # main had left this head, unanswered, and is back on it
            problems.insert(0, f"{start}: {main_guard.AGAIN}")
        judged += [sha for sha in (start or head,) if sha not in judged]
        made = merge_authority.calls()
        merges = dict(old.get("merges") or {})
        for number, sha in sorted(made):
            key = f"{number}.{sha}"
            if (merges.get(key) or {}).get("state") != "MERGED":
                was, merges[key] = merges.get(key) or {}, _outcome(fetch, number, sha)
                before = was.get("state")
                same = (before, was.get("at")) == (merges[key]["state"], merges[key].get("at"))      # closed again: new
                merges[key]["found"] = was.get("found") if same else found
                # Not merged when last seen, merged now, and not by the founder: the call completed after it had been
                # shown as unproven, perhaps after the founder gave it up. A check
                # that read the PR between the call and GitHub's merge says so too: one warning too many, never one too few.
                if (merges[key]["state"] == "MERGED" and before in ("OPEN", "CLOSED")
                        and merges[key]["by"] not in main_guard.FOUNDERS):
                    merges[key]["late"] = True
        seen = merge_authority.acknowledged()
        kept = [p for p in old.get("problems") or [] if (p.get("commit"), p.get("found")) not in seen]
        kept += [{"at": now.isoformat(), "found": found, "commit": p.partition(":")[0], "what": p} for p in problems]
        if len(kept) > KEEP:
            raise main_guard.Degraded("too many unacknowledged changes of main")
        merge_authority.write_state({"head": head, "checked_at": now.isoformat(), "error": None, "merges": merges,
                                     "problems": kept, "judged": judged[-JUDGED:]})      # too large: a failed check, not a silent one
    except main_guard.Unlinked as exc:
        return failed(exc, now, unlinked=exc.head)
    except Exception as exc:  # noqa: BLE001 - any failure is recorded
        return failed(exc, now)
    return {"head": head, "problems": len(problems)}


def _baseline(state: dict) -> tuple | None:
    """The rewrite of main the last check reported: (last checked head, main's head then, when it was found), or None."""
    return (state.get("head"), state["unlinked"], state.get("unlinked_found")) if state.get("unlinked") else None


def _start(old: dict) -> str | None:
    """Where the next check starts: the last checked head, or, once the founder accepted the rewrite reported now, the head
    accepted in its place. The old head pushed again is then a change like any other."""
    reported = _baseline(old)
    return reported[1] if reported and reported in merge_authority.baselines() else old.get("head")


def _outcome(fetch, number: int, sha: str) -> dict:
    pr = fetch(f"/repos/{main_guard.REPOSITORY}/pulls/{number}")
    now_at = (pr.get("head") or {}).get("sha")
    if pr.get("merged"):
        into = (pr.get("base") or {}).get("ref")
        return {"state": "MERGED_OTHER_BASE" if into != main_guard.BRANCH else "MERGED" if now_at == sha else "MERGED_OTHER_HEAD",
                "commit": pr.get("merge_commit_sha"),
                "by": (pr.get("merged_by") or {}).get("login"), "at": pr.get("merged_at")}
    return {"state": "OPEN"} if pr.get("state") == "open" else {"state": "CLOSED", "at": pr.get("closed_at")}


def failed(exc: Exception, now: datetime, unlinked: str | None = None) -> dict:
    """The check did not complete: checked_at stays, so attention() says it once it is stale. `unlinked`: main now, when its
    history does not lead back to the last checked head; only the founder can accept it as the new start."""
    old = merge_authority.read_state() or {}
    again = unlinked in (None, old.get("unlinked"))              # the same rewrite, still there: found once
    merge_authority.write_state({**old, "error": type(exc).__name__, "failed_at": now.isoformat(),
                                 "unlinked": unlinked or old.get("unlinked"),
                                 "unlinked_found": old.get("unlinked_found") if again else int(now.timestamp() * 1_000_000)})
    return {"error": type(exc).__name__}


def accept(checked: str, head: str, found: int) -> None:
    """The founder accepts `head` in place of a history that leads back to `checked`: exactly the rewrite the last check
    reported, found at `found`, or ValueError. The same rewrite made again later must be accepted again."""
    if _baseline(merge_authority.read_state() or {}) != (checked, head, found):
        raise ValueError("main's last check did not report that head; reload and review it again")
    merge_authority.accept_baseline(checked, head, found)


def _shown(kind: str) -> None:
    """Only a warning attention() gives now can be put away, so no record can silence one that comes later."""
    if kind not in [i["kind"] for i in _main(datetime.now(timezone.utc))]:
        raise ValueError("that warning is not shown any more; reload and review it again")


def acknowledge(commit: str, found: int) -> None:
    """The founder reviewed this commit on main, reported as unexpected at `found`. ValueError when that is not shown. The
    same commit pushed again later is a new finding."""
    _shown(f"main_change {commit} {found}")
    merge_authority.acknowledge(commit, found)


def accept_outcome(number: int, head: str, outcome: str, found: int) -> None:
    """The founder has seen this outcome of a merge call; ValueError when it is not the one shown. Each outcome is put away
    on its own: a closed PR that is reopened or closed again, or whose merge call completes after all, is shown again."""
    _shown(f"main_call {number} {head} {outcome} {found}")
    merge_authority.accept_outcome(number, head, outcome, found)


def _item(title, why, since, action, kind="main_watch", task=None, level="critical") -> dict:
    return {"task": task, "kind": kind, "title": title, "why": why, "since": since, "action": action, "level": level}


LOOK = "Check main on GitHub and the merge host (company-stage-c-merge)"


def attention(now: datetime | None = None) -> list[dict]:
    """What the founder must be shown, from the ledger alone. Nothing while no ledger is configured: no grant can be given then."""
    if not merge_authority.provisioned():
        return []
    now, out, unread = now or datetime.now(timezone.utc), [], None
    for part in (_main, _tokens, _merge_loop, _review_loop):     # an unreadable record hides only the parts that read it, and that is said
        try:
            out += part(now)
        except merge_authority.Unavailable as exc:
            unread = exc
        except (TypeError, ValueError, AttributeError, KeyError, RecursionError) as exc:    # a record of another shape
            unread = f"a record is malformed ({type(exc).__name__})"
    return out if unread is None else [_item("The merge authority records cannot be read", str(unread), None, LOOK), *out]


def _at(text) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _fresh(at: datetime | None, now: datetime, limit: timedelta) -> bool:
    return at is not None and -AHEAD <= now - at <= limit


def _tokens(now: datetime) -> list[dict]:
    """GitHub tokens the merge host could not show to be revoked, until the latest expiry each can have: per task and kind
    of token, the one that lives longest. `shown_from`: a merge token still inside its normal call is not a warning yet."""
    latest: dict = {}
    for token_id, t in merge_authority.tokens().items():
        until = _at((t or {}).get("expires_at"))
        if until is None:
            t, until = {"kind": "GitHub token", "why": f"its record token.{token_id} cannot be read"}, None
        elif until <= now or (_at(t.get("shown_from")) or now) > now:
            continue
        key = (t.get("task"), t.get("kind"), until is None)
        if key not in latest or (until is not None and until > latest[key][0]):
            latest[key] = (until, t)
    return [_item(f"{t.get('task') or 'merge host'}: {t.get('kind')} may be unrevoked",
                  f"{t.get('why')}; " + (f"it expires by {until.isoformat()}" if until else "its expiry is unknown"), None,
                  "The token expires on its own by the time shown; revoke the App installation token if it must end sooner",
                  "merge_token", t.get("task")) for until, t in latest.values()]


def _unhandled(name: str) -> list[dict]:
    """Rows of the shared database one of the merge host's loops could not handle on its last pass."""
    state = merge_authority.read_state(name) or {}
    return [_item(f"{p.get('row')}: the merge host cannot handle this row", p.get("why"), state.get("at"),
                  "Check that task and its stage-c-merge row in the database", "merge_host") for p in state.get("problems") or []]


def _merge_loop(now: datetime) -> list[dict]:
    return _unhandled(merge_authority.HOST_STATE)


def _review_loop(now: datetime) -> list[dict]:
    """And a loop that stopped, or never finished a pass, while the merge host is enabled and not paused."""
    host = merge_authority.read_state(merge_authority.HOST_STATE) or {}
    if host.get("enabled") is True and not host.get("paused"):
        at = _at((merge_authority.read_state(merge_authority.REVIEWS_STATE) or {}).get("at"))
        if not _fresh(at, now, REVIEWS_STALE):
            return [_item("The merge host's reviews have stopped", f"no review pass finished in {int(REVIEWS_STALE.total_seconds() // 60)} "
                          "minutes: a head without both verdicts stays unreviewed and cannot be merged", at and at.isoformat(),
                          "Check the merge host (company-stage-c-merge) and company-reasoner"),
                    *_unhandled(merge_authority.REVIEWS_STATE)]
    return _unhandled(merge_authority.REVIEWS_STATE)


def _main(now: datetime) -> list[dict]:
    state, made = merge_authority.read_state() or {}, merge_authority.calls()
    seen = merge_authority.acknowledged()
    out = [_item("main changed outside an authorized merge", p.get("what"), p.get("at"),
                 "Review that commit on GitHub; revert it there if it is not yours, then acknowledge it here",
                 f"main_change {p['commit']} {p['found']}") for p in state.get("problems") or []
           if (p["commit"], p["found"]) not in seen]
    if not _fresh(_at(state.get("checked_at")), now, STALE):
        # Also before the merge host was ever started: said, never hidden.
        out.append(_item("The merge host is not checking main", f"no completed check in {int(STALE.total_seconds() // 60)} minutes"
                         + (f" ({state['error']})" if state.get("error") else "") + ". The worker's scheduled check of main "
                         "(app.main_guard) is separate", state.get("checked_at"), LOOK if state else
                         "Expected until the merge host is started", level="critical" if state else "warning"))
    if (rewrite := _baseline(state)) and rewrite not in merge_authority.baselines():
        out.append(_item("main's history does not lead back to the last checked commit",
                         f"last checked {str(state.get('head'))[:12]}, now {state['unlinked'][:12]}: rewritten, or too many "
                         "commits to follow. Nothing on main is checked until you accept that head", state.get("failed_at"),
                         "Review every commit on main since the last checked one on GitHub, then accept the head here",
                         f"main_baseline {rewrite[0]} {rewrite[1]} {rewrite[2]}"))
    put_away = merge_authority.seen_outcomes()
    for number, sha in sorted(made):
        merge = (state.get("merges") or {}).get(f"{number}.{sha}") or {}
        outcome = merge.get("state")
        if outcome == "MERGED_OTHER_BASE":
            if (number, sha, "other_base", merge.get("found")) not in put_away:
                out.append(_item(f"PR #{number} was merged into another branch than main",
                                 f"head {sha[:12]}, merge {str(merge.get('commit'))[:12]}", merge.get("at"),
                                 "Review that merge on GitHub, then acknowledge it here", f"main_call {number} {sha} other_base {merge.get('found')}"))
        elif outcome == "CLOSED":
            # It can be reopened, and the request may still complete: only the founder can put this away.
            if (number, sha, "closed", merge.get("found")) not in put_away:
                out.append(_item(f"PR #{number} was closed, but its merge call was never proven dead",
                                 f"head {sha[:12]}: GitHub shows the PR closed and not merged. If it is reopened, the merge may "
                                 "still complete", None, "Do not reopen that PR. Then acknowledge it here; it is shown again if "
                                 "the PR is reopened or this merge call still completes", f"main_call {number} {sha} closed {merge.get('found')}"))
        elif outcome == "MERGED" and merge.get("late"):
            if (number, sha, "late", merge.get("found")) not in put_away:
                out.append(_item(f"PR #{number} was merged late", f"head {sha[:12]}, merge {str(merge.get('commit'))[:12]}: its merge call "
                                 "completed after GitHub had shown the PR not merged",
                                 merge.get("at"), "Review that merge on GitHub; revert it there if unwanted, then acknowledge it "
                                 "here", f"main_call {number} {sha} late {merge.get('found')}"))
        # Merged at another head: that PR is final, so this call can no longer land; main_guard judged the merge itself.
        elif outcome not in ("MERGED", "MERGED_OTHER_HEAD"):
            out.append(_item(f"PR #{number}: a merge may have been requested and GitHub does not show it",
                             f"head {sha[:12]}: {outcome or 'not read yet'}", None, "Check the PR on GitHub"))
    return out


def plain(value, depth: int = 6):
    """What is passed on of a record another process wrote: a text UTF-8 cannot carry as its escape, and nothing nested
    deeper than any record is. Either would fail the whole answer, and every warning in it."""
    if isinstance(value, str):
        return value.encode(errors="backslashreplace").decode()
    if isinstance(value, (dict, list)):
        if not depth:
            return "(not readable)"
        return ({str(plain(k)): plain(v, depth - 1) for k, v in value.items()} if isinstance(value, dict)
                else [plain(v, depth - 1) for v in value])
    return value


def merge_view(task, number: int | None, head: str | None) -> dict:
    """What the founder sees beside the merge button, from the ledger: the host's reviews of this head, the text they
    judged, the rejections and lost answers recorded elsewhere (this head under other tasks, this change at any head,
    and other heads of this task or this PR; verdict None: the answer was lost), and GitHub's answer for the merge calls of this PR. Raises merge_authority.Unavailable, or for a record of another
    shape what reading it raises."""
    reviews = []
    tried = ((merge_authority.read_try(task.key, head) or {}) if head else {}).get("out") or {}
    for provider in merge_review.PROVIDERS if head else ():
        r = merge_authority.read_review(task.key, head, provider)
        if r is None and provider == merge_review.REPLACED and (r := merge_authority.read_review(task.key, head, merge_review.FALLBACK)):
            provider = merge_review.FALLBACK                     # who reviewed, and in whose place
        reviews.append({"provider": provider, **({"instead_of": merge_review.REPLACED} if provider == merge_review.FALLBACK else {}), **({k: r.get(k) for k in ("verdict", "findings", "base", "at", "contract")}
                                                 if r else {"verdict": None, "why": tried[provider] if isinstance(tried.get(provider), str) else None})})
    merges = (merge_authority.read_state() or {}).get("merges") or {}
    found = [(t, p, head, r) for t, p, r in (merge_review.rejections(head) if head else ()) if t != task.key]
    change = merge_review.known_change(task.key, head) if head else None
    other = [{"task": t, "provider": p, "head": sha, **{k: r.get(k) for k in ("verdict", "findings", "at", "pr")},
              "same_change": True if sha == head else r["diff"] == change if change and r.get("diff") else None}
             for t, p, sha, r in found + merge_review.refused_elsewhere(task.key, number, head, change)]
    return plain({"pr": number, "head": head, "reviews": reviews, "rejected_elsewhere": other,
            "denial": merge_review.denial(task, number, head) if head else None,
            "calls": [{"head": sha, **(merges.get(f"{n}.{sha}") or {"state": "NOT_READ_YET"})}
                      for n, sha in sorted(merge_authority.calls()) if n == number]})
