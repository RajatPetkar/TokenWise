"""Separate request, payload, conversation references and required capabilities."""
import re
from dataclasses import dataclass

from . import arithmetic
from .calculations import calculation, normalize
from .learning import ACCEPT


@dataclass(frozen=True)
class Intent:
    task: str
    reason: str = ""
    calculation: tuple | None = None
    context: str = "independent"


def pattern(expression):
    return re.compile(r"\b(?:" + expression + r")\b")


# Match the requested operation, independently of the subject matter.
OPERATIONS = {
    "summary": pattern(r"summari[sz]e|summary|tldr|tl;dr|summari[sz]ation|sum up|condense|"
                       r"shorten|key (?:points|takeaways)|(?:make|keep) .{0,32}(?:shorter|concise)"),
    "rewrite": pattern(r"rewrite|rephrase|reword|paraphrase|proofread|polish|"
                       r"(?:fix|check|correct|improve|edit) .{0,20}(?:grammar|spelling|typos?|wording|sentence|english)|"
                       r"(?:make|sound) .{0,35}(?:professional|formal|polite|friendlier|friendly|clearer|natural)"),
    "email": pattern(r"e-?mail|mail"),
    "python": pattern(r"python(?:3)?|def \w+\("),
    "json": pattern("json"),
}
REQUEST = pattern(r"draft|compose|write|send|create|make|generate|give|reply|need|help (?:me )?with|prepare")
CODE = pattern("code|function|program|script|implement|snippet|method|algorithm")
FORMAT = pattern("return|format|into|as|generate|output|give|only|convert|respond|extract|create|produce")
EXPLANATION = re.compile(
    r"^(?:explain|describe|define|eli5|teach me|tell me (?:about|why|how)|help me understand|"
    r"walk me through|break down|meaning of|what(?: is|'s| are| does| do| makes)|"
    r"how (?:does|do|is|are|can i|to)|why (?:is|are|does|do|can)|"
    r"give me (?:a |an )?(?:short |simple |brief )?explanation)\b")
SHORT = re.compile(
    r"^(?:what(?: is|'s) (?:the )?(?:capital|meaning|opposite|synonym|full form|plural) of|"
    r"who (?:is|was|invented|wrote|created|discovered)|where (?:is|was|are)|when (?:is|was|did)|"
    r"which (?:is|are)|name (?:a|one|two|three)|give me (?:a |an )?(?:synonym|antonym)|"
    r"tell me (?:a joke|a fun fact)|say (?:hi|hello)|(?:capital|synonym|opposite) of)\b")
SOCIAL = re.compile(r"(?:h(?:i+|ello+|ey+)|hiya|yo|greetings|namaste|good (?:morning|evening|night|afternoon)|"
                    r"how (?:are you|is it going)|what's up|who are you|what can you do|bye|ok(?:ay)?)"
                    r"(?: there| everyone| today| friend| buddy)?[!,.? ]*")
REFERENCE = pattern(r"it|its|that|this|those|these|above|previous|earlier|again|same|your answer|"
                    r"last (?:one|answer|message)|instead|more detail|you said|we discussed|my (?:name|preferences)")
CONTINUE = re.compile(r"(?:why|how so|tell me more|go on|continue|elaborate|simpler|"
                      r"(?:show|give)(?: me)? (?:an |another )?example|in (?:simpler words|simple terms)|"
                      r"explain (?:that|it|this)(?: .*)?)[.?! ]*")
MULTIPLE = re.compile(r"(?:\b(?:and(?: then)?|then|also|after that|plus)\s+|[.?!;]\s+)(?:please )?"
                      r"(?:explain|implement|debug|write|draft|convert|create|generate|return|design|"
                      r"translate|summari[sz]e|solve|compare|test|analy[sz]e|fix|deploy|build|research)\b")
