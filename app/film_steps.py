"""The agent steps of a film before its narration: script, source check, revision, shot plan, translation.

    youtube-auto prepares the inputs  ->  POST /webhooks/youtube-film-step
        -> the film's one task (app/film.py) becomes READY for the agent of that step
    worker: one run without tools; the answer is kept on the run and the task waits for the next step
    youtube-auto reads the answer     ->  GET /youtube/film-step/{film}?hash=
        -> measures it, asks for a revision or sends the next step

A film stays one task. A step never moves it to REVIEW or DONE: the founder accepts the finished film. A step that failed its
attempts BLOCKS the task and is visible as any blocked task.

Trust: what an agent is told to do is the text below, in Git. Everything that arrives with the request (research, web text,
earlier answers) is external data, and the answer is data too: it opens no task, no note and no later prompt by itself.
"""
import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, enums, film, keys, models
from app.redact import redact

PROJECT = "youtube-auto"        # its status is the founder's switch: the worker skips the steps while it is not ACTIVE
REQUESTED = "FILM_STEP_REQUESTED"
STOPPED = "task.film-step-stopped"
PIECE = 8000                    # one external item of the prompt; the redactor scans no more than this at once
MAX_INPUT_CHARS = 200_000
MAX_PER_STEP, MAX_PER_FILM = 9, 60      # requests per step (and language), and per film: three parts, three tries
MAX_ITEMS, MAX_ITEM_CHARS = 50, 4000    # what a run may deliver; more is refused, never cut
LANGUAGES = {"ar": "Arabic", "de": "German", "es": "Spanish", "fr": "French", "hi": "Hindi", "id": "Indonesian",
             "ja": "Japanese", "pt": "Portuguese", "ru": "Russian"}


class Refused(ValueError):
    """The request cannot be taken now; nothing was changed."""


@dataclass(frozen=True)
class Step:
    agent: str
    brief: str
    criteria: str


# Asked only for a total, a measured run wrote 14 parts of 250 words and was 400 words short: the parts carry the length.
_NARRATION = """Length: 16 parts of 240 to 280 words each, 3,900 to 4,400 words in total; a shorter text is rejected. Each part is one action
item, begins with a full sentence and has no title.
One question carries the film. The first 40 words say who, where and what danger. A new question or turn every 150 to 220 words.
Concrete names and actions. Vary the sentences: most have 8 to 22 words, a very short one only for weight, none over 40. Plain paragraphs separated by one blank line: no
headings, lists, notes or source marks.
Use only facts in the research. Where the sources disagree, say so or leave the detail out. Never invent speech, thoughts or
feelings. Tell it in your own sentences; quote rarely and briefly, and name who said it.
The audience hears only the film: never mention the research, the inputs, a check or what a source file lacks."""

