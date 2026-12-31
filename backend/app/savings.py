from datetime import datetime, timedelta, timezone

from .storage import database


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS usage_log (
        id INTEGER PRIMARY KEY, created TEXT NOT NULL, request_id TEXT UNIQUE,
        turn_id INTEGER, chat TEXT, root TEXT, mode TEXT NOT NULL, model TEXT NOT NULL,
        status TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
        input_rate REAL, output_rate REAL, cost REAL
    )""")
    if "auto_fallback" not in {r[1] for r in db.execute("PRAGMA table_info(usage_log)")}:
        db.execute("ALTER TABLE usage_log ADD COLUMN auto_fallback INTEGER DEFAULT 0")
    db.execute("CREATE INDEX IF NOT EXISTS usage_turn ON usage_log(chat,turn_id)")


def record(db, body, request_id, cfg, status, meta=None):
    profile = cfg.profile()
    meta = meta or {}
    chat = str(body.conversation_id) if body.conversation_id else None
    root = request_id
    if body.retry_of and chat:
        prior = db.execute("SELECT root FROM usage_log WHERE chat=? AND turn_id=?",
                           (chat, body.retry_of)).fetchone()
        if prior:
            root = prior["root"]
    usage = meta.get("usage") or {}
    db.execute("""INSERT INTO usage_log
        (created,request_id,turn_id,chat,root,mode,model,status,input_tokens,output_tokens,
         input_rate,output_rate,cost,auto_fallback) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (datetime.now(timezone.utc).isoformat(), request_id, meta.get("id"), chat, root,
         body.model, cfg.ollama_model if body.model == "local" else profile["model"], status,
         usage.get("prompt_tokens"), usage.get("completion_tokens"), profile["input_per_million"],
         profile["output_per_million"], meta.get("cost"), int(bool(meta.get("fallback")))))


def values(row):
    i, o = row["input_tokens"], row["output_tokens"]
    if i is None or o is None:
        return None, None
    a, b = row["input_rate"], row["output_rate"]
    return i + o, None if a is None or b is None else (i*a + o*b) / 1e6


def stats():
    today = datetime.now(timezone.utc).date()
    days = {(today - timedelta(days=i)).isoformat(): dict(requests=0, tokens=0, usd=0,
                                                          measured=0, priced=0)
            for i in reversed(range(7))}
    roots = {}
    local = failed = count = local_tasks = fallback = 0
    tokens = usd = missing = unpriced = 0
    with database() as db:
        for row in db.execute("SELECT * FROM usage_log ORDER BY id"):
            if row["status"] == "fallback":
                continue
            if row["status"] != "complete":
                failed += 1
                continue
            count += 1
            is_local = row["mode"] == "local"
            local += is_local
            day = days.get(row["created"][:10])
            if day:
                day["requests"] += 1
            # A task has one cloud-only baseline. Reverse its local credit once
            # when a cloud answer arrives, then debit extra cloud attempts.
            key = row["root"]
            amount, money = values(row)
            if key not in roots:
                local_tasks += is_local or bool(row["auto_fallback"])
                fallback += bool(row["auto_fallback"])
                roots[key] = (amount, money) if is_local else None
                if not is_local:
                    amount, money = 0, 0
            elif is_local:
                amount, money = 0, 0
            else:
                if roots[key] is not None:
                    fallback += 1
                    amount, money = roots[key]
                    roots[key] = None
                amount = -amount if amount is not None else None
                money = -money if money is not None else None
            if amount is None:
                missing += 1
            else:
                tokens += amount
                if day:
                    day["measured"] += 1
                    day["tokens"] += amount
            if money is None:
                unpriced += 1
            else:
                usd += money
                if day:
                    day["priced"] += 1
                    day["usd"] += money
    return dict(replies=count, local=local, failed=failed, localTasks=local_tasks,
                fallback=fallback, tokens=tokens if count > missing else None,
                usd=round(usd, 12) if count > unpriced else None,
                missing=missing, unpriced=unpriced,
                trend=[dict(day=d, replies=v["requests"],
                            tokens=v["tokens"] if v["measured"] == v["requests"] else None,
                            usd=v["usd"] if v["priced"] == v["requests"] else None)
                       for d, v in days.items()])
