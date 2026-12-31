"""Project boundaries, reusable prompts and local full-history search."""
import sqlite3

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .storage import database

router = APIRouter(prefix="/api")
BUILTINS = {
    "fix": ("Fix code", "Find and fix the bug in this code:\n\n{{input}}"),
    "explain": ("Explain", "Explain the following in simple terms:\n\n{{input}}"),
    "summarize": ("Summarize", "Summarize the main points of this text:\n\n{{input}}"),
    "email": ("Write email", "Draft an email about {{input}}"),
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE,
        instructions TEXT NOT NULL, share INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        command TEXT UNIQUE COLLATE NOCASE, body TEXT NOT NULL)""")
    # Existing rows belong to Personal (NULL). A conversation has one owner.
    for table in ("turns", "memories"):
        if not any(row["name"] == "project_id" for row in db.execute(f"PRAGMA table_info({table})")):
            db.execute(f"ALTER TABLE {table} ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE")
        db.execute(f"CREATE INDEX IF NOT EXISTS {table}_project ON {table}(project_id,id)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS one_project_per_chat BEFORE INSERT ON turns
        WHEN EXISTS (SELECT 1 FROM turns WHERE chat=NEW.chat AND project_id IS NOT NEW.project_id)
        BEGIN SELECT RAISE(ABORT, 'Conversation belongs to another project'); END""")


class Project(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    instructions: str = Field(default="", max_length=4000)
    share: bool = False


class Template(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    command: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    body: str = Field(min_length=1, max_length=8000)


def project(db, project_id):
    if project_id is None:
        return None
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Project unavailable. Refresh the page.")
    return dict(row, share=bool(row["share"]))


def instructions(messages, scope, cloud=False):
    if not scope or not scope["instructions"] or (cloud and not scope["share"]):
        return messages
    note = "Project instructions:\n" + scope["instructions"]
    if messages[0]["role"] == "system":
        return [dict(role="system", content=messages[0]["content"] + "\n\n" + note), *messages[1:]]
    return [dict(role="system", content=note), *messages]


@router.get("/projects")
def projects():
    with database() as db:
        return [dict(row, share=bool(row["share"])) for row in db.execute(
            "SELECT * FROM projects ORDER BY name COLLATE NOCASE")]


@router.post("/projects")
@router.put("/projects/{item}")
def save_project(body: Project, item: int | None = None):
    if body.name.casefold() == "personal":
        raise HTTPException(409, "Personal is reserved for your default workspace.")
    values = (body.name, body.instructions, body.share)
    with database() as db:
        try:
            if item is None:
                item = db.execute("INSERT INTO projects(name,instructions,share) VALUES (?,?,?)", values).lastrowid
            else:
                db.execute("UPDATE projects SET name=?,instructions=?,share=? WHERE id=?", (*values, item))
            return project(db, item)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Choose a different project name.")


@router.delete("/projects/{item}")
def delete_project(item: int):
    with database() as db:
        db.execute("DELETE FROM projects WHERE id=?", (item,))


@router.get("/templates")
def templates():
    defaults = [dict(command=k, name=v[0], body=v[1]) for k, v in BUILTINS.items()]
    with database() as db:
        return defaults + [dict(row) for row in db.execute("SELECT * FROM templates ORDER BY name COLLATE NOCASE")]


@router.post("/templates")
@router.put("/templates/{item}")
def save_template(body: Template, item: int | None = None):
    if body.command in BUILTINS:
        raise HTTPException(409, "That command is built in. Choose another.")
    values = (body.name, body.command, body.body)
    with database() as db:
        try:
            if item is None:
                item = db.execute("INSERT INTO templates(name,command,body) VALUES (?,?,?)", values).lastrowid
            elif not db.execute("UPDATE templates SET name=?,command=?,body=? WHERE id=?",
                                (*values, item)).rowcount:
                raise HTTPException(404, "Template no longer available.")
        except sqlite3.IntegrityError:
            raise HTTPException(409, "A template already uses this command.")
    return dict(id=item, **body.model_dump())


@router.delete("/templates/{item}")
def delete_template(item: int):
    with database() as db:
        db.execute("DELETE FROM templates WHERE id=?", (item,))


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=200)):
    """One most recent match per chat, across all projects. Treat wildcards literally."""
    term = q.strip().casefold()
    if not term:
        return []
    with database() as db:
        db.create_function("fold", 1, str.casefold, deterministic=True)
        rows = db.execute("""SELECT t.chat AS id,t.project_id,t.id AS turn,t.prompt,t.answer,
            (SELECT substr(prompt,1,80) FROM turns WHERE chat=t.chat ORDER BY id LIMIT 1) AS title
            FROM turns t JOIN (SELECT max(id) AS hit FROM turns
            WHERE instr(fold(prompt),?) OR instr(fold(answer),?) GROUP BY chat) ON t.id=hit
            ORDER BY t.id DESC LIMIT 50""", (term, term))
        results = []
        for row in rows:
            text = row["prompt"] if term in row["prompt"].casefold() else row["answer"]
            start = max(0, text.casefold().find(term)-35)
            results.append(dict(id=row["id"], project_id=row["project_id"], turn=row["turn"],
                                title=row["title"], snippet=("…" if start else "") + text[start:start+140]))
        return results