STEPS = {
    "script": Step("research", f"""Write the complete English narration of a 24 to 30 minute documentary from the research in the inputs.
If earlier narrations are among the inputs, do not repeat their opening, question or ending.
{_NARRATION}""", "The action items joined in order are the whole narration, 16 parts, 3,900 to 4,400 words."),
    # Another agent than the writer: nobody approves their own work.
    "source-check": Step("supervisor", """Compare the narration in the inputs with the research in the inputs, sentence by sentence.
Look at every date, figure, name, quotation, cause and claim of a first or an only.
Return one item per problem, the most serious first, at most 45. It starts with one of two words:
"MUST FIX:" when the research contradicts the sentence, when it states as fact what the research calls disputed, or when a date,
figure, name, quotation or cause is not in the research at all, even if you believe it.
"NOTE:" for everything smaller: one witness not named, loose wording, a scene detail nobody disputes.
Then the sentence word for word, what the research says, and the smallest correction. A plain summary or a question that follows from
supported facts is no problem, nor is the usual value of an old unit. Then one last item: "TOTAL:", the number of claims you compared, and the number of MUST FIX and NOTE.""",
                         "Every item starts with MUST FIX: or NOTE:, except the last, which starts with TOTAL: and gives the counts."),
    "revision": Step("research", f"""Correct the narration in the inputs. Apply every correction in the list of problems in the inputs and leave
every other sentence word for word as it is. Add no new claim: where a correction offers deleting, delete, and join the sentences
around it. Return the whole narration, not only the changed sentences.
{_NARRATION}""", "The action items joined in order are the whole corrected narration, 16 parts, 3,900 to 4,400 words."),
    "shot-plan": Step("research", """Plan the pictures for the numbered narration sentences in the inputs.
Return JSON objects, one per line: {"s":[first,last],"g":"picture-name"} for each shot, in order. The shots cover every sentence
exactly once, from the first number to the last. A shot has at most 46 words. The same picture at most twice in a row. At least
one different picture for every 8 sentences. For a map the name starts with "h:".
After the last shot, one line per picture: {"picture":"picture-name","description":"..."} with place, period, light and framing as
the sentence needs it, without writing in the picture, the face of a real person, a brand or somebody's work as an example.
Names are lowercase letters, digits and hyphens.""",
                      "Every line is one JSON object; the shots cover all sentences in order; every picture has its description."),
    "edit-plan": Step("research", """Write the settings of the finished edit from the numbered narration sentences and the list of pictures in the inputs.
Return JSON objects, one per line, in this order:
{"title":"..."} three times: each at most 70 characters, true to the film, no two built the same way, the strongest first.
{"description":"..."} once: 60 to 120 words that say who, where, when and what is at stake, without links.
{"tag":"..."} 8 to 12 times.
{"section_end":number,"name":"..."} for each of 14 to 20 parts, in order: the last sentence of the part and its short name. The last
one is the last sentence of the film.
{"caption":number,"title":"...","subtitle":"..."} 8 to 14 times: the sentence where a person, ship or place first matters, its name, and
its role or date. Only what the narration says.
{"picture":"name","indoors":true or false,"wind":number,"water":number} once for every picture: how loud wind and water are there, from
0 to 1.5.""", "Every line is one JSON object of the named kinds; every picture has its line; sentence numbers exist and ascend."),
    "translation": Step("research", """Translate the numbered English narration lines in the inputs into {language} for subtitles.
Return every line as its number, one tab and the translation: one line each, the same order, none merged, split or left out.
Keep figures, dates and names. Do not convert units. Write as people speak.""",
                        "Exactly one numbered line for every input line, in the same order."),
}


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:32]


def request_hash(film_key: str, step: str, language: str | None, inputs: list[dict]) -> str:
    """The identity of a request: the same request is the same step, a changed input is a new one."""
    return _digest(film_key, step, language, inputs)


def current(task: models.Task) -> dict | None:
    """The step this task carries, or None for every other task."""
    ctx = task.context if isinstance(task.context, dict) else {}
    value = ctx.get("film_step")
    return value if isinstance(value, dict) else None


def contract(value: dict | None) -> tuple[str, str, str] | None:
    """(agent, brief, criteria) of a stored step, from this file; None when it is not one of ours."""
    step = STEPS.get(value.get("step")) if value and isinstance(value.get("step"), str) else None
    if step is None:
        return None
    language = value.get("language")
    if (value["step"] == "translation") != (isinstance(language, str) and language in LANGUAGES):
        return None
    return step.agent, step.brief.replace("{language}", LANGUAGES.get(language, "")), step.criteria


def inputs_of(db: Session, task: models.Task) -> list[dict] | None:
    """The inputs of the task's step, only if they are exactly what the request was accepted with."""
    value = current(task) or {}
    event = db.get(models.Event, value["event_id"]) if type(value.get("event_id")) is int else None
    if event is None or event.event_type != REQUESTED or event.task_id != task.id:
        return None
    payload = event.payload or {}
    inputs = payload.get("inputs")
    if not isinstance(inputs, list) or request_hash(payload.get("film"), value.get("step"), value.get("language"), inputs) != value.get("hash"):
        return None
    return inputs


