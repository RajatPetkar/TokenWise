import asyncio
import json
import threading
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import coach, planner, providers, storage, training
from app.config import settings
from app.main import app

HEADER = {"X-TokenWise": "1"}
URL = "/api/learning"
PROMPT = "Explain what a web browser does."


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "database", tmp_path / "example.db")
    monkeypatch.setattr(settings, "cloud_provider", "openai")
    monkeypatch.setattr(settings, "ollama_model", "gemma3:1b")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")

    async def generate(mode, messages, options, cfg):
        c.calls.append((mode, messages))
        yield c.answer if mode == "cloud" else "A local draft."
        yield (
            c.finish,
            providers.metadata(mode, "teacher" if mode == "cloud" else cfg.ollama_model, None, cfg),
        )

    async def infer(job):
        c.jobs.append(job)
        return "A different reply."

    monkeypatch.setattr(providers, "generate", generate)
    monkeypatch.setattr(coach, "infer", infer)
    with TestClient(app) as c:
        c.calls, c.jobs = [], []
        c.answer, c.finish = "A browser displays web pages.", "stop"
        yield c


def send(c, prompt=PROMPT, **options):
    body = {
        "conversation_id": str(uuid4()),
        "model": "cloud",
        "messages": [{"role": "user", "content": prompt}],
        **options,
    }
    return c.post("/v1/chat/completions", json=body).raise_for_status()


def configure(c, shadow=True, discover=True, scope=""):
    return c.put(
        URL + "/options" + scope, json={"discover": discover, "shadow": shadow}, headers=HEADER
    ).raise_for_status()


def report(c, scope=""):
    return c.get(URL + scope).raise_for_status().json()


def wait_for(c, state, scope=""):
    for _ in range(150):
        row = report(c, scope)["items"][0]
        if row["state"] == state:
            return row
        time.sleep(0.01)
    pytest.fail(str(row))


def act(c, item, action, scope=""):
    return c.post(URL + "/reviews/" + str(item["id"]) + scope, json={"action": action}, headers=HEADER)


def test_review_provenance_approval_and_forgetting(client):
    c = client
    assert c.put(URL + "/options", json={"discover": False, "shadow": False}).status_code == 403
    turn = send(c).json()["tokenwise"]["id"]
    data = report(c)
    assert data["discover"] and not data["shadow"] and not c.jobs
    (item,) = data["items"]
    assert (item["turn"], item["provider"], item["model"]) == (turn, "OpenAI", "teacher")
    assert item["decision"] == "review" and item["source"] == "Automatic"
    assert not item.get("revision")
    send(c)
    assert len(report(c)["items"]) == 1
    assert act(c, item, "local").status_code == 409
    act(c, item, "dismiss").raise_for_status()
    assert report(c)["items"][0]["decision"] == "dismissed"
    act(c, item, "restore").raise_for_status()
    act(c, item, "approve").raise_for_status()
    item = report(c)["items"][0]
    assert item["decision"] == "approved"
    body = training.Start(examples=[{"id": item["memory"], "revision": item["revision"]}])
    with storage.database() as db:
        assert training.selected(db, None, body)[0]["source"] == "Approved in Learning"
        assert db.execute("SELECT count(*) FROM training_runs").fetchone()[0] == 0
    c.delete("/api/chats/" + item["chat"]).raise_for_status()
    assert not report(c)["items"]


