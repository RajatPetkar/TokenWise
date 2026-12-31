"""Model feedback shared by the router and settings panel."""
from .intent import normalize


def signals(db, model, project_id, task=None, prompt=None):
    """Count explicit outcomes once. Never pull the last 500 answers into Python."""
    outcomes = {}
    rejected_match = None
    target = normalize(prompt) if prompt else None
    rows = db.execute("""
        WITH recent AS (
            SELECT id,chat,meta,rating,edited FROM turns WHERE project_id IS ?
            ORDER BY id DESC LIMIT 500
        ), retries AS (
            SELECT chat, json_extract(meta,'$.retry_of') original FROM recent
            WHERE json_extract(meta,'$.retry_of') IS NOT NULL
        )
        SELECT r.id, json_extract(r.meta,'$.task') task,
               (r.edited OR r.rating=-1 OR x.original IS NOT NULL) rejected
        FROM recent r LEFT JOIN retries x ON x.chat=r.chat AND x.original=r.id
        WHERE json_extract(r.meta,'$.mode')='local' AND json_extract(r.meta,'$.model')=?
        AND (r.rating!=0 OR r.edited OR x.original IS NOT NULL)
        AND (? IS NULL OR json_extract(r.meta,'$.task')=?)
        GROUP BY r.id ORDER BY r.id DESC
    """, (project_id, model, task, task))
    for row in rows:
        bucket = outcomes.setdefault(row["task"], [])
        if len(bucket) >= 20:
            continue
        bucket.append(not row["rejected"])
        if target and rejected_match is None:
            prior = db.execute("SELECT prompt FROM turns WHERE id=?", (row["id"],)).fetchone()
            if prior and normalize(prior[0]) == target:
                rejected_match = bool(row["rejected"])
        if task and len(bucket) == 20:
            break
    return outcomes, rejected_match


def blocked(samples, threshold):
    # A single negative has prompt-level impact immediately. Require evidence
    # from several attempts before disabling an entire capability.
    return len(samples) >= 4 and sum(samples) / len(samples) < threshold