def pieces(inputs: list[dict]) -> list[str]:
    """The inputs as external items of at most PIECE characters. Nothing is cut: a long text becomes several items."""
    out = []
    for item in inputs:
        text, total = item["text"], -(-len(item["text"]) // (PIECE - 200))
        for n in range(total):
            out.append(f"[{item['name']}, part {n + 1} of {total}]\n" + text[n * (PIECE - 200):(n + 1) * (PIECE - 200)])
    return out


def _windows(text: str) -> list[str]:
    """The whole text in overlapping parts, each as long as the redactor scans at once: a secret that one border cuts is whole in
    the next part."""
    half, back, out = PIECE // 2, 200, []
    for n in range(0, max(len(text) - half + back, 1), half):
        # From the start of a word: half a word can look like a key ("ri|sk-assessment-framework").
        start = max(text.rfind(" ", max(n - back, 0), n), text.rfind("\n", max(n - back, 0), n)) + 1 or n
        out.append(text[start:start + PIECE])
    return out


def problem(actions: list[str]) -> str | None:
    """Why this answer cannot be delivered whole, or None. Its content is measured by youtube-auto."""
    if not actions or not all(a.strip() for a in actions):
        return "film step without a complete deliverable in actions"
    if len(actions) > MAX_ITEMS or any(len(a) > MAX_ITEM_CHARS for a in actions):
        return f"film step deliverable is over {MAX_ITEMS} items or {MAX_ITEM_CHARS} characters in one item"
    if any(redact(a) != a for a in actions):
        return "film step deliverable contains text that would be redacted"
    return None


def _open(db: Session, film_key: str, title: str | None, project: models.Project) -> models.Task:
    unit = db.scalar(select(models.BusinessUnit).where(models.BusinessUnit.key == "youtube"))
    return film.open_task(db, film_key, title, status=enums.TaskStatus.WAITING_EXTERNAL,
                          business_unit_id=project.business_unit_id or (unit.id if unit else None), project_id=project.id,
                          reason="first agent step of this film")


def submit(db: Session, *, film_key: str, step: str, inputs: list[dict], language: str | None = None,
           title: str | None = None) -> dict:
    """Give the film's task its next step. The same request again only answers with its status."""
    if contract({"step": step, "language": language}) is None:
        raise Refused("a translation needs one of the known languages, and no other step has one")
    if sum(len(i["text"]) for i in inputs) > MAX_INPUT_CHARS:
        raise Refused(f"the inputs are over {MAX_INPUT_CHARS} characters")
    if any(redact(p) != p for p in pieces(inputs)) or any(redact(w) != w for i in inputs for w in _windows(i["text"])):
        raise Refused("an input contains text that looks like a secret")
    digest, key = request_hash(film_key, step, language, inputs), f"film:{film_key}"
    project = db.scalar(select(models.Project).where(models.Project.key == PROJECT))
    if project is None:
        raise Refused(f"project '{PROJECT}' does not exist")
    task = film.newest_task(db, key)
    if task is None:
        try:
            task = _open(db, film_key, title, project)
        except keys.DuplicateOpenWork:      # a concurrent first request won
            db.rollback()
            task = film.newest_task(db, key)
    known = _status(db, task, digest)
    if known["status"] != "UNKNOWN":
        db.rollback()
        return known
    # A block of our own (attempts used up, or the agent asked for help) may be answered with a different request. Every other
    # status is somebody's decision or work in progress; so is our block once somebody else has changed the task.
    value = current(task)
    ours = value is not None and value.get("stopped") is True and film.own_block(db, task, STOPPED)
    if not film.between_steps(task) and not ours:
        status = task.status.value
        db.rollback()
        raise Refused(f"the film's task is {status}; it takes a step only between two steps")
    earlier = [e.payload or {} for e in db.scalars(select(models.Event).where(
        models.Event.task_id == task.id, models.Event.event_type == REQUESTED))]
    same = sum((p.get("step"), p.get("language")) == (step, language) for p in earlier)
    if len(earlier) >= MAX_PER_FILM or same >= MAX_PER_STEP:
        db.rollback()
        raise Refused(f"limit reached: {same} requests for this step, {len(earlier)} for this film")
    agent = db.scalar(select(models.Agent).where(models.Agent.key == STEPS[step].agent))
    if agent is None:
        db.rollback()
        raise Refused(f"agent '{STEPS[step].agent}' does not exist")
    before = audit.snapshot(task)
    # A film that its runner opened has no project: without one the founder's project switch would not hold this step.
    task.project_id, task.business_unit_id = project.id, project.business_unit_id or task.business_unit_id
    event = models.Event(event_type=REQUESTED, source=film.ACTOR, severity=enums.Severity.INFO, task_id=task.id,
                         project_id=task.project_id, business_unit_id=task.business_unit_id,
                         payload={"title": f"Film {film_key}: {step}" + (f" ({language})" if language else ""),
                                  "film": film_key, "step": step, "language": language, "inputs": inputs})
    db.add(event)
    db.flush()
    # Another step makes an earlier "ready" untrue: the Desk offers to accept a film only while its runner says so.
    kept = {k: v for k, v in (task.context or {}).items() if k != "film_state"}
    task.context = {**kept, "film_step": {"step": step, "language": language, "hash": digest,
                                                          "event_id": event.id}}
    task.assigned_agent_id, task.status = agent.id, enums.TaskStatus.READY
    task.retry_count, task.error = 0, None
    audit.record(db, actor=film.ACTOR, action="task.film-step", entity_type="task", entity_key=task.key,
                 reason=f"{step}{f' ({language})' if language else ''}: request {digest}", before=before,
                 after=audit.snapshot(task), task_id=task.id)
    db.commit()
    return _status(db, task, digest)


def _status(db: Session, task: models.Task, digest: str) -> dict:
    out = {"task": task.key, "hash": digest, "output": None, "reason": None}
    for run in db.scalars(select(models.AgentRun).where(models.AgentRun.task_id == task.id,
                                                        models.AgentRun.status == enums.AgentRunStatus.SUCCEEDED)
                          .order_by(models.AgentRun.id.desc())):
        calls = run.tool_calls or {}
        if calls.get("film_step") == digest and isinstance(calls.get("film_output"), list):
            return {**out, "status": "READY", "output": calls["film_output"]}
    asked = any(request_hash(p.get("film"), p.get("step"), p.get("language"), p.get("inputs")) == digest
                for p in (e.payload or {} for e in db.scalars(select(models.Event).where(
                    models.Event.task_id == task.id, models.Event.event_type == REQUESTED))))
    if not asked:
        return {**out, "status": "UNKNOWN"}
    value = current(task) or {}
    if task.status in film.CLOSED:
        return {**out, "status": "FAILED", "reason": "the film's task moved on without this step"}
    if value.get("hash") != digest:      # another step came after it; submit takes it again once the film is free
        return {**out, "status": "UNKNOWN", "reason": "the step is not queued; send the request again"}
    if task.status == enums.TaskStatus.BLOCKED:
        return {**out, "status": "FAILED", "reason": task.error or "the film's task is blocked"}
    if film.between_steps(task):      # a person gave the film back without an answer to this request: nothing is queued
        return {**out, "status": "UNKNOWN", "reason": "the step is not queued; send the request again"}
    if task.status not in (enums.TaskStatus.READY, enums.TaskStatus.QUEUED, enums.TaskStatus.IN_PROGRESS):
        return {**out, "status": "FAILED", "reason": f"the film's task is {task.status.value}"}
    return {**out, "status": "PENDING"}


def status(db: Session, film_key: str, digest: str) -> dict:
    task = db.scalar(select(models.Task).where(models.Task.dedupe_key == f"film:{film_key}")
                     .order_by(models.Task.id.desc()).limit(1))
    if task is None:
        return {"task": None, "hash": digest, "status": "UNKNOWN", "output": None, "reason": None}
    return _status(db, task, digest)


def finish(task: models.Task) -> None:
    """An accepted answer: the task waits for the next request, with no agent on it."""
    task.status, task.assigned_agent_id = enums.TaskStatus.WAITING_EXTERNAL, None
    step = current(task) or {}
    task.result, task.error = f"Film step finished: {step.get('step')}", None
    task.context = {**(task.context or {}), "film_step": {**step, "finished": True}}


def stop(db: Session, task: models.Task, why: str) -> None:
    """The step's attempts are used up, or its agent asked for help. Never FAILED: that would close the film. The audit row is
    what proves later that this block is ours."""
    task.status, task.error = enums.TaskStatus.BLOCKED, why
    task.context = {**(task.context or {}), "film_step": {**(current(task) or {}), "stopped": True}}
    audit.record(db, actor="company-worker", action=STOPPED, entity_type="task", entity_key=task.key, reason=why[:500],
                 after={"status": task.status.value}, task_id=task.id)