def test_background_does_not_hold_stream_or_charge_again(client, monkeypatch):
    c = client
    configure(c)
    gate = threading.Event()

    async def infer(job):
        c.jobs.append(job)
        while not gate.is_set():
            await asyncio.sleep(0.005)
        return "24"

    monkeypatch.setattr(coach, "infer", infer)
    c.answer = "25"
    response = send(c, "12 + 13", stream=True)
    assert "data: [DONE]" in response.text
    item = wait_for(c, "running")
    gate.set()
    item = wait_for(c, "done")
    assert item["comparison"] == "gap" and item["priority"] == 95
    assert c.calls == [("cloud", c.jobs[0].messages)]
    assert len(c.get("/api/chats/" + item["chat"]).json()) == 1
    assert c.get("/api/savings").json()["replies"] == 1

    def math():
        return next(s for s in report(c)["skills"] if s["id"] == "math")

    assert math()["gaps"] == 1
    act(c, item, "tie").raise_for_status()
    assert math()["gaps"] == 0 and math()["comparable"] == 1
    act(c, item, "cloud").raise_for_status()
    assert report(c)["items"][0]["priority"] == 100
    act(c, item, "clear").raise_for_status()
    assert report(c)["items"][0]["priority"] == 95
    assert not item["memory"]
    act(c, item, "approve").raise_for_status()
    assert report(c)["items"][0]["revision"]
    c.patch("/api/turns/" + str(item["turn"]), json={"answer": "Corrected"}).raise_for_status()
    assert not report(c)["items"]


def test_filter_sensitive_partial_and_unsaved_inputs(client):
    c = client
    configure(c)
    for text in (
        "Explain my API key abcdefgh.",
        "Read this\nnotes.txt:\nhello",
        "Explain red. Don't train on this.",
        "Explain today's weather.",
        "Hello",
    ):
        send(c, text)
    send(c, use_memory=False)
    send(c, conversation_id=None, use_memory=True)
    send(c, model="local")
    c.finish = "length"
    send(c)
    c.finish = "stop"
    c.answer = "This answer contains a password"
    send(c)
    c.answer = "No more examples."
    c.put("/api/memory/options", headers=HEADER, json={"enabled": False}).raise_for_status()
    send(c)
    assert not report(c)["items"] and not c.jobs


def test_scoped_shadow_only_and_disagreement(client):
    c = client
    project = c.post(
        "/api/projects",
        headers=HEADER,
        json={"name": "Team", "instructions": "Private rule", "share": False},
    ).json()["id"]
    scope = "?project_id=" + str(project)
    configure(c, discover=False, scope=scope)
    send(c, project_id=project)
    item = wait_for(c, "done", scope)
    assert item["comparison"] == "different" and item["decision"] == "excluded"
    assert item["local_answer"] != "Private rule" and len(c.jobs[0].messages) == 1
    assert not report(c)["shadow"] and not report(c)["items"]
    assert act(c, item, "local").status_code == 404
    assert act(c, item, "approve", scope).status_code == 409
    assert sum(s["unjudged"] for s in report(c, scope)["skills"]) == 1
    configure(c, False, False, scope)
    send(c, "Explain a page.", project_id=project)
    assert len(report(c, scope)["items"]) == 1


def test_retry_and_fallback_ranking(client, monkeypatch):
    c = client
    chat = str(uuid4())
    turn = send(c, model="local", conversation_id=chat).json()["tokenwise"]["id"]
    send(c, conversation_id=chat, retry_of=turn)
    assert report(c)["items"][0]["priority"] == 85

    async def plan(intent, messages, *args):
        return planner.Plan("test", messages=messages, timeout=1)

    monkeypatch.setattr(planner, "plan", plan)
    c.answer = "25"
    send(c, "12 + 13", model="auto")
    assert report(c)["items"][0]["priority"] == 90
    assert sum(s["fallback"] for s in report(c)["skills"]) == 1
    assert sum(s["negative"] for s in report(c)["skills"]) == 1


def test_stopped_jobs_and_local_failure_do_not_affect_chat(client, monkeypatch):
    c = client
    configure(c)

    async def stall(job):
        await asyncio.sleep(60)

    monkeypatch.setattr(coach, "infer", stall)
    send(c)
    wait_for(c, "running")
    for i in range(5):
        send(c, f"Explain concept {i}.")
    assert wait_for(c, "skipped")["note"] == "Shadow queue full"
    configure(c, False)
    assert all(i["state"] == "skipped" for i in report(c)["items"])

    def faulty_index(*args):
        raise ValueError()

    monkeypatch.setattr(coach, "discover", faulty_index)
    assert send(c, "Explain colors").json()["choices"][0]["message"]["content"] == c.answer
    assert c.get("/api/savings").json()["replies"] == 7


