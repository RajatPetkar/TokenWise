"""Routing regression corpus. Task recognition is separate from model qualification."""
import pytest

from app import routing
from app.intent import recognize


CASES = {
    "math": [
        "10 thousand multiply by 2",
        "10000 * 2",
        "Could you please calculate 8 times 4?",
        "What's 12.5% of 400?",
        "-5 + 8",
        "7 divided by 2",
        "What is the sum of 12 and 14?",
        "Multiply 2.5 by 4",
        "What's 18% of 1 lakh?",
    ],
    "explain": [
        "How does DNS work?",
        "Could you explain recursion simply?",
        "What are prime numbers?",
        "Explain what JSON is",
        "What is a complex number?",
        "What does HTTP mean?",
        "Tell me about photosynthesis",
        "ELI5: gravity",
    ],
    "summary": [
        "Can you summarize this? We ship Friday.",
        "Give me a short summary of the following: We agreed.",
        "TL;DR: Updates are pending.",
        "Summarise the email below: Hello, see you soon.",
    ],
    "rewrite": [
        "Fix the grammar: I has a bike",
        "Please rephrase: Thanks for your time",
        "Make this more professional: send me the file",
        "Can you proofread this sentence: I are late.",
    ],
    "email": [
        "Write an email to Sam about the meeting",
        "Can you draft a mail to Maya asking for leave?",
    ],
    "chat": [
        "Hi there!",
        "Thanks!",
        "What is the capital of France?",
        "Which is bigger, 10 or 20?",
    ],
    "python": [
        "Write a Python function to reverse a string",
        "Can you write a simple Python script to count words?",
    ],
    "json": [
        "Return JSON only",
        "Format this as JSON: name Maya",
    ],
    "cloud": [
        "Hey can you design a payment system?",
        "What is the weather in Delhi now?",
        "Who won yesterday's match?",
        "What is the current price of gold?",
        "Explain recursion and implement it in JavaScript",
        "Summarize this and draft an email",
        "Write a Python function and explain every line",
        "What is 5 / 0?",
        "What is two times three plus ten?",
        "Which stock should I buy?",
        "Debug a production outage",
        "Hello, translate this into French",
        "Write a poem",
        "Classify these tickets",
        "Return JSON with the latest stock prices",
        "What is 2^8?",
        "Hi, solve this differential equation",
        "Write an email and return JSON",
    ],
}


@pytest.mark.parametrize("task,prompt", [(task, prompt) for task, prompts in CASES.items()
                                        for prompt in prompts])
def test_intent(task, prompt):
    result = recognize(prompt)
    if task == "cloud":
        assert result.task in {"complex", "unknown"} and result.reason
    else:
        assert result.task == task


@pytest.mark.parametrize("prompt,good,bad", [
    ("2.5 times 2", "5", "0.5"),
    ("7 divided by 2", "3.5", "3"),
    ("0.1 + 0.2", "0.3", "0.30000000000000004"),
    ("What's 12.5% of 400?", "50", "50%"),
    ("-2 times 4", "-8", "+8"),
    ("2 + 2", "4", "5, but 4"),
    ("2 + 2", "The answer is 4.", "3 + 3 = 4"),
])
def test_verified_math(prompt, good, bad):
    assert not routing.invalid("math", good, "stop", prompt)
    assert routing.invalid("math", bad, "stop", prompt)


def test_context_and_ambiguity():
    history = [dict(role="user", content="Explain gravity"), dict(role="assistant", content="...")]
    assert recognize("Give me an example", history).task == "explain"
    assert recognize("Give me an example").task == "unknown"
    history[0]["content"] = "Debug this script"
    assert recognize("Explain that", history).task == "complex"
    history[0]["content"] = "2+2"
    history[1]["content"] = "5"
    assert recognize("Now multiply it by 3", history).task == "unknown"
    history[1]["content"] = "4"
    assert recognize("Now multiply it by 3", history).calculation == (4, "*", 3)


def test_validate_all_code_blocks_and_strict_json():
    text = "```python\nx = 1\n```\n```python\ndef broken(:\n```"
    assert routing.invalid("python", text, "stop")
    assert not routing.matches("json", '{"count":true}', {"count": 1})
    assert routing.invalid("json", "[]", "stop", "JSON object")
    assert routing.clean("json", ['```json\n{"ok":', 'true}\n```']) == ['{"ok":true}']
    assert routing.clean("json", ["prefix\n```json\n{}\n```"])[0].startswith("prefix")



@pytest.mark.parametrize("prompt,task", [
    ("Summarize: Today we released a product and yesterday we tested it.", "summary"),
    ("Rewrite this politely:\nThe current version is awful.", "rewrite"),
    ("Summarize today's news", "complex"),
    ("Summarize and then translate: Hello.", "complex"),
    ("Summarize the following: The API returns JSON only.", "summary"),
])
def test_task_and_pasted_source(prompt, task):
    assert recognize(prompt).task == task


def test_multiple_followups_require_verified_history():
    history = [dict(role="user", content="5 + 5"), dict(role="assistant", content="10"),
               dict(role="user", content="Multiply that by 3"), dict(role="assistant", content="30")]
    assert recognize("Add 2 to that", history).calculation == (30, "+", 2)
    history[1]["content"] = "9"
    assert recognize("Add 2 to that", history).task == "unknown"


def test_format_alone_does_not_qualify_classification():
    assert recognize("Classify these tickets", json_object=True).task == "unknown"
