import json
import sqlite3
from contextlib import contextmanager

from fastapi import HTTPException

from .config import settings


@contextmanager
def database():
    conn = sqlite3.connect(settings.database)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    from . import savings, memory, routing, workspace, editor, training, coach
    with database() as db:
        savings.init(db)
        db.execute("""CREATE TABLE IF NOT EXISTS turns (
            id INTEGER PRIMARY KEY, chat TEXT NOT NULL, prompt TEXT NOT NULL,
            answer TEXT NOT NULL, meta TEXT NOT NULL, rating INTEGER DEFAULT 0,
            edited INTEGER DEFAULT 0
        )""")
        memory.init(db)
        routing.init(db)
        workspace.init(db)
        editor.init(db)
        memory.upgrade_links(db)
        training.init(db)
        coach.init(db)
        db.execute("CREATE INDEX IF NOT EXISTS chat_order ON turns(chat, id)")


def chats(project_id=None):
    with database() as db:
        return [dict(row) for row in db.execute("""
            SELECT chat AS id, substr(prompt,1,80) AS title FROM turns
            WHERE id IN (SELECT min(id) FROM turns WHERE project_id IS ? GROUP BY chat)
            ORDER BY (SELECT max(id) FROM turns t WHERE t.chat = turns.chat) DESC
        """, (project_id,))]


def context_rows(chat, project_id):
    """Load only provider context, without the UI memory indicators or usage data."""
    with database() as db:
        rows = db.execute("""SELECT id,project_id,prompt,answer,json_extract(meta,'$.task') AS task
            FROM turns WHERE chat=? ORDER BY id""", (str(chat),)).fetchall()
    if rows and rows[0]["project_id"] != project_id:
        raise HTTPException(409, "This chat belongs to another project.")
    return rows


def history(chat, project_id=None):
    with database() as db:
        rows = db.execute("""SELECT t.*,
                EXISTS(SELECT 1 FROM memories WHERE turn=t.id AND kind='example') AS savedExample,
                (SELECT group_concat(kind, ' + ') FROM
                    (SELECT DISTINCT kind FROM memories WHERE turn=t.id AND kind!='example' ORDER BY kind)) AS learned
            FROM turns t WHERE chat=? ORDER BY t.id""", (str(chat),))
        result = []
        for row in rows:
            if row["project_id"] != project_id:
                raise HTTPException(409, "This chat belongs to another project.")
            entry = dict(row)
            entry["savedExample"] = bool(entry["savedExample"])
            entry["meta"] = json.loads(row["meta"])
            if learned := entry.pop("learned"):
                entry["meta"]["learned"] = learned
            result.append(entry)
        return result


def save(db, chat, prompt, answer, meta, project_id=None):
    return db.execute("INSERT INTO turns(chat,prompt,answer,meta,project_id) VALUES (?,?,?,?,?)",
                          (str(chat), prompt, answer, json.dumps(meta), project_id)).lastrowid


def revise(turn, answer, rating, project_id=None):
    from . import memory
    with database() as db:
        result = db.execute("""UPDATE turns SET answer=coalesce(?,answer),
            edited=CASE WHEN ? IS NULL THEN edited ELSE 1 END,
            rating=coalesce(?,rating) WHERE id=? AND project_id IS ?""", (answer, answer, rating, turn, project_id))
        if not result.rowcount:
            raise HTTPException(404, "Reply no longer exists.")
        return {"savedExample": memory.feedback(db, turn, answer, rating)}


def delete(chat, project_id=None):
    with database() as db:
        db.execute("DELETE FROM turns WHERE chat=? AND project_id IS ?", (str(chat), project_id))
