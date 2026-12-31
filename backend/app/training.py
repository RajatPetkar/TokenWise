"""Project-owned training runs and explicit Local-only deployment."""

import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import learning, storage, workspace
from .config import ROOT, settings

router = APIRouter(prefix="/api/training")
BASE = "gemma3:1b"
BUSY = ("training", "deploying")
_jobs = {}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS training_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        created TEXT DEFAULT CURRENT_TIMESTAMP, finished TEXT,
        base TEXT NOT NULL, digest TEXT NOT NULL, epochs INTEGER NOT NULL,
        status TEXT NOT NULL, stage TEXT NOT NULL, percent INTEGER DEFAULT 0,
        best INTEGER DEFAULT 0, metrics TEXT DEFAULT '[]', counts TEXT DEFAULT '[]',
        checkpoint BLOB, tag TEXT UNIQUE, active INTEGER DEFAULT 0, error TEXT)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS training_active
                  ON training_runs(coalesce(project_id,0)) WHERE active=1""")
    db.execute("""CREATE TABLE IF NOT EXISTS training_sources (
        run INTEGER REFERENCES training_runs(id) ON DELETE CASCADE,
        memory INTEGER REFERENCES memories(id) ON DELETE CASCADE,
        split TEXT NOT NULL, origin TEXT NOT NULL, PRIMARY KEY(run,memory))""")
    db.execute("CREATE INDEX IF NOT EXISTS training_memory ON training_sources(memory)")
    db.execute("CREATE TABLE IF NOT EXISTS training_cleanup(tag TEXT PRIMARY KEY)")
    # Forget derived weights along with their sources, including cascading chat deletes.
    for name, event, condition in (
        ("remove", "DELETE", ""),
        (
            "change",
            "UPDATE OF prompt,content",
            "WHEN NEW.prompt!=OLD.prompt OR NEW.content!=OLD.content",
        ),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS training_{name} BEFORE {event} ON memories
            {condition} BEGIN
            DELETE FROM training_runs WHERE id IN
                (SELECT run FROM training_sources WHERE memory=OLD.id);
            END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS training_purge BEFORE DELETE ON training_runs
        WHEN OLD.tag IS NOT NULL BEGIN
        INSERT OR IGNORE INTO training_cleanup VALUES(OLD.tag);
        END""")
    db.execute("""UPDATE training_runs SET status=CASE WHEN checkpoint IS NULL THEN 'failed'
               ELSE 'completed' END, stage='Interrupted', error='Server restarted. Retry the operation.',
               finished=coalesce(finished,CURRENT_TIMESTAMP) WHERE status IN ('training','deploying')""")


def address():
    url = settings.ollama_base_url.rstrip("/")
    if not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?", url):
        raise ValueError("Training requires a loopback Ollama connection.")
    return url + "/api/"


def base_file():
    address()
    root = settings.ollama_models.expanduser()
    try:
        manifest = root / "manifests/registry.ollama.ai/library/gemma3/1b"
        layers = json.loads(manifest.read_text())["layers"]
        digest = next(
            layer["digest"]
            for layer in layers
            if layer["mediaType"] == "application/vnd.ollama.image.model"
        )
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError()
        path = root / "blobs" / digest.replace(":", "-")
        if path.is_file():
            return str(path.resolve()), digest[7:]
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        pass
    raise ValueError("Download gemma3:1b in Connections or set OLLAMA_MODELS to its local model store.")


def source_rows(db, project_id):
    rows = db.execute(
        """SELECT m.id,m.prompt,m.content,m.source,m.turn,m.updated,
            t.chat,t.meta,t.edited,t.rating FROM memories m LEFT JOIN turns t ON m.turn=t.id
            WHERE m.project_id IS ? AND m.kind='example' ORDER BY m.updated DESC,m.id DESC""",
        (project_id,),
    )
    for row in rows:
        item = dict(row)
        meta = json.loads(item.pop("meta") or "{}")
        text = item["prompt"] + "\n" + item["content"]
        reason = None
        if learning.SECRET.search(text) or re.search(r"(?m)^\S+\.\w+:\n", text):
            reason = "Possible credential or pasted file"
        elif not item["prompt"].strip() or not item["content"].strip():
            reason = "Empty example"
        elif item["source"] == "Automatic":
            reason = "Pending approval in Memory"
        elif item["rating"] == -1 or (meta.get("task") == "memory" and item["source"] != "Chat"):
            reason = "Rejected or memory-only turn"
        explicit = item["source"] == "Chat"
        item.update(
            provider=None if explicit else meta.get("provider"),
            model=None if explicit else meta.get("model"),
            task=meta.get("task"),
            reason=reason,
            revision=hashlib.sha256(json.dumps(item).encode()).hexdigest(),
        )
        if reason and reason.startswith("Possible"):
            item.update(prompt="Hidden for privacy", content="")
        yield item


