"""Resolve a bounded sequence of numeric follow-ups against verified answers."""
from . import arithmetic
import re


def normalize(text):
    q = " ".join(text.casefold().replace("’", "'").split())
    for _ in range(5):
        cleaned = re.sub(r"^(?:hi|hello|hey|please|pls|kindly|quick question|"
                         r"(?:can|could|would|will) you|i (?:want|need) you to|"
                         r"briefly|simply)[\s,!:]+(?=[\w-])", "", q)
        if cleaned == q or cleaned in ("there", "there!", "there?"):
            break
        q = cleaned
    return re.sub(r"[, ]+please[.!?]*$", "", q)


def calculation(q, history):
    pair = arithmetic.parse(q)
    if pair or not history or len(q) > 180:
        return pair
    follow = re.fullmatch(r"(?:(?:and|now|then) )?(?:(multiply|divide) (?:it|that|the result) by (.+?)"
                          r"|add (.+?) to (?:it|that)|subtract (.+?) from (?:it|that))[?.!]*", q)
    if follow:
        prior = previous_calculation(history)
        if prior is not None:
            if follow[1]:
                pair = arithmetic.parse(f"{follow[1]} {prior} by {follow[2]}")
            else:
                op = "+" if follow[3] else "-"
                pair = arithmetic.parse(f"{prior} {op} {follow[3] or follow[4]}")
    return pair


def previous_calculation(history):
    # A pronoun may refer to an edited, incorrect or ambiguous reply. Resolve it
    # only when both the previous question and visible answer agree.
    if len(history) < 2 or [m["role"] for m in history[-2:]] != ["user", "assistant"]:
        return None
    pair = calculation(normalize(history[-2]["content"]), history[:-2])
    if pair and arithmetic.correct(pair, history[-1]["content"]):
        return arithmetic.display(arithmetic.result(pair))
    return None
