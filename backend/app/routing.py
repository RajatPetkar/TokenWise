"""Explainable local eligibility, model checks and guarded generation."""
import ast
import asyncio
import json
import re
import time
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import arithmetic, memory, providers, storage
from .intent import recognize, normalize
from . import outcomes
from .config import settings

router = APIRouter(prefix="/api/routing")
POLICIES = {"strict": (650, .90), "balanced": (1500, .75), "relaxed": (2600, .60)}
LIFETIME = 30 * 86400
LABELS = {"chat":"Short answers", "math":"Arithmetic", "explain":"Explanations",
          "summary":"Summaries", "rewrite":"Rewriting", "email":"Emails", "json":"JSON", "python":"Python",
          "code_explain":"Code explanations", "python_fix":"Python fixes"}
# Fixed, synthetic checks only. No user prompts are submitted to an evaluator.
PROBES = {
    "code_explain": [
        ("Explain in one sentence what this Python expression does: len(items)", r"length|number of|count"),
        ("Explain in one sentence what this code does: def double(x): return x * 2", r"twice|doubl|multipl")],
    "python_fix": [
        ("Fix the syntax. Return only replacement Python code:\ndef double(x)\n    return x * 2",
         "def double(x): return x * 2"),
        ("Fix the syntax. Return only replacement Python code:\ndef add(a, b):\nreturn a + b",
         "def add(a, b): return a + b")],
    "chat": [
        ("What is the capital of France? Reply with one word.", r"^Paris[.!]?$"),
        ("Choose the fruit from this list: apple, chair. Answer only with its name.", r"^apple[.!]?$")],
    "math": [
        ("19 + 24", r"^43[.]?$"),
        ("13 * 7", r"^91[.]?$")],
    "explain": [
        ("Explain in one sentence what a web browser does.", r"web|internet|site"),
        ("Explain in one sentence what a thermometer measures.", r"temperature")],
    "summary": [
        ("Summarize in under 15 words: The team met last Monday. They decided the launch will be Friday.", r"(?=.*friday)(?=.*launch)"),
        ("Summarize in under 15 words: After a long search for venues, we chose Lisbon for the conference.", r"(?=.*lisbon)(?=.*conference)")],
    "rewrite": [
        ("Correct the grammar: He go to school every day.", r"^he goes to school every day[.]?$"),
        ("Fix the grammar: They is ready.", r"^they are ready[.]?$")],
    "email": [
        ("Write a brief thank-you email to Maya for the report.", r"(?=.*maya)(?=.*report)(?=.*thank)"),
        ("Draft a brief email asking Alex to meet on Tuesday.", r"(?=.*alex)(?=.*tuesday)(?=.*meet)")],
    "json": [
        ('Output only a JSON object with key count and numeric value 3. No markdown.', {"count":3}),
        ('Output only a JSON array of the numbers 1 and 2 in order. No markdown.', [1,2])],
    "python": [
        ("Write only Python code defining double(x) that returns x * 2.", "def double(x): return x * 2"),
        ("Write only Python code defining add(a, b) that returns a + b.", "def add(a, b): return a + b")],
}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS routing_settings (
        id INTEGER PRIMARY KEY CHECK(id=1), strictness TEXT NOT NULL, timeout INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO routing_settings VALUES (1,'balanced',8)")
    db.execute("""CREATE TABLE IF NOT EXISTS local_checks (
        model TEXT, task TEXT, passed INTEGER, checked INTEGER, detail TEXT,
        PRIMARY KEY(model,task))""")


class Options(BaseModel):
    strictness: Literal["strict","balanced","relaxed"]
    timeout: int = Field(ge=2, le=60)


def classify(text):
    return recognize(text).task


def local_request(task, messages, calculation=None):
    """Use the same generation hints for local checks and real requests."""
    hints = {
        "explain": "Answer directly in under 80 words unless the user asks for detail. Avoid preambles.",
        "summary": "Give just a short summary. Respect the requested length. Do not add new facts.",
        "python": "Give just the requested Python code unless the user requests an explanation.",
        "math": "Return only the numeric result, without words or formatting.",
        "email": "Write one concise email. No alternatives, commentary or drafting tips.",
        "rewrite": "Return only the revised text. Preserve the original meaning.",
        "json": "Return valid JSON only. Preserve requested keys, types and values. No Markdown.",
    }
    hints["code_explain"] = hints["explain"]
    hints["python_fix"] = hints["python"]
    hint = hints.get(task)
    if calculation:
        # Never supply answers to qualification probes. For real arithmetic,
        # ground the model in an exact local tool result and still check output.
        result = arithmetic.display(arithmetic.result(calculation))
        hint = (f"Calculator tool result: {messages[-1]['content']} = {result}\n"
                "Report the calculator result exactly, as digits only. Do not recalculate.")
    if hint:
        if messages[0]["role"] == "system":
            messages = [dict(role="system", content=hint+"\n"+messages[0]["content"]), *messages[1:]]
        else:
            messages = [dict(role="system", content=hint), *messages]
    return messages


def local_options(task, options):
    if task in ("math", "json", "rewrite", "python", "python_fix"):
        return {"temperature": 0, **options}
    return options


def clean(task, parts):
    if task == "json":
        fenced = re.fullmatch(r"\s*[\x60]{3}(?:json)?\s*\n(.*?)\n[\x60]{3}\s*", "".join(parts), re.I | re.S)
        if fenced:
            return [fenced[1].strip()]
    return parts


def python_tree(text):
    blocks = re.findall(r"[\x60]{3}(?:python|py)?[ \t]*\n(.*?)[\x60]{3}", text, re.S | re.I)
    if text.count("```") != 2 * len(blocks):
        raise SyntaxError()
    tree = ast.Module(body=[], type_ignores=[])
    for code in blocks or [text]:
        block = ast.parse(code.strip("\n"))
        if not block.body or all(isinstance(n, ast.Expr) and isinstance(n.value, (ast.Constant,ast.Name))
                                 for n in block.body):
            raise SyntaxError()
        tree.body.extend(block.body)
    return tree


def reject_constant(value):
    raise ValueError("Non-finite JSON value")


def invalid(task, text, finish, prompt="", calculation=None):
    if finish != "stop" or not text.strip():
        return "Incomplete local reply"
    if task == "math":
        pair = calculation or arithmetic.parse(normalize(prompt))
        if not pair or not arithmetic.correct(pair, text):
            return "Arithmetic check failed"
    if text.count("```") % 2:
        return "Unclosed code block"
    try:
        if task == "json":
            value = json.loads(text, parse_constant=reject_constant)
            if not isinstance(value, (dict,list)):
                return "Expected structured JSON"
            if re.search(r"json array",prompt,re.I) and not isinstance(value,list):
                return "Expected JSON array"
            if re.search(r"json object",prompt,re.I) and not isinstance(value,dict):
                return "Expected JSON object"
        if task in ("python", "python_fix"):
            python_tree(text)
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return "Invalid JSON" if task=="json" else "Invalid Python syntax"
    return None


def matches(task, text, expected):
    if task == "json":
        # Prevent Python boolean/integer equality from masking a wrong type.
        return json.dumps(json.loads(text), sort_keys=True) == json.dumps(expected, sort_keys=True)
    if task in ("python", "python_fix"):
        tree = python_tree(text)
        for node in tree.body:
            if isinstance(node,ast.FunctionDef) and ast.get_docstring(node) is not None:
                node.body.pop(0)
        return ast.dump(tree) == ast.dump(ast.parse(expected))
    if task == "summary" and len(text.split()) >= 15:
        return False
    return bool(re.search(expected, text.strip(), re.I|re.S))


async def collect(messages, options, cfg, timeout):
    # Nothing from a rejected local draft reaches the client or cloud history.
    chunks = providers.generate("local", messages, options, cfg)
    parts = []
    try:
        async with asyncio.timeout(timeout):
            async for item in chunks:
                if isinstance(item, str):
                    parts.append(item)
                else:
                    return parts, item[0], item[1]
        raise providers.ProviderError("Local stream ended early.")
    finally:
        await chunks.aclose()


_checking = set()


def needs_check(row):
    if row is None:
        return True
    # Temporary connection failures should not lock a model out for a month.
    ttl = LIFETIME if "checks passed" in row["detail"] else 300
    return time.time() - row["checked"] > ttl


async def qualify(task, cfg, *, automatic=False):
    key = (cfg.ollama_model, task)
    if key in _checking:
        return
    if automatic:
        with storage.database() as db:
            row = db.execute("SELECT * FROM local_checks WHERE model=? AND task=?", key).fetchone()
        if not needs_check(row):
            return
    _checking.add(key)
    try:
        await run_checks(task, cfg)
    finally:
        _checking.discard(key)


async def run_checks(task, cfg):
    passed = 0
    detail = ""
    try:
        for prompt, expected in PROBES[task]:
            messages = local_request(task, [dict(role="user", content=prompt)])
            options = {"temperature": 0, "max_tokens": 200}
            parts, finish, _ = await collect(messages, options, cfg, 45)
            text = "".join(clean(task, parts))
            if not invalid(task,text,finish,prompt) and matches(task,text,expected):
                passed += 1
        detail = f"{passed} of {len(PROBES[task])} checks passed"
    except (TimeoutError, providers.ProviderError) as exc:
        detail = str(exc) or "Local evaluation timed out"
    with storage.database() as db:
        db.execute("INSERT OR REPLACE INTO local_checks VALUES (?,?,?,?,?)",
                   (cfg.ollama_model,task,int(passed == len(PROBES[task])),int(time.time()),detail))


@router.post("/evaluate/{task}")
async def evaluate(task: str, project_id: int | None = None):
    if task not in PROBES:
        raise HTTPException(404, "Unknown task type.")
    await qualify(task, settings.model_copy())
    return report(project_id)


@router.get("")
def report(project_id: int | None = None):
    return policy(settings.ollama_model, project_id=project_id)


def policy(model, project_id=None):
    with storage.database() as db:
        options = dict(db.execute("SELECT strictness,timeout FROM routing_settings").fetchone())
        records = {r["task"]:r for r in db.execute("SELECT * FROM local_checks WHERE model=?",(model,))}
        samples = outcomes.signals(db, model, project_id)[0] if memory.enabled(db) else {}
    minimum = POLICIES[options["strictness"]][1]
    tasks = []
    for task,label in LABELS.items():
        row = records.get(task)
        expired = bool(row and needs_check(row))
        signals = samples.get(task, [])
        tasks.append(dict(id=task,label=label,passed=bool(row and row["passed"] and not expired),
                          detail="Checks expired" if expired else row["detail"] if row else "Not tested",
                          feedbackBlocked=outcomes.blocked(signals, minimum),
                          successes=sum(signals),samples=len(signals)))
    return dict(**options,model=model,tasks=tasks)


@router.put("")
def configure(body: Options, project_id: int | None = None):
    with storage.database() as db:
        db.execute("UPDATE routing_settings SET strictness=?, timeout=? WHERE id=1",
                   (body.strictness,body.timeout))
    return report(project_id)