def runs(db, project_id):
    result = []
    for row in db.execute(
        """SELECT id,created,finished,base,digest,epochs,status,stage,
            percent,best,metrics,counts,length(checkpoint) AS bytes,tag,active,error
            FROM training_runs WHERE project_id IS ? ORDER BY id DESC""",
        (project_id,),
    ):
        run = dict(row)
        for key in ("metrics", "counts"):
            run[key] = json.loads(run[key])
        run["sources"] = [
            dict(id=r["memory"], split=r["split"], **json.loads(r["origin"]))
            for r in db.execute("SELECT * FROM training_sources WHERE run=?", (run["id"],))
        ]
        result.append(run)
    return result


def active_model(project_id):
    with storage.database() as db:
        row = db.execute(
            "SELECT id,tag FROM training_runs WHERE active=1 AND project_id IS ?", (project_id,)
        ).fetchone()
    if row:
        try:
            address()
        except ValueError:
            return None
        return dict(row)


@router.get("/active")
def active(project_id: int | None = None):
    return active_model(project_id)


@router.get("")
def dashboard(project_id: int | None = None):
    try:
        _, digest = base_file()
        problem = None
    except ValueError as exc:
        digest, problem = None, str(exc)
    with storage.database() as db:
        workspace.project(db, project_id)
        return dict(
            base=BASE,
            digest=digest,
            problem=problem,
            busy=bool(_jobs),
            examples=list(source_rows(db, project_id)),
            runs=runs(db, project_id),
            cleanup=db.execute("SELECT count(*) FROM training_cleanup").fetchone()[0],
        )


class Selection(BaseModel):
    id: int
    revision: str


class Start(BaseModel):
    examples: list[Selection] = Field(min_length=1, max_length=16)
    epochs: int = Field(6, ge=1, le=20)


def require_idle():
    if _jobs:
        raise HTTPException(409, "A training or deployment job is already running.")


