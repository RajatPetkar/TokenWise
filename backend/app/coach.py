"""Cloud teaching opportunities, local-only shadow inference and project skill evidence."""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import learning, memory, routing, storage, training, workspace
from .config import settings
from .intent import recognize

router = APIRouter(prefix="/api/learning")
logger = logging.getLogger(__name__)
ATTACHMENT = re.compile(r"(?m)^[^\n:]{1,255}\.\w+:\n")
EXCLUDE = re.compile(r"(?i)\b(?:do not|don't|never) (?:save|remember|store|train|learn)\b")
LABELS = {**routing.LABELS, "complex": "Complex requests", "unknown": "Other requests"}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning_settings (
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        discover INTEGER NOT NULL DEFAULT 1, shadow INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS learning_project
                  ON learning_settings(coalesce(project_id,0))""")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        turn INTEGER UNIQUE NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
        created TEXT DEFAULT CURRENT_TIMESTAMP, decision TEXT NOT NULL,
        state TEXT NOT NULL, local_model TEXT, local_answer TEXT, elapsed INTEGER,
        comparison TEXT, note TEXT, vote TEXT)""")
    # Edits change the reference answer. Never carry an earlier comparison forward.
    db.execute("""CREATE TRIGGER IF NOT EXISTS learning_invalidate AFTER UPDATE ON turns
        WHEN OLD.answer!=NEW.answer OR NEW.rating=-1
        BEGIN DELETE FROM learning_reviews WHERE turn=OLD.id; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS learning_forget AFTER DELETE ON memories
        WHEN OLD.kind='example' AND OLD.turn IS NOT NULL
        BEGIN DELETE FROM learning_reviews WHERE turn=OLD.turn; END""")
    db.execute("""UPDATE learning_reviews SET state='skipped',note='Server restarted'
                  WHERE state IN ('waiting','running')""")


def options(db, project):
    row = db.execute(
        "SELECT discover,shadow FROM learning_settings WHERE project_id IS ?", (project,)
    ).fetchone()
    return {"discover": bool(row["discover"]) if row else True, "shadow": bool(row and row["shadow"])}


class Options(BaseModel):
    discover: bool
    shadow: bool


@router.put("/options")
def configure(body: Options, project_id: int | None = None):
    with storage.database() as db:
        workspace.project(db, project_id)
        db.execute(
            "INSERT OR REPLACE INTO learning_settings VALUES (?,?,?)",
            (project_id, body.discover, body.shadow),
        )
        if not body.shadow:
            db.execute(
                """UPDATE learning_reviews SET state='skipped',note='Shadow mode turned off'
                WHERE state IN ('waiting','running') AND turn IN
                (SELECT id FROM turns WHERE project_id IS ?)""",
                (project_id,),
            )
    return body.model_dump()


@router.delete("/shadows")
def clear_shadows(project_id: int | None = None):
    with storage.database() as db:
        workspace.project(db, project_id)
        db.execute(
            """DELETE FROM learning_reviews WHERE decision='excluded'
            AND turn IN (SELECT id FROM turns WHERE project_id IS ?)""",
            (project_id,),
        )
        db.execute(
            """UPDATE learning_reviews SET state='off',local_model=NULL,
            local_answer=NULL,elapsed=NULL,comparison=NULL,note=NULL,vote=NULL
            WHERE state!='off' AND turn IN (SELECT id FROM turns WHERE project_id IS ?)""",
            (project_id,),
        )
    return {"ok": True}


def private(text):
    return learning.SECRET.search(text) or ATTACHMENT.search(text) or EXCLUDE.search(text)


def eligible(prompt, answer, intent):
    if (
        not prompt.strip()
        or not answer.strip()
        or len(prompt) > 4000
        or len(answer) > 8000
        or private(prompt + "\n" + answer)
        or learning.ACCEPT.fullmatch(prompt.strip())
        or learning.RECALL.fullmatch(prompt.strip())
        or learning.extract(prompt)[0]
        or intent.reason in ("Time-sensitive request", "Specialized or high-risk request")
    ):
        return False
    return not re.fullmatch(r"(?i)(hi|hello|hey|ok|bye)[.! ]*", prompt.strip())