GUARDS = (
    ("Time-sensitive request", pattern(r"latest|right now|yesterday|today|real[- ]time|weather|news|"
        r"what time is it|current(?:ly)?(?! (?:flow|electricity|in a circuit))|live (?:score|price)|as of|this (?:week|year|month)")),
    ("Specialized or high-risk request", pattern(r"production|multi[- ]step|prove|research|diagnos\w*|"
        r"security|medical|legal|investment|medication|dosage|stock|financial advice|lawsuit|"
        r"prescription|treatment|symptoms|architecture|distributed systems?|complex(?! numbers?\b)|differential equation")),
    ("Multiple tasks", MULTIPLE),
    ("Implementation beyond local checks", pattern(r"(?:design|build|write|create|implement|generate) .{0,85}"
        r"(?:full[- ]stack|app|application|website|dashboard|database|server|backend|framework|compiler|system|game)")),
    ("No local check for this task", pattern(r"jsonl|json schema|yaml|xml|csv|translate|translation|debug|"
        r"optimi[sz]e|refactor|traceback|stack trace|classify|categorize|predict|forecast|rank|evaluate|audit|analy[sz]e")),
)


def operation(q):
    """Score specific output requirements ahead of conversational lead-ins."""
    candidates = {}
    for task, matcher in OPERATIONS.items():
        match = matcher.search(q)
        if not match:
            continue
        if task in ("summary", "rewrite"):
            if match.start() == 0 or REQUEST.search(q[:match.start()]) or q.startswith(("get ", "provide ")):
                candidates[task] = 5 if match.start() == 0 else 4
        elif task == "json" and FORMAT.search(q):
            candidates[task] = 6
        elif task == "email" and (REQUEST.search(q) or q.startswith(("email ", "mail "))):
            candidates[task] = 4
        elif task == "python" and (REQUEST.search(q) or CODE.search(q)) and not EXPLANATION.match(q):
            candidates[task] = 4
    if len(candidates) > 1 and ("json" in candidates or "python" in candidates):
        return "mixed"
    return max(candidates, key=candidates.get, default=None)


def recognize(text, history=(), json_object=False):
    if len(text) > 6500:
        return Intent("complex", "Prompt exceeds local context limit")
    q = normalize(text)
    pair = calculation(q, history[-12:])
    if pair:
        if json_object or arithmetic.result(pair) is None:
            return Intent("complex", "Calculation outside local checks")
        return Intent("math", calculation=pair)
    header, *source = re.split(r":\s+|\n", text.strip(), maxsplit=1)
    header = normalize(header)
    transform = operation(header)
    if source and transform in ("summary", "rewrite", "json"):
        q = header
    else:
        source = []
        transform = operation(q)
    for reason, check in GUARDS:
        if check.search(q):
            return Intent("unknown" if reason.startswith("No local") else "complex", reason)
    if transform == "mixed" or (json_object and transform not in (None, "json")):
        return Intent("complex", "Multiple output requirements")
    if json_object or transform == "json":
        if CODE.search(q) and pattern("python|javascript|typescript|sql").search(q):
            return Intent("complex", "Code with structured output")
        transform = "json"
    context = "history" if history and not source and REFERENCE.search(q) else "independent"
    if transform:
        if not source and history and (len(q.split()) <= 3 or context == "history"):
            context = "recent"
        return Intent(transform, context=context)
    if SOCIAL.fullmatch(q) or ACCEPT.fullmatch(q):
        return Intent("chat")
    if CONTINUE.fullmatch(q):
        prev = next((m["content"] for m in reversed(history) if m["role"] == "user"), None)
        if prev and recognize(prev).task in ("chat", "explain", "summary", "rewrite"):
            return Intent("explain", context="recent")
        if prev:
            return Intent("complex", "Follow-up needs the earlier task")
        return Intent("unknown", "Missing context for follow-up")
    if CODE.search(q) or pattern("javascript|typescript|sql").search(q) or "\x60\x60\x60" in q:
        return Intent("complex", "Code outside local checks")
    if re.search(r"\d\s*[-+*/×÷%^]|\b(plus|minus|times|divided|multiplied|percent|equation)\b", q):
        return Intent("complex", "Calculation outside local checks")
    if len(q) <= 180 and SHORT.match(q):
        return Intent("chat", context=context)
    if EXPLANATION.match(q) or re.fullmatch(r".{1,75} (?:meaning|explained|in simple terms)\??", q):
        return Intent("explain", context=context)
    return Intent("unknown", "Unrecognized task type")