def get_run(db, run, project_id):
    row = db.execute(
        "SELECT * FROM training_runs WHERE id=? AND project_id IS ?", (run, project_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Training run unavailable. Refresh the dashboard.")
    return row


def selected(db, project_id, body):
    examples = {row["id"]: row for row in source_rows(db, project_id)}
    chosen, prompts = [], set()
    for selection in body.examples:
        item = examples.get(selection.id)
        if not item or item["revision"] != selection.revision or item["reason"]:
            raise HTTPException(
                409, "An example changed or is ineligible. Review your selection again."
            )
        normalized = " ".join(item["prompt"].casefold().split())
        if normalized in prompts:
            raise HTTPException(400, "Choose only one answer for each distinct prompt.")
        prompts.add(normalized)
        chosen.append(item)
    # Stable split independent of selection order. A repeated prompt never spans both sets.
    chosen.sort(key=lambda x: hashlib.sha256(x["prompt"].encode()).digest())
    for i, item in enumerate(chosen):
        item["split"] = "validation" if i < len(chosen) // 5 else "train"
    return chosen


@router.post("/runs", status_code=202)
async def start(body: Start, project_id: int | None = None):
    require_idle()
    try:
        path, digest = base_file()
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    with storage.database() as db:
        db.execute("BEGIN IMMEDIATE")
        workspace.project(db, project_id)
        chosen = selected(db, project_id, body)
        run = db.execute(
            """INSERT INTO training_runs(project_id,base,digest,epochs,status,stage)
                     VALUES (?,?,?,?,'training','Starting worker')""",
            (project_id, BASE, digest, body.epochs),
        ).lastrowid
        for item in chosen:
            origin = {
                key: item[key]
                for key in (
                    "source",
                    "turn",
                    "chat",
                    "updated",
                    "model",
                    "provider",
                    "task",
                    "edited",
                    "rating",
                )
            }
            db.execute(
                "INSERT INTO training_sources VALUES(?,?,?,?)",
                (run, item["id"], item["split"], json.dumps(origin)),
            )
    launch(run, dict(mode="train", path=path, digest=digest, epochs=body.epochs, examples=chosen))
    return {"id": run}


@router.post("/runs/{run}/activate", status_code=202)
async def activate(run: int, project_id: int | None = None):
    require_idle()
    with storage.database() as db:
        row = get_run(db, run, project_id)
        if not row["checkpoint"]:
            raise HTTPException(409, "No improved checkpoint is available.")
        try:
            path, digest = base_file()
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        if digest != row["digest"]:
            raise HTTPException(409, "The installed base changed. Retrain before deployment.")
        tag = row["tag"] or f"tokenwise-ft-{uuid4().hex}:latest"
        db.execute(
            """UPDATE training_runs SET status='deploying',stage='Preparing local model',
                      tag=?,percent=0,error=NULL WHERE id=?""",
            (tag, run),
        )
    launch(run, dict(mode="merge", path=path, digest=digest), row["checkpoint"], tag)
    return {"id": run}


@router.post("/deactivate")
async def deactivate(project_id: int | None = None):
    require_idle()
    with storage.database() as db:
        db.execute("UPDATE training_runs SET active=0 WHERE project_id IS ?", (project_id,))


class Comparison(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)


@router.post("/runs/{run}/compare")
async def compare(run: int, body: Comparison, project_id: int | None = None):
    """Use exactly the test prompt for each model, with no retrieved examples."""
    require_idle()
    with storage.database() as db:
        row = get_run(db, run, project_id)
    if not row["tag"] or row["stage"] != "Installed":
        raise HTTPException(409, "Install the checkpoint before comparing models.")
    if not body.prompt.strip():
        raise HTTPException(400, "Enter a test prompt.")
    try:
        if base_file()[1] != row["digest"]:
            raise HTTPException(409, "The original Gemma weights have changed.")
        answers = []
        async with httpx.AsyncClient(base_url=address(), timeout=150, trust_env=False) as client:
            for model in (row["base"], row["tag"]):
                result = await client.post(
                    "chat",
                    json={
                        "model": model,
                        "stream": False,
                        "keep_alive": 0,
                        "options": {"temperature": 0, "num_predict": 128},
                        "messages": [{"role": "user", "content": body.prompt}],
                    },
                )
                reply = result.raise_for_status().json()
                answers.append(
                    dict(
                        text=reply["message"]["content"], truncated=reply.get("done_reason") == "length"
                    )
                )
        return {"base": answers[0], "trained": answers[1]}
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(502, "Check that Ollama and both local models are available.")


@router.post("/runs/{run}/cancel")
async def cancel(run: int, project_id: int | None = None):
    with storage.database() as db:
        row = get_run(db, run, project_id)
        if row["status"] != "training" or run not in _jobs:
            raise HTTPException(409, "This run is no longer training.")
    _jobs[run].cancel()
    await asyncio.gather(_jobs[run], return_exceptions=True)
    finish_error(run, "train", "Cancelled by user", True)


@router.delete("/runs/{run}")
async def remove(run: int, project_id: int | None = None):
    with storage.database() as db:
        if get_run(db, run, project_id)["status"] in BUSY:
            raise HTTPException(409, "Stop the job first.")
        db.execute("DELETE FROM training_runs WHERE id=?", (run,))
    await cleanup()


def launch(run, data, checkpoint=None, tag=None):
    task = asyncio.create_task(execute(run, data, checkpoint, tag))
    _jobs[run] = task
    task.add_done_callback(lambda _: _jobs.pop(run, None))


def update(run, **fields):
    with storage.database() as db:
        assignments = ",".join(f"{key}=?" for key in fields)
        if not db.execute(
            f"UPDATE training_runs SET {assignments} WHERE id=?", (*fields.values(), run)
        ).rowcount:
            raise asyncio.CancelledError


def finish_error(run, mode, message, cancelled=False):
    status = "completed" if mode == "merge" else "cancelled" if cancelled else "failed"
    with storage.database() as db:
        db.execute(
            """UPDATE training_runs SET status=?,stage=?,error=?,
                   finished=coalesce(finished,CURRENT_TIMESTAMP)
                   WHERE id=? AND status IN ('training','deploying')""",
            (status, "Stopped" if cancelled else "Operation failed", message, run),
        )


async def worker(run, data, folder):
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "LANG", "SYSTEMROOT", "TMPDIR"}}
    env.update(OPENBLAS_NUM_THREADS="4", OMP_NUM_THREADS="4", MKL_NUM_THREADS="4")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.training_worker",
        str(folder),
        cwd=ROOT,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    metrics = []
    try:
        process.stdin.write(json.dumps(data).encode())
        await process.stdin.drain()
        process.stdin.close()
        async for line in process.stdout:
            event = json.loads(line)
            if "error" in event:
                raise ValueError(event["error"])
            if "counts" in event:
                event["counts"] = json.dumps(event["counts"])
            if "point" in event:
                metrics.append(event.pop("point"))
                event["metrics"] = json.dumps(metrics)
            update(
                run,
                **{
                    k: v
                    for k, v in event.items()
                    if k in {"stage", "percent", "best", "metrics", "counts"}
                },
            )
        if await process.wait():
            raise ValueError(
                "Training worker stopped. Check available RAM, disk space and backend logs."
            )
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def deploy(run, path, tag):
    def checksum():
        with path.open("rb") as stream:
            return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()

    async def chunks():
        with path.open("rb") as stream:
            while data := stream.read(1024 * 1024):
                yield data

    update(run, stage="Installing a separate Ollama model", percent=70)
    digest = await asyncio.to_thread(checksum)
    async with httpx.AsyncClient(base_url=address(), timeout=180, trust_env=False) as client:
        base = (await client.post("show", json={"model": BASE})).raise_for_status().json()
        upload = await client.post(
            "blobs/" + digest, content=chunks(), headers={"Content-Length": str(path.stat().st_size)}
        )
        upload.raise_for_status()
        result = await client.post(
            "create",
            json=dict(
                model=tag,
                files={"model.gguf": digest},
                stream=False,
                template=base["template"],
                parameters={"stop": ["<end_of_turn>"]},
            ),
        )
        if result.raise_for_status().json().get("status") != "success":
            raise ValueError("Ollama could not import the model.")
        update(run, stage="Checking model startup", percent=95)
        check = await client.post(
            "generate",
            json={
                "model": tag,
                "prompt": "Hello",
                "stream": False,
                "options": {"num_predict": 1},
                "keep_alive": 0,
            },
        )
        if not check.raise_for_status().json().get("done"):
            raise ValueError("Ollama model startup check failed.")