def assessment(prompt, answer, local, intent, structured=False):
    """An exact match is agreement only. A format check cannot judge factual quality."""
    task = "json" if structured else intent.task
    kwargs = {"prompt": "json object" if structured else prompt, "calculation": intent.calculation}
    if routing.invalid(task, answer, "stop", **kwargs):
        return "reference", "Cloud answer failed a local check"
    if problem := routing.invalid(task, local, "stop", **kwargs):
        return "gap", problem
    if task == "math":
        return "verified", "Both answers pass the calculator check"
    if task == "json":

        def canonical(content):
            return json.dumps(json.loads(content), sort_keys=True)

        if canonical(answer) == canonical(local):
            return "match", "Same JSON value"
    if local.strip() == answer.strip():
        return "match", "Same text"
    return "different", "Different answers · judge them side by side"


@dataclass
class Job:
    id: int
    project: int | None
    model: str
    messages: list
    structured: bool


def record(db, queue, meta, messages, answer, intent, cfg, structured):
    # A failed suggestion must never roll back the visible answer or its usage entry.
    db.execute("SAVEPOINT discovery")
    try:
        job = discover(db, queue, meta, messages, answer, intent, cfg, structured)
        if job:
            queue.put_nowait(job)
    except Exception:
        db.execute("ROLLBACK TO discovery")
        logger.exception("Unable to index completed turn %s", meta["id"])
    finally:
        db.execute("RELEASE discovery")


def discover(db, queue, meta, messages, answer, intent, cfg, structured):
    project = db.execute("SELECT project_id FROM turns WHERE id=?", (meta["id"],)).fetchone()[0]
    opts = options(db, project)
    if not (opts["discover"] or opts["shadow"]) or not memory.enabled(db):
        return
    prompt = messages[-1]["content"]
    if not eligible(prompt, answer, intent):
        return
    # A standalone training pair must make sense without the original conversation.
    standalone = (
        intent.context == "independent"
        and "follow-up" not in intent.reason.lower()
        and not (intent.calculation and not recognize(prompt).calculation)
    )
    teach = (
        opts["discover"]
        and standalone
        and not routing.invalid(
            "json" if structured else intent.task,
            answer,
            "stop",
            "json object" if structured else prompt,
            calculation=intent.calculation,
        )
    )
    duplicate = db.execute(
        """SELECT 1 FROM memories WHERE project_id IS ? AND kind='example'
            AND prompt=? COLLATE NOCASE AND content=? AND turn IS NOT ?""",
        (project, prompt, answer, meta["id"]),
    ).fetchone()
    if teach and not duplicate:
        duplicate = db.execute(
            """SELECT 1 FROM learning_reviews r JOIN turns t ON t.id=r.turn
            WHERE t.project_id IS ? AND r.decision!='excluded' AND t.prompt=? COLLATE NOCASE
            AND t.answer=? LIMIT 1""",
            (project, prompt, answer),
        ).fetchone()
    decision = "review" if teach and not duplicate else "excluded"
    state, note, model = "off", None, None
    if opts["shadow"]:
        if sum(len(m["content"]) for m in messages) > 6500 or any(
            private(m["content"]) for m in messages
        ):
            state, note = "skipped", "Long or sensitive context"
        elif queue.full():
            state, note = "skipped", "Shadow queue full"
        else:
            row = db.execute(
                "SELECT tag FROM training_runs WHERE project_id IS ? AND active=1", (project,)
            ).fetchone()
            model = row[0] if row else cfg.ollama_model
            state = "waiting"
    if state == "off" and decision == "excluded":
        return
    key = db.execute(
        """INSERT INTO learning_reviews(turn,decision,state,local_model,note)
             VALUES (?,?,?,?,?)""",
        (meta["id"], decision, state, model, note),
    ).lastrowid
    # Retain a bounded review window. Training examples remain governed by Memory.
    db.execute(
        """DELETE FROM learning_reviews WHERE id IN (
        SELECT r.id FROM learning_reviews r JOIN turns t ON t.id=r.turn
        WHERE t.project_id IS ? ORDER BY r.id DESC LIMIT -1 OFFSET 200)""",
        (project,),
    )
    if state == "waiting":
        return Job(key, project, model, messages, structured)