def test_failed_inference_and_deletion(client, monkeypatch):
    c = client
    configure(c)

    async def offline(job):
        raise httpx.ConnectError("internal details")

    monkeypatch.setattr(coach, "infer", offline)
    send(c)
    item = wait_for(c, "skipped")
    assert item["decision"] == "review" and "internal details" not in item["note"]
    c.delete("/api/memory/" + str(item["memory"]), headers=HEADER).raise_for_status()
    assert not report(c)["items"]


def test_holdout_fit_and_active_model(client):
    c = client
    send(c)
    item = report(c)["items"][0]
    act(c, item, "approve").raise_for_status()
    mid = item["memory"]
    with storage.database() as db:
        points = [{"examples": [{"id": mid, "loss": loss}]} for loss in (2, 1, 3)]
        run = db.execute(
            """INSERT INTO training_runs(base,digest,epochs,status,stage,best,metrics,tag,active)
              VALUES('test','digest',2,'completed','ready',1,?,'local-tuned:latest',1)""",
            (json.dumps(points),),
        ).lastrowid
        db.execute(
            "INSERT INTO training_sources VALUES(?,?,?,?)",
            (run, mid, "validation", json.dumps({"task": item["task"]})),
        )
    data = report(c)
    assert data["activeRun"] == data["items"][0]["lastRun"] == run
    skill = next(s for s in data["skills"] if s["id"] == item["task"])
    assert skill["changes"] == {"validation": {"count": 1, "run": run, "before": 2, "after": 1}}
    configure(c)
    send(c, "Explain an internet address.")
    assert wait_for(c, "done")["local_model"] == data["model"] == "local-tuned:latest"


def test_loopback_only_and_structured_output(monkeypatch):
    calls = []
    tag = {"name": "local:latest", "remote_model": "hosted"}

    def handler(request):
        calls.append(request)
        assert request.url.host == "127.0.0.1" and "authorization" not in request.headers
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [tag]})
        assert json.loads(request.content)["format"] == "json"
        return httpx.Response(200, json={"message": {"content": '{"a":1}'}, "done": True})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw)
    )
    job = coach.Job(1, None, "local", [], True)
    monkeypatch.setattr(settings, "ollama_base_url", "https://remote.example")
    with pytest.raises(ValueError):
        asyncio.run(coach.infer(job))
    assert not calls
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    with pytest.raises(ValueError):
        asyncio.run(coach.infer(job))
    assert len(calls) == 1
    del tag["remote_model"]
    assert asyncio.run(coach.infer(job)) == '{"a":1}'
    intent = coach.recognize("Return JSON", [], True)
    assert coach.assessment("Return JSON", '{"a":1}', "[]", intent, True)[0] == "gap"
    assert coach.assessment("Return JSON", '{"a":1}', '{ "a": 1 }', intent, True)[0] == "match"


def test_clearing_keeps_approval_and_deduplicates_short_answers(client):
    c = client
    configure(c)
    c.answer = "4"
    send(c, "2 + 2")
    wait_for(c, "done")
    send(c, "2 + 2")
    assert wait_for(c, "done")["decision"] == "excluded"
    item = report(c)["items"][1]
    act(c, item, "cloud").raise_for_status()
    act(c, item, "approve").raise_for_status()
    assert c.delete(URL + "/shadows").status_code == 403
    c.delete(URL + "/shadows", headers=HEADER).raise_for_status()
    (saved,) = report(c)["items"]
    assert saved["state"] == "off" and saved["decision"] == "approved"
    assert saved["vote"] is None and saved["local_answer"] is None
    assert report(c)["shadow"] and saved["revision"]


def test_bad_cloud_json_and_follow_ups_are_comparison_only(client):
    c = client
    configure(c)
    c.answer = "[]"
    send(c, "Return JSON", response_format={"type": "json_object"})
    bad = wait_for(c, "done")
    assert bad["decision"] == "excluded" and bad["comparison"] == "reference"
    c.answer = "A browser displays web pages."
    chat = str(uuid4())
    send(c, conversation_id=chat)
    send(c, "Explain it", conversation_id=chat)
    item = wait_for(c, "done")
    assert item["decision"] == "excluded" and len(c.jobs[-1].messages) == 3
