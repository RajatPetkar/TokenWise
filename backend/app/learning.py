"""Extract durable user instructions locally, never from generated text or pasted files."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Fact:
    kind: str
    content: str
    prompt: str = ""


SECRET = re.compile(
    r"(?i)\b(?:pass(?:word|code)|api[ _-]?key|access token|secret key|private key|"
    r"credit card|social security|bearer)\b|(?:sk-|ghp_|AIza)[\w-]{12,}")
PREFIX = re.compile(
    r"^(?:(?:please|kindly|can you|could you|i want you to|i'd like you to)\s+)*"
    r"(?:(remember(?: this)?(?: that)?|save (?:this )?(?:as )?(?:a )?(?:preference|rule)|"
    r"(?:my )?(?:preference|rule)|from now on|going forward|in future(?: replies)?|"
    r"for (?:all )?future (?:chats|responses|replies))\b[\s,:-]+)?", re.I)
RULE = re.compile(r"^(?:always|never|do not|don't|avoid|make sure (?:to|you)|"
                  r"you (?:must|should always)|every time)\b", re.I)
STYLE = re.compile(r"^(?:keep (?:your |the |my )?(?:answers|replies|responses|explanations) |"
                   r"(?:answer|reply|respond|speak|talk to me) (?:only )?in |"
                   r"use (?:short sentences|bullet points|plain english|simple (?:words|language)|"
                   r"metric units|markdown|british english|american english)\b)", re.I)
PROFILE = re.compile(r"^(?:my (?:name|favou?rite \w+|preferred \w+|timezone|time zone|pronouns) (?:is|are)|"
                     r"call me|i (?:like|love|dislike|hate|don't like|usually use|work as|use|"
                     r"am (?:a|an)|mostly use|mainly use))\s+.+", re.I)
ONCE = re.compile(r"\b(?:this time|for now|just once|for this (?:one|answer|task|request)|"
                  r"the following|as an example|do not (?:save|remember)|don't (?:save|remember))\b", re.I)
ACCEPT = re.compile(r"(?:thanks|thank you|great|perfect|correct|that (?:worked|helps|was helpful)|"
                    r"exactly|looks good|that's right|that is correct)(?: so much| a lot)?[.! ]*", re.I)


def statement(text):
    text = text.strip().replace("’", "'")
    if not text or len(text) > 600 or ONCE.search(text) or "?" in text:
        return None
    if re.search(r"(?:[,;:] | and | then | to )(?:please )?(?:tell|explain|write|create|"
                 r"solve|calculate|draft|generate|find|show|summarize|how|what|why)\b", text, re.I):
        return None
    if re.match(r"^(?:please )?(?:write|answer|reply|respond) in .{1,30}[:,]", text, re.I):
        return None
    prefix = PREFIX.match(text)
    marker = (prefix[1] or "").casefold()
    value = text[prefix.end():].strip()
    if not value or re.match(r"^(?:what|why|how|where|when|whether|if|to remind me)\b", value, re.I):
        return None
    preference = re.match(r"^(?:i (?:strongly )?prefer|my preference is)\s+(.+)", value, re.I)
    if preference:
        return Fact("preference", preference[1])
    if "rule" in marker or RULE.match(value) or re.search(r"\b(?:always|from now on|every time)[.!]*$", value, re.I) or (
            marker.startswith(("from now", "going forward", "in future", "for "))):
        return Fact("rule", value)
    if marker or PROFILE.match(value) or STYLE.match(value):
        return Fact("preference", value)
    return None


def extract(prompt):
    """Return facts and whether the entire request is a local memory operation."""
    text = prompt.strip()
    if not text or len(text) > 1600 or SECRET.search(text) or "\x60\x60\x60" in text:
        return [], False
    example = re.fullmatch(
        r"(?:(?:remember|save) (?:this |the )?)?example\s*:\s*(?:prompt:\s*)?(.+?)"
        r"\s*(?:=>|->|→|\nanswer:)\s*(.+)", text, re.I | re.S)
    if example and example[1].strip() and example[2].strip():
        return [Fact("example", example[2].strip(), example[1].strip())], True
    # A heading plus a body could be an attachment, a quote or text to rewrite.
    if re.search(r":\s*\n|(?:^|\n)\s*(?:>|[-*] |\w+\.\w+:)", text):
        return [], False
    text = re.sub(r"^(can|could|would) you (please )?remember (.+)\?$", r"remember \3", text, flags=re.I)
    parts = re.split(r"(?<=[.!?])\s+|\n+|;\s+|,? and (?=(?:always|never|i prefer|do not|don't)\b)", text, flags=re.I)
    if len(parts) > 6:
        return [], False
    facts = [statement(part) for part in parts]
    if not facts[0] or ("\n" in text and not all(facts)):
        return [], False
    return [fact for fact in facts if fact], all(facts)


RECALL = re.compile(r"(?:what (?:do you (?:know|remember) about me|are my (?:preferences|rules))|"
                    r"(?:show|list)(?: me)? my (?:saved )?(?:preferences|rules|memories)|"
                    r"what(?: is|'s) my name)[?.! ]*", re.I)


def memory_reply(db, prompt, project_id, use_memory):
    if not use_memory or not db.execute("SELECT enabled FROM memory_options WHERE id=1").fetchone()[0]:
        return "Memory is paused for this request. No memory was saved or recalled."
    if not RECALL.fullmatch(prompt.strip()):
        return "Saved in this workspace’s memory."
    query = prompt.casefold()
    entries = db.execute("""SELECT kind,content FROM memories
        WHERE project_id IS ? AND kind!='example' ORDER BY updated DESC,id DESC""", (project_id,))
    selected = []
    for row in entries:
        if "my name" in query:
            match = re.fullmatch(r"(?:my name is|call me) (.+)", row["content"], re.I)
            if match:
                return "You asked me to call you " + match[1].rstrip(".") + "."
            continue
        if ("rules" in query and row["kind"] != "rule") or (
                "preferences" in query and row["kind"] != "preference"):
            continue
        selected.append("- " + row["content"])
        if len(selected) == 12:
            break
    return "\n".join(selected) or "I don’t have that saved in this workspace."