async def infer(job):
    """Only a confirmed on-device model on the loopback Ollama endpoint is eligible."""
    async with httpx.AsyncClient(base_url=training.address(), timeout=25, trust_env=False) as client:
        tags = (await client.get("tags")).raise_for_status().json()["models"]
        names = {m["name"] for m in tags if not m.get("remote_model") and not m.get("remote_host")}
        if job.model.lower().endswith(("-cloud", ":cloud")) or not names.intersection(
            {job.model, job.model + ":latest"}
        ):
            raise ValueError("Local model unavailable")
        payload = {
            "model": job.model,
            "messages": job.messages,
            "stream": False,
            "options": {"temperature": 0, "num_predict": 384},
        }
        if job.structured:
            payload["format"] = "json"
        data = (await client.post("chat", json=payload)).raise_for_status().json()
        text = data["message"]["content"]
        if (
            not data.get("done")
            or data.get("done_reason") == "length"
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > 8000
            or private(text)
        ):
            raise ValueError("Incomplete or sensitive local result")
        return text


def pending(db, job):
    return db.execute(
        """SELECT t.answer FROM learning_reviews r JOIN turns t ON t.id=r.turn
        WHERE r.id=? AND t.project_id IS ? AND r.state IN ('waiting','running')""",
        (job.id, job.project),
    ).fetchone()


def skip(key, note):
    with storage.database() as db:
        db.execute(
            """UPDATE learning_reviews SET state='skipped',note=? WHERE id=?
                   AND state IN ('waiting','running')""",
            (note, key),
        )


async def compare(job):
    with storage.database() as db:
        row = pending(db, job)
        if not row:
            return
        if not memory.enabled(db) or not options(db, job.project)["shadow"]:
            return skip(job.id, "Learning paused")
        if db.execute(
            "SELECT 1 FROM training_runs WHERE status IN ('training','deploying')"
        ).fetchone():
            return skip(job.id, "Training in progress")
        if not db.execute(
            "UPDATE learning_reviews SET state='running' WHERE id=? AND state='waiting'", (job.id,)
        ).rowcount:
            return
    start = time.monotonic()
    try:
        local = await asyncio.wait_for(infer(job), timeout=30)
    except (httpx.HTTPError, TimeoutError, TypeError, KeyError, ValueError, AttributeError):
        skip(job.id, "Check local Ollama, model availability or output limits")
        return
    elapsed = round((time.monotonic() - start) * 1000)
    prompt = job.messages[-1]["content"]
    intent = recognize(prompt, job.messages[:-1], job.structured)
    local = "".join(routing.clean(intent.task, [local]))
    result, note = assessment(prompt, row["answer"], local, intent, job.structured)
    with storage.database() as db:
        if not pending(db, job):
            return
        if not memory.enabled(db) or not options(db, job.project)["shadow"]:
            return skip(job.id, "Learning paused")
        db.execute(
            """UPDATE learning_reviews SET state='done',local_answer=?,elapsed=?,comparison=?,note=?
               WHERE id=? AND state='running'""",
            (local, elapsed, result, note, job.id),
        )


async def consume(queue):
    while True:
        job = await queue.get()
        try:
            await compare(job)
        except asyncio.CancelledError:
            skip(job.id, "Server stopped")
            raise
        except Exception:
            logger.exception("Local shadow comparison failed for review %s", job.id)
            skip(job.id, "Comparison unavailable")
        finally:
            queue.task_done()
            del job


class Review(BaseModel):
    action: Literal["approve", "dismiss", "restore", "local", "cloud", "tie", "neither", "clear"]


