"""Recognize a single bounded calculation without evaluating user code."""
import re
from decimal import Decimal, localcontext

_SMALL = {word: i for i, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {word: 10*i for i, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100_000,
           "million": 1_000_000, "crore": 10_000_000, "billion": 1_000_000_000}
_OPERATORS = {
    "+": r"\+|\b(?:plus|added to)\b",
    "-": r"-|\bminus\b",
    "*": r"[*×]|(?<![a-z])x(?![a-z])|\b(?:times|multipl(?:y|ied)(?: by)?)\b",
    "/": r"[/÷]|\b(?:divide|divided) by\b",
}
_COMMANDS = {"multiply": ("by", "*"), "divide": ("by", "/"),
             "add": ("and", "+"), "subtract": ("from", "-")}


def number(text):
    text = text.strip()
    if text.startswith("-") and not text[1:].strip().startswith("-"):
        value = number(text[1:])
        return -value if value is not None else None
    parts = text.split()
    scale = _SCALES[parts.pop()] if parts and parts[-1] in _SCALES else 1
    if len(parts) == 2 and parts[0] in _TENS and 0 < _SMALL.get(parts[1], 0) < 10:
        return (_TENS[parts[0]] + _SMALL[parts[1]]) * scale
    if len(parts) != 1:
        return None
    token = parts[0]
    if re.fullmatch(r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?:\.[0-9]{1,6})?", token):
        return Decimal(token.replace(",", "")) * scale
    if token in _SMALL or token in _TENS:
        return (_SMALL.get(token) or _TENS.get(token, 0)) * scale
    return None


def parse(text):
    if len(text) > 180:
        return None
    q = " ".join(text.casefold().replace("−", "-").replace("’", "'").split())
    q = re.sub(r"^(?:please )?(?:(?:what is|what's|how much is|calculate|compute|solve)\s*:?\s+)?", "", q)
    q = q.rstrip(" ?=.")
    q = re.sub(r"\b(" + "|".join(_TENS) + r")-(?=[a-z])", r"\1 ", q)
    percent = re.fullmatch(r"(.+?)\s*(?:%|percent)\s+of\s+(.+)", q)
    if percent:
        rate, base = map(number, percent.groups())
        if rate is not None and base is not None:
            return base, "*", Decimal(rate) / 100
        return None
    q = re.sub(r"^(?:the )?sum of ", "add ", q)
    verb, _, rest = q.partition(" ")
    if verb in _COMMANDS:
        separator, op = _COMMANDS[verb]
        left, _, right = rest.partition(f" {separator} ")
        if verb == "subtract":
            left, right = right, left
    else:
        for op, pattern in _OPERATORS.items():
            match = re.compile(pattern).search(q, int(q.startswith("-")))
            if match and number(q[:match.start()]) is not None:
                left, right = q[:match.start()], q[match.end():]
                break
        else:
            return None
    a, b = number(left), number(right)
    if a is None or b is None:
        return None
    return a, op, b


def result(pair):
    """Only accept calculations with a verifiable, finite decimal result."""
    a, op, b = pair
    with localcontext() as ctx:
        ctx.prec = 60
        a, b = Decimal(a), Decimal(b)
        if op == "/":
            if not b:
                return None
            value = a / b
            return value if value.as_tuple().exponent >= -12 else None
        return {"+": a+b, "-": a-b, "*": a*b}[op]


def display(value):
    raw = format(Decimal(value), "f")
    return raw.rstrip("0").rstrip(".") if "." in raw else raw


def correct(pair, text):
    """Allow an answer or one equation. Reject contradictory extra numbers."""
    expected = result(pair)
    if expected is None:
        return False
    text = text.strip().replace("−", "-").replace("**", "").replace("\x60", "")
    if "=" in text:
        lhs, _, text = text.rpartition("=")
        if parse(lhs) != pair:
            return False
    token = re.fullmatch(
        r"\s*(?:(?:the )?(?:answer|result|solution)(?: is|:)?\s*|it(?:'s| is)\s+)?"
        r"(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*[.!]?\s*", text, re.I)
    return bool(token and Decimal(token[1].replace(",", "")) == expected)