async def execute(run, data, checkpoint, tag):
    mode = data["mode"]
    try:
        with tempfile.TemporaryDirectory(prefix=".training-", dir=Path(settings.database).resolve().parent) as temp:
            folder = Path(temp)
            weights = folder / "weights.npz"
            if checkpoint:
                weights.write_bytes(checkpoint)
            await worker(run, data, folder)
            if mode == "merge":
                await deploy(run, folder / "model.gguf", tag)
                with storage.database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute(
                        "SELECT project_id FROM training_runs WHERE id=?", (run,)
                    ).fetchone()
                    if row:
                        db.execute("UPDATE training_runs SET active=0 WHERE project_id IS ?", (row[0],))
                        db.execute(
                            """UPDATE training_runs SET status='completed',stage='Installed',
                                   active=1,percent=100 WHERE id=?""",
                            (run,),
                        )
            else:
                blob = weights.read_bytes() if weights.exists() else None
                with storage.database() as db:
                    db.execute(
                        """UPDATE training_runs SET status='completed',stage=?,percent=100,
                               finished=CURRENT_TIMESTAMP,checkpoint=? WHERE id=?""",
                        ("Checkpoint ready" if blob else "Base performed best", blob, run),
                    )
    except asyncio.CancelledError:
        finish_error(run, mode, "Interrupted", True)
        raise
    except httpx.HTTPError:
        finish_error(
            run, mode, "Ollama import failed. Check that the server is online and has free space."
        )
    except (ValueError, OSError) as exc:
        finish_error(run, mode, str(exc)[:220])
    except Exception:
        finish_error(run, mode, "Worker failed. Check the model format and backend logs.")


async def cleanup():
    """Remove only our own generated tags, retrying while Ollama is offline."""
    if _jobs:
        return
    with storage.database() as db:
        tags = [r[0] for r in db.execute("SELECT tag FROM training_cleanup")]
    if not tags:
        return
    try:
        async with httpx.AsyncClient(base_url=address(), timeout=5, trust_env=False) as client:
            for tag in tags:
                if not re.fullmatch(r"tokenwise-ft-[0-9a-f]{32}:latest", tag):
                    continue
                result = await client.request("DELETE", "delete", json={"model": tag})
                if result.status_code in (200, 404):
                    with storage.database() as db:
                        db.execute("DELETE FROM training_cleanup WHERE tag=?", (tag,))
    except (ValueError, httpx.HTTPError):
        pass


async def maintenance():
    while True:
        await cleanup()
        await asyncio.sleep(15)


async def shutdown():
    tasks = list(_jobs.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await cleanup()
