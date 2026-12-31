"""One decision path shared by preview, streamed chat and stateless completions."""
import json
from dataclasses import dataclass, field

from . import arithmetic, memory, routing, storage
from .intent import Intent
from .outcomes import blocked, signals


@dataclass
class Plan:
    reason: str
    messages: list | None = None
    used: list[int] = field(default_factory=list)
    timeout: int = 0
    action: bool = False
    evaluate: bool = False

    @property
    def local(self):
        return self.action or self.messages is not None


def context_for(intent, messages, limit):
    """Keep required context intact. Independent questions get a bounded history."""
    instructions = [m for m in messages[:-1] if m["role"] in {"system", "developer"}]
    latest = messages[-1]
    if intent.calculation:
        a, op, b = intent.calculation
        expr = f"{arithmetic.display(a)} {op} {arithmetic.display(b)}"
        return [*instructions, dict(role="user", content=expr)]
    history = [m for m in messages[:-1] if m["role"] in {"user", "assistant"}]
    if intent.context == "history":
        return messages
    if intent.context == "recent":
        return [*instructions, *history[-2:], latest]
    # Include a recent complete exchange when it fits. Never spend the
    # extended example budget on optional history.
    required = sum(len(m["content"]) for m in instructions) + len(latest["content"])
    previous = history[-2:]
    if len(previous) == 2 and required + sum(len(m["content"]) for m in previous) <= limit:
        return [*instructions, *previous, latest]
    return [*instructions, latest]


async def plan(intent: Intent, messages, body, cfg, use_memory):
    if intent.task == "memory":
        return Plan("Local memory · No model needed", action=True)
    task = intent.task
    if task not in routing.LABELS:
        return Plan(intent.reason)
    label = routing.LABELS[task]
    project = body.project_id
    with storage.database() as db:
        check = db.execute("SELECT * FROM local_checks WHERE model=? AND task=?",
                           (cfg.ollama_model, task)).fetchone()
        expired = check and routing.needs_check(check)
        if not check or not check["passed"] or expired:
            detail = "Checks expired" if expired else check["detail"] if check else "Not tested"
            evaluate = bool(body.conversation_id and (not check or expired))
            return Plan(f"{label} · Local checks not passed ({detail})", evaluate=evaluate)
        options = db.execute("SELECT * FROM routing_settings WHERE id=1").fetchone()
        limit, threshold = routing.POLICIES[options["strictness"]]
        use_memory = use_memory and memory.enabled(db)
        if body.conversation_id and body.retry_of and use_memory:
            prior = db.execute("SELECT meta FROM turns WHERE id=? AND chat=? AND project_id IS ?",
                               (body.retry_of, str(body.conversation_id), project)).fetchone()
            if prior:
                meta = json.loads(prior["meta"])
                if meta["mode"] == "local" and meta["model"] == cfg.ollama_model:
                    return Plan(f"{label} · Retry after a local answer")
        samples, rejected = signals(db, cfg.ollama_model, project, task, messages[-1]["content"]) if use_memory else ({}, False)
    outcomes = samples.get(task, [])
    if rejected:
        return Plan(f"{label} · Local feedback rejected this prompt")
    if blocked(outcomes, threshold):
        return Plan(f"{label} · Local feedback {sum(outcomes)/len(outcomes):.0%} below {threshold:.0%}")

    local = context_for(intent, messages, limit)
    size = sum(len(m["content"]) for m in local)
    if size > limit * 1.5:
        return Plan(f"{label} · Required context too long ({size} characters)")
    ids = []
    similar = False
    if use_memory:
        local, ids = await memory.personalize(local, body.conversation_id, task, project)
        if ids:
            with storage.database() as db:
                similar = bool(db.execute("SELECT 1 FROM memories WHERE kind='example' AND id IN ("
                                          + ",".join("?" for _ in ids) + ")", ids).fetchone())
    if size > limit and not similar:
        return Plan(f"{label} · Above {limit} characters without a matching example")
    local = routing.local_request(task, local, intent.calculation)
    if sum(len(m["content"]) for m in local) > 6500:
        return Plan(f"{label} · Large context after adding memory")
    why = [label, "Local checks passed"]
    if intent.calculation:
        why.append("Local calculator")
    elif intent.context == "recent":
        why.append("Previous exchange")
    if similar:
        why.append("Similar accepted example")
    if outcomes:
        why.append(f"Local feedback {sum(outcomes)}/{len(outcomes)} positive")
    return Plan(" · ".join(why), local, ids, options["timeout"])