@router.post("/reviews/{item}")
def review(item: int, body: Review, project_id: int | None = None):
    with storage.database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT r.*,t.prompt,t.answer,t.rating,m.id AS memory,m.source,
                   m.prompt AS example_prompt,m.content AS example_answer FROM learning_reviews r
                   JOIN turns t ON t.id=r.turn LEFT JOIN memories m ON m.turn=r.turn AND m.kind='example'
                   WHERE r.id=? AND t.project_id IS ?""",
            (item, project_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Review unavailable. Refresh the dashboard.")
        action = body.action
        if action in ("local", "cloud", "tie", "neither", "clear"):
            if row["state"] != "done":
                raise HTTPException(409, "This comparison is unavailable.")
            db.execute(
                "UPDATE learning_reviews SET vote=? WHERE id=?",
                (None if action == "clear" else action, item),
            )
        else:
            if row["decision"] == "excluded":
                raise HTTPException(409, "This answer is not eligible for training.")
            if row["decision"] != ("dismissed" if action == "restore" else "review"):
                raise HTTPException(409, "This review has changed. Refresh the dashboard.")
            if action == "approve":
                if not memory.enabled(db):
                    raise HTTPException(409, "Refresh your queue and check the Memory switch.")
                if row["memory"]:
                    if (row["prompt"], row["answer"]) != (row["example_prompt"], row["example_answer"]):
                        raise HTTPException(409, "This example changed. Review it in Training.")
                    db.execute(
                        """UPDATE memories SET source='Approved in Learning',updated=CURRENT_TIMESTAMP
                            WHERE id=? AND source='Automatic'""",
                        (row["memory"],),
                    )
                else:
                    db.execute(
                        """INSERT INTO memories(kind,prompt,content,source,turn,project_id)
                           VALUES('example',?,?,'Approved in Learning',?,?)""",
                        (row["prompt"], row["answer"], row["turn"], project_id),
                    )
            decision = {"approve": "approved", "dismiss": "dismissed", "restore": "review"}[action]
            db.execute("UPDATE learning_reviews SET decision=? WHERE id=?", (decision, item))
    return {"ok": True}


def opportunity(item):
    """A failed check or explicit judgment outranks mere wording differences."""
    if item["vote"] == "cloud":
        return 100, "You preferred the cloud answer"
    if item["vote"] in ("local", "tie", "neither"):
        return 0, "Your comparison did not favor cloud"
    if item["comparison"] == "gap":
        return 95, item["note"]
    if item["comparison"] in ("match", "verified"):
        return 5, "Local already agreed"
    if item["fallback"]:
        return 90, "Auto rejected the local draft"
    if item["retry"]:
        return 85, "Cloud answered a retry"
    if item["helpful"]:
        return 80, "You marked the answer helpful"
    if item["comparison"] == "different":
        return 50, "Different local answer · review quality"
    return 30, "Cloud example for a local skill"


def reviews(db, project):
    rows = db.execute(
        """SELECT r.*,t.prompt,t.answer,t.chat,t.meta,t.rating,m.id AS memory,
           m.source,m.prompt AS example_prompt,m.content AS example_answer,
           (SELECT max(s.run) FROM training_sources s JOIN training_runs u ON s.run=u.id
            WHERE s.memory=m.id AND u.status='completed') AS lastRun FROM learning_reviews r
           JOIN turns t ON t.id=r.turn LEFT JOIN memories m ON m.turn=t.id AND m.kind='example'
           WHERE t.project_id IS ? ORDER BY r.id DESC LIMIT 200""",
        (project,),
    )
    for row in rows:
        meta = json.loads(row["meta"])
        item = dict(row)
        del item["meta"]
        item.update(
            task=meta.get("task") or "unknown",
            provider=meta.get("provider"),
            model=meta.get("model"),
            cloudMs=meta.get("elapsedMs"),
            fallback=bool(meta.get("fallback")),
            retry=bool(meta.get("retry_of")),
            helpful=item.pop("rating") == 1,
        )
        actual = (item.pop("example_prompt"), item.pop("example_answer"))
        if item["memory"] and actual != (item["prompt"], item["answer"]):
            item["decision"] = "excluded"
        if item["decision"] == "review" and item["source"] and item["source"] != "Automatic":
            item["decision"] = "approved"
        item["priority"], item["reason"] = opportunity(item)
        yield item


def improvements(db, project):
    """Compare the same examples at baseline and best epoch. Keep holdout scores separate."""
    result = {}
    runs = db.execute(
        """SELECT id,best,metrics FROM training_runs WHERE project_id IS ?
                    AND status='completed' ORDER BY id DESC LIMIT 30""",
        (project,),
    )
    for row in runs:
        points = json.loads(row["metrics"])
        if not points or row["best"] >= len(points):
            continue
        first = {e["id"]: e for e in points[0]["examples"]}
        last = {e["id"]: e for e in points[row["best"]]["examples"]}
        samples = db.execute(
            """SELECT s.memory,s.split,s.origin,m.prompt FROM training_sources s
                         JOIN memories m ON m.id=s.memory WHERE s.run=?""",
            (row["id"],),
        )
        groups = {}
        for sample in samples:
            task = json.loads(sample["origin"]).get("task")
            if not task or task == "memory":
                task = recognize(sample["prompt"]).task
            key = (task, sample["split"])
            if sample["memory"] in first and sample["memory"] in last:
                groups.setdefault(key, []).append(sample["memory"])
        for (task, split), ids in groups.items():
            scores = result.setdefault(task, {})
            if split in scores:
                continue
            scores[split] = {
                "run": row["id"],
                "count": len(ids),
                "before": sum(first[i]["loss"] for i in ids) / len(ids),
                "after": sum(last[i]["loss"] for i in ids) / len(ids),
            }
    return result


def skills(db, project, items, model):
    changes = improvements(db, project)
    result = {}

    def skill(task):
        return result.setdefault(
            task,
            {
                "id": task,
                "name": LABELS.get(task, task),
                "checks": "Untested",
                "local": 0,
                "cloud": 0,
                "fallback": 0,
                "positive": 0,
                "negative": 0,
                "queue": 0,
                "comparable": 0,
                "gaps": 0,
                "unjudged": 0,
                "changes": changes.get(task, {}),
            },
        )

    for task in (*LABELS, *changes):
        skill(task)
    for check in db.execute("SELECT * FROM local_checks WHERE model=?", (model,)):
        skill(check["task"])["checks"] = (
            "Expired" if routing.needs_check(check) else ("Passed" if check["passed"] else "Failed")
        )
    rows = db.execute(
        """SELECT id,meta,rating,edited FROM turns WHERE project_id IS ?
            ORDER BY id DESC LIMIT 500""",
        (project,),
    )
    retried = set()
    for row in rows:
        meta = json.loads(row["meta"])
        task = meta.get("task")
        if task in (None, "memory", "agent"):
            continue
        if meta.get("retry_of"):
            retried.add(meta["retry_of"])
        entry = skill(task)
        if meta.get("mode") == "cloud":
            entry["cloud"] += 1
            entry["fallback"] += int(bool(meta.get("fallback")))
        elif meta.get("model") == model:
            entry["local"] += 1
            if row["edited"] or row["rating"] == -1 or row["id"] in retried:
                entry["negative"] += 1
            elif row["rating"] == 1:
                entry["positive"] += 1
    for item in items:
        entry = skill(item["task"])
        if item["decision"] == "review":
            entry["queue"] += 1
        if item["state"] != "done" or item["local_model"] != model:
            continue
        if item["vote"] == "cloud" or (not item["vote"] and item["comparison"] == "gap"):
            entry["gaps"] += 1
        elif item["vote"] in ("local", "tie") or (
            not item["vote"] and item["comparison"] in ("verified", "match")
        ):
            entry["comparable"] += 1
        else:
            entry["unjudged"] += 1
    return sorted(
        result.values(),
        key=lambda s: (
            -s["gaps"] - s["negative"] - s["fallback"] - int(s["checks"] == "Failed"),
            -s["queue"],
            -s["cloud"],
            s["name"],
        ),
    )


@router.get("")
def dashboard(project_id: int | None = None):
    active = training.active_model(project_id)
    model = active["tag"] if active else settings.ollama_model
    with storage.database() as db:
        db.execute("BEGIN")
        workspace.project(db, project_id)
        items = list(reviews(db, project_id))
        approved = {item["memory"]: item for item in items if item["decision"] == "approved"}
        if approved:
            for sample in training.source_rows(db, project_id):
                if sample["id"] in approved and not sample["reason"]:
                    approved[sample["id"]]["revision"] = sample["revision"]
        return dict(
            model=model,
            activeRun=active and active["id"],
            enabled=memory.enabled(db),
            **options(db, project_id),
            items=items,
            skills=skills(db, project_id, items, model),
        )
