import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "cloud_provider", "openai")
    monkeypatch.setattr(settings, "database", tmp_path / "db.sqlite3")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("test-credential"))
    monkeypatch.setattr(settings, "openai_input_per_million", 2)
    monkeypatch.setattr(settings, "openai_output_per_million", 4)
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    calls = []
    events = [
        {"choices": [{"delta": {"content": "Hi"}}]},
        {"choices": [{"delta": {"content": "!"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}},
    ]

    def respond(request):
        calls.append(request)
        data = "".join("data: " + json.dumps(event) + "\n\n" for event in events)
        return httpx.Response(200, text=data + "data: [DONE]\n\n")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    with TestClient(app) as api:
        api.calls = calls
        api.events = events
        yield api


def ask(client, mode="local", **options):
    return client.post("/v1/chat/completions", json={
        "model": mode, "messages": [{"role": "user", "content": "Hello"}], **options
    })


def test_local_stream_and_usage(client):
    result = ask(client, stream=True, stream_options={"include_usage": True})
    assert result.headers["content-type"].startswith("text/event-stream")
    assert result.text.endswith("data: [DONE]\n\n")
    chunks = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: {")]
    assert chunks[0]["choices"][0]["delta"]["content"] == "Hi"
    assert chunks[1]["choices"][0]["delta"]["content"] == "!"
    assert chunks[-2]["tokenwise"]["cost"] == 0
    assert chunks[-1]["usage"]["total_tokens"] == 7
    assert client.calls[0].url.host == "127.0.0.1"
    assert "authorization" not in client.calls[0].headers
    assert client.get("/api/chats").json() == []


def test_cloud_secret_and_pricing(client):
    assert "test-credential" not in client.get("/api/config").text
    data = ask(client, "cloud").json()
    assert data["choices"][0]["message"]["content"] == "Hi!"
    assert data["tokenwise"]["cost"] == pytest.approx(0.000018)
    assert client.calls[0].url.host == "api.openai.com"
    assert client.calls[0].headers["authorization"] == "Bearer test-credential"


def test_history_edit_retry_and_delete(client):
    chat = str(uuid4())
    first = ask(client, conversation_id=chat).json()["tokenwise"]["id"]
    assert client.patch(f"/api/turns/{first}", json={"rating": 1, "answer": "Edited"}).is_success
    ask(client, conversation_id=chat)
    assert json.loads(client.calls[1].content)["messages"][1]["content"] == "Edited"
    ask(client, "cloud", conversation_id=chat, retry_of=first)
    assert len(json.loads(client.calls[2].content)["messages"]) == 1
    assert client.get("/api/chats").json() == [{"id": chat, "title": "Hello"}]
    history = client.get("/api/chats/" + chat).json()
    assert history[0]["rating"] == 1 and history[0]["edited"]
    assert history[-1]["meta"]["retry_of"] == first
    client.delete("/api/chats/" + chat)
    assert not client.get("/api/chats").json()


def test_no_key_or_invalid_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    assert "OPENAI_API_KEY" in ask(client, "cloud").text
    assert ask(client, "invalid-mode").status_code == 422
    assert not client.calls


def test_partial_stream_does_not_persist_or_fallback(client):
    del client.events[1:]
    result = ask(client, stream=True, conversation_id=str(uuid4()))
    assert "Stream ended unexpectedly" in result.text
    assert not client.get("/api/chats").json()
    assert len(client.calls) == 1


def test_missing_usage(client):
    client.events.pop()
    meta = ask(client, "cloud").json()["tokenwise"]
    assert meta["cost"] is None and meta["usage"] is None


def test_net_savings_and_manual_fallback(client, monkeypatch):
    stats = lambda: client.get("/api/savings").json()
    assert stats()["usd"] is None
    chat = str(uuid4())
    first = ask(client, conversation_id=chat).json()["tokenwise"]["id"]
    assert stats()["usd"] == pytest.approx(0.000018)
    monkeypatch.setattr(settings, "openai_input_per_million", 10)
    ask(client, conversation_id=chat, retry_of=first)
    assert stats()["tokens"] == 7
    assert stats()["usd"] == pytest.approx(0.000018)
    ask(client, "cloud", conversation_id=chat, retry_of=first)
    assert stats()["tokens"] == 0 and stats()["usd"] == 0
    assert stats()["fallback"] == stats()["localTasks"] == 1
    ask(client, "cloud", conversation_id=chat, retry_of=first)
    client.delete("/api/chats/" + chat)
    result = stats()
    assert result["usd"] == pytest.approx(-0.000058)
    assert result["replies"] == 4 and result["local"] == 2
    assert len(result["trend"]) == 7
    assert result["trend"][-1]["tokens"] == result["tokens"] == -7


def test_external_requests_and_missing_counts(client):
    client.events.pop()
    ask(client)
    stats = client.get("/api/savings").json()
    assert stats["tokens"] is None and stats["usd"] is None
    assert stats["missing"] == 1
    client.events.clear()
    ask(client)
    assert client.get("/api/savings").json()["failed"] == 1


def test_settings_protection_and_persistence(client, tmp_path, monkeypatch):
    from app import connections
    from dotenv import dotenv_values
    monkeypatch.setattr(connections, "ENV", tmp_path / ".env")
    monkeypatch.setattr(settings, "ollama_model", "old")
    monkeypatch.setattr(settings, "openai_model", "old")
    endpoint = "/api/config"
    headers = {"X-TokenWise":"1"}
    data = dict(local="qwen2.5:3b", cloud="gpt-4.1-mini", inputPrice=.4, outputPrice=1.6,
                key="sk-secret-test-only")
    assert client.put(endpoint, json=data).status_code == 403
    assert client.post("/api/ollama", json={"action":"install"}).status_code == 403
    result = client.put(endpoint, headers=headers, json=data)
    assert result.json()["hasKey"]
    assert data["key"] not in result.text
    assert connections.ENV.stat().st_mode & 0o777 == 0o600
    assert dotenv_values(connections.ENV)["OPENAI_API_KEY"] == data["key"]
    assert ask(client, "cloud").json()["tokenwise"]["cost"] == pytest.approx(0.0000052)
    assert client.calls[-1].headers["authorization"] == "Bearer " + data["key"]
    assert client.post("/api/cloud/test", headers=headers).is_success
    data["local"] = "../bad"
    result = client.put(endpoint, headers=headers, json=data)
    assert result.status_code == 422 and data["key"] not in result.text
    data.update(local="qwen2.5:7b", removeKey=True)
    assert not client.put(endpoint, headers=headers, json=data).json()["hasKey"]
    assert not dotenv_values(connections.ENV)["OPENAI_API_KEY"]


def test_ollama_status_and_pull(client, monkeypatch):
    import asyncio
    from app import ollama
    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models":[{"name":"qwen2.5:7b"}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities":["completion"]})
        assert request.url.path == "/api/pull"
        assert json.loads(request.content)["model"] == "qwen2.5:3b"
        return httpx.Response(200, text='{"total":10,"completed":5}\n{"status":"success"}\n')
    original = httpx._client.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond)))
    assert client.get("/api/ollama").json()["models"] == ["qwen2.5:7b"]
    asyncio.run(ollama.run("pull", "qwen2.5:3b"))
    assert "downloaded" in ollama.progress["message"]


def test_verified_installer(tmp_path, monkeypatch):
    import asyncio
    import hashlib
    import subprocess
    from app import ollama
    monkeypatch.setattr(ollama, "HOME", tmp_path / "app")
    monkeypatch.setattr(ollama, "INSTALL", ollama.HOME / "release")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/ollama").write_text("inert test fixture")
    data = subprocess.check_output(["tar", "--zstd", "-cf", "-", "bin"], cwd=tmp_path)
    original = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=data))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=transport))
    monkeypatch.setattr(ollama.shutil, "disk_usage", lambda path: type("Disk", (), {"free": 11_000_000_000}))
    with pytest.raises(RuntimeError, match="verification"):
        asyncio.run(ollama.install())
    assert not ollama.INSTALL.exists()
    monkeypatch.setattr(ollama, "DIGEST", hashlib.sha256(data).hexdigest())
    asyncio.run(ollama.install())
    assert (ollama.INSTALL / "bin/ollama").read_bytes() == b"inert test fixture"


def test_partial_savings_after_prices_set(client, monkeypatch):
    monkeypatch.setattr(settings, "openai_input_per_million", None)
    ask(client)
    assert client.get("/api/savings").json()["usd"] is None
    monkeypatch.setattr(settings, "openai_input_per_million", 2)
    ask(client)
    result = client.get("/api/savings").json()
    assert result["unpriced"] == 1
    assert result["usd"] == pytest.approx(.000018)
    assert result["tokens"] == 14


MEMORY_HEADERS = {"X-TokenWise": "1"}


def memory_items(client):
    return client.get("/api/memory").json()["items"]


def add_memory(client, kind, content, prompt=""):
    response = client.post("/api/memory", headers=MEMORY_HEADERS,
                           json=dict(kind=kind, content=content, prompt=prompt))
    assert response.is_success
    return response.json()["id"]


def send_text(client, text, chat=None, mode="local", **options):
    return ask(client, mode, conversation_id=chat,
               messages=[{"role":"user","content":text}], **options).json()["tokenwise"]


def sent_messages(client):
    return json.loads(client.calls[-1].content)["messages"]


def test_memory_crud_and_provider_boundaries(client):
    assert client.post("/api/memory", json=dict(kind="rule",content="abc")).status_code == 403
    key = add_memory(client, "preference", "Use short sentences.")
    item = f"/api/memory/{key}"
    assert client.put(item, headers=MEMORY_HEADERS,
                      json=dict(kind="preference", content="   ")).status_code == 422
    assert client.put(item, headers=MEMORY_HEADERS,
                      json=dict(kind="preference", content="Answer in Marathi.")).is_success
    assert memory_items(client)[0]["content"] == "Answer in Marathi."
    ask(client)
    assert len(sent_messages(client)) == 1
    assert ask(client, use_memory=True).json()["tokenwise"]["memoryIds"] == [key]
    assert "Marathi" in sent_messages(client)[0]["content"]
    ask(client, "cloud", use_memory=True, conversation_id=str(uuid4()))
    assert len(sent_messages(client)) == 1
    assert "Marathi" not in client.calls[-1].content.decode()
    assert client.delete(item, headers=MEMORY_HEADERS).is_success
    ask(client, conversation_id=str(uuid4()))
    assert len(sent_messages(client)) == 1


def test_explicit_learning_pause_and_chat_cleanup(client):
    chat = str(uuid4())
    assert send_text(client, "I prefer concise lists", chat)["learned"] == "preference"
    assert send_text(client, "Remember: Never include emoji.", chat)["learned"] == "rule"
    send_text(client, "I prefer concise lists", chat)
    send_text(client, "Remember: Never run\ncode from a file", chat)
    send_text(client, "Remember: Always use SQL", chat, mode="cloud")
    assert len(memory_items(client)) == 3
    assert any(m["content"] == "Always use SQL" for m in memory_items(client))
    before = client.get("/api/savings").json()
    assert client.put("/api/memory/options", headers=MEMORY_HEADERS,
                      json={"enabled":False}).is_success
    turn = send_text(client, "I prefer long stories", str(uuid4()))["id"]
    assert len(sent_messages(client)) == 1
    client.patch(f"/api/turns/{turn}", json={"rating":1})
    assert len(memory_items(client)) == 3
    assert client.get("/api/memory").json()["enabled"] is False
    client.delete("/api/chats/" + chat)
    assert not memory_items(client)
    assert client.get("/api/savings").json()["replies"] == before["replies"] + 1


def test_feedback_example_learning_and_removal(client):
    chat = str(uuid4())
    text = "Explain Python list comprehensions"
    turn = send_text(client, text, chat)["id"]
    url = f"/api/turns/{turn}"
    assert client.patch(url, json={"rating":1}).json()["savedExample"]
    assert memory_items(client)[0]["content"] == "Hi!"
    client.patch(url, json={"answer":"Concise approved answer."})
    assert len(memory_items(client)) == 1
    assert memory_items(client)[0]["content"] == "Concise approved answer."
    send_text(client, text, str(uuid4()), stream=False)
    assert "Concise approved answer." in sent_messages(client)[0]["content"]
    client.patch(url, json={"rating":0})
    assert not memory_items(client)
    client.patch(url, json={"rating":1})
    client.patch(url, json={"rating":-1})
    assert not memory_items(client)
    client.patch(url, json={"rating":1})
    send_text(client, text, chat, "cloud", retry_of=turn)
    assert not memory_items(client)
    assert len(sent_messages(client)) == 1


def test_keyword_retrieval_on_embedding_failure_and_budget(client):
    ids = [add_memory(client,"example", f"answer {i}", "Python list comprehension")
           for i in range(3)]
    add_memory(client, "example", "unrelated", "Pasta recipes")
    result = send_text(client, "Explain Python list comprehension", str(uuid4()))
    assert client.calls[0].url.path == "/api/embed"
    assert result["memoryIds"] == ids[:0:-1]
    assert "unrelated" not in sent_messages(client)[0]["content"]
    assert client.get("/api/savings").json()["replies"] == 1


def test_embedding_cache_and_invalidation(client, monkeypatch):
    import asyncio
    from app.memory import personalize
    key = add_memory(client,"example","Use an index","Database performance")
    batches = []
    def embed(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.path == "/api/embed"
        inputs = json.loads(request.content)["input"]
        batches.append(len(inputs))
        return httpx.Response(200,json={"embeddings":[[1.,0.]]*len(inputs)})
    original = httpx._client.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(embed)))
    message = [{"role":"user", "content":"Speed up SQL"}]
    assert asyncio.run(personalize(message, None))[1] == [key]
    assert asyncio.run(personalize(message, None))[1] == [key]
    client.put(f"/api/memory/{key}", headers=MEMORY_HEADERS,
               json=dict(kind="example", prompt="Query optimization", content="Profile first"))
    assert "Profile first" in asyncio.run(personalize(message,None))[0][0]["content"]
    assert batches == [2,1,2]


def test_phase_two_migration_preserves_history_and_savings(client):
    from app import storage
    chat = str(uuid4())
    ask(client, conversation_id=chat)
    original = client.get("/api/chats/"+chat).json()
    totals = client.get("/api/savings").json()
    with storage.database() as db:
        # Reproduce the previous schema in the fixture's disposable database.
        db.execute("DROP TABLE memories")
        db.execute("DROP TABLE memory_options")
    storage.init()
    storage.init()
    assert client.get("/api/chats/"+chat).json() == original
    assert client.get("/api/savings").json() == totals
    assert memory_items(client) == []


def test_streamed_learning_across_chats_and_savings(client):
    def streamed(chat):
        response = ask(client, conversation_id=chat, stream=True)
        assert response.text.endswith("data: [DONE]\n\n")
        packets = [json.loads(line[6:]) for line in response.text.splitlines()
                   if line.startswith("data: {")]
        return packets[-1]["tokenwise"]

    first = str(uuid4())
    turn = streamed(first)["id"]
    client.patch(f"/api/turns/{turn}", json={"answer": "Accepted local example"})
    assert client.get("/api/chats/" + first).json()[0]["savedExample"]
    example = memory_items(client)[0]["id"]
    second = str(uuid4())
    # Simulate a provider counting the additional input sent for personalization.
    client.events[2]["usage"].update(prompt_tokens=25, total_tokens=27)
    reply = streamed(second)
    assert reply["memoryIds"] == [example]
    assert "Accepted local example" in sent_messages(client)[0]["content"]
    assert reply["usage"]["total_tokens"] == 27
    history = client.get("/api/chats/" + second).json()
    assert history[0]["meta"]["memoryIds"] == [example]
    assert history[0]["prompt"] == "Hello"
    stats = client.get("/api/savings").json()
    assert stats["tokens"] == 34
    assert stats["usd"] == pytest.approx(.000076)
    client.delete("/api/chats/" + first)
    assert not memory_items(client)
    assert client.get("/api/savings").json() == stats
    assert "memoryIds" not in streamed(str(uuid4()))


@pytest.mark.parametrize("provider,host", [
    ("openai", "api.openai.com"), ("gemini", "generativelanguage.googleapis.com"),
    ("anthropic", "api.anthropic.com"), ("xai", "api.grok.com"),
    ("deepseek", "api.deepseek.com"),
])
def test_live_catalog_and_credential_isolation(client, provider, host, monkeypatch):
    requests = []
    def respond(req):
        requests.append(req)
        assert req.url.host == host
        assert "preview-secret" not in str(req.url)
        if provider == "gemini":
            assert req.headers["x-goog-api-key"] == "preview-secret"
            result = {"models":[{"name":"models/fresh-version", "supportedGenerationMethods":["generateContent"]},
                                {"name":"models/not-chat", "supportedGenerationMethods":["embedContent"]}]}
            if len(requests)==1:
                result["nextPageToken"]="next"
            else:
                assert req.url.params["pageToken"] == "next"
        else:
            if provider == "anthropic":
                assert req.headers["x-api-key"] == "preview-secret"
                assert "anthropic-version" in req.headers
            else:
                assert req.headers["Authorization"] == "Bearer preview-secret"
            result={"data":[{"id":"fresh-version"},{"id":"test-image-2"}]}
            if provider in ("anthropic","openai"):
                if len(requests)==1:
                    result.update(has_more=True,last_id="first")
                else:
                    assert req.url.params["after_id" if provider=="anthropic" else "after"]=="first"
        return httpx.Response(200,json=result)
    original = httpx._client.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond)))
    res=client.post("/api/cloud/models",headers=MEMORY_HEADERS,json={"provider":provider,"key":"preview-secret"})
    assert res.json()=={"models":["fresh-version"]}
    assert len(requests)==(2 if provider in ("openai","anthropic","gemini") else 1)
    assert "preview-secret" not in client.get("/api/config").text
    assert settings.cloud_provider == "openai"


@pytest.mark.parametrize("provider,path", [
    ("gemini","/v1beta/openai/chat/completions"), ("anthropic","/v1/messages"),
    ("xai","/v1/chat/completions"), ("deepseek","/chat/completions")
])
def test_switch_stream_price_and_reload(client, monkeypatch, tmp_path, provider, path):
    from app import connections
    from app.config import Settings
    monkeypatch.setattr(connections, "ENV", tmp_path / ".env")
    monkeypatch.setattr(settings,"ollama_model","local-test")
    for key in settings.profile(provider):
        attr = f"{provider}_{key}"
        monkeypatch.setattr(settings,attr,getattr(settings,attr))
    data = dict(local="local-test", provider=provider,cloud="new-model",key="private-other-key",
                inputPrice=1,outputPrice=3)
    config=client.put("/api/config",headers=MEMORY_HEADERS,json=data)
    assert config.json()["provider"] == provider
    assert "private-other-key" not in config.text
    assert Settings(_env_file=connections.ENV).profile(provider)["model"]=="new-model"
    assert ask(client, "cloud",expected_provider="openai").status_code==409
    assert not client.calls
    if provider=="anthropic":
        previous_events = client.events[:]
        client.events[:]=[
            {"type":"message_start","message":{"usage":{"input_tokens":5}}},
            {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hello"}},
            {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}},
            {"type":"message_stop"}]
    messages=[dict(role="system",content="Style"),dict(role="user",content="Test")]
    response=ask(client,"cloud",stream=True,messages=messages)
    assert response.text.endswith("data: [DONE]\n\n")
    packet=[json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: {")][-1]
    assert packet["tokenwise"]["cost"]==pytest.approx(.000011)
    assert packet["tokenwise"]["model"]=="new-model"
    assert client.calls[-1].url.path==path
    assert "test-credential" not in str(client.calls[-1].headers.raw)
    if provider=="anthropic":
        assert json.loads(client.calls[-1].content)["system"]=="Style"
        assert client.calls[-1].headers["x-api-key"]=="private-other-key"
        client.events[:] = previous_events
    else:
        assert client.calls[-1].headers["authorization"]=="Bearer private-other-key"
    ask(client)
    assert client.get("/api/savings").json()["usd"]==pytest.approx(.000011)
    assert settings.openai_api_key.get_secret_value()=="test-credential"


def test_no_credential_on_invalid_catalog(client):
    body={"provider":"arbitrary-host","key":"secret-in-request"}
    resp=client.post("/api/cloud/models",headers=MEMORY_HEADERS,json=body)
    assert resp.status_code==422 and body["key"] not in resp.text
    assert not client.calls


def test_removing_inactive_credential_preserves_active_provider(client, monkeypatch, tmp_path):
    from app import connections
    monkeypatch.setattr(connections, "ENV", tmp_path / ".env")
    monkeypatch.setattr(settings, "ollama_model", "local-model")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("inactive-credential"))
    monkeypatch.setattr(settings, "gemini_model", "chat-beta")
    monkeypatch.setattr(settings, "gemini_input_per_million", None)
    monkeypatch.setattr(settings, "gemini_output_per_million", None)
    data = dict(local="local-model", cloud="chat-beta", provider="gemini", removeKey=True)
    result = client.put("/api/config", headers=MEMORY_HEADERS,json=data).json()
    assert result["provider"] == "openai"
    assert result["hasKey"]
    assert not settings.gemini_api_key.get_secret_value()


def test_ollama_chat_capabilities(client, monkeypatch):
    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200,json={"models":[{"name":"vector-model"},{"name":"chat-model"}]})
        name = json.loads(request.content)["model"]
        return httpx.Response(200,json={"capabilities":["embedding" if name=="vector-model" else "completion"]})
    original = httpx._client.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond)))
    status = client.get("/api/ollama").json()
    assert status["models"] == ["vector-model","chat-model"]
    assert status["chatModels"] == ["chat-model"]


def test_local_catalog_tags_sizes_and_cache(client,monkeypatch):
    from app import library
    monkeypatch.setattr(library, "cache", {})
    urls=[]
    def respond(request):
        urls.append(str(request.url))
        if request.url.path=="/library":
            return httpx.Response(200,text="""
            <a href="/library/demo">demo<span>1b</span></a>
            <a href="/library/vectors">vectors<span>embedding</span></a>
            <a href="/library/hosted">hosted<span>cloud</span></a>""")
        assert request.url.path=="/library/demo"
        return httpx.Response(200,text="""
        <a href="/library/demo:latest"><p>1.2GB · Text</p></a>
        <a href="/library/demo:2b"><span>latest</span><p>1.2GB · Text</p></a>
        <a href="/library/demo:1b"><p>700MB · Text</p></a>
        <a href="/library/demo:1b">demo:1b</a>
        <a href="/library/demo:cloud"><p>4GB</p></a>
        <a href="/library/demo:unknown"><p>Unknown</p></a>""")
    original=httpx._client.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(transport=httpx.MockTransport(respond)))
    models=client.get("/api/ollama/library").json()["models"]
    assert [(m["name"],m["bytes"]) for m in models]==[("demo:1b",700000000),("demo:2b",1200000000)]
    assert client.get("/api/ollama/library?q=demo:2b").json()["models"]==models[1:]
    assert client.get("/api/ollama/library?q=unlisted").json()["models"]==[]
    assert len(urls)==2


def test_local_catalog_failure_does_not_fabricate_sizes(client,monkeypatch):
    from app import library
    monkeypatch.setattr(library,"cache",{})
    assert client.get("/api/ollama/library").status_code==502


def qualify(task):
    import time
    from app import storage
    with storage.database() as db:
        db.execute("INSERT INTO local_checks VALUES (?,?,1,?,?)",
                   (settings.ollama_model, task, int(time.time()), "2 of 2 checks passed"))


def test_auto_new_task_and_manual_privacy(client):
    assert "auto" in [m["id"] for m in client.get("/v1/models").json()["data"]]
    assert send_text(client,"Hello",mode="auto")["mode"]=="cloud"
    assert send_text(client,"Analyse this production architecture",mode="auto")["mode"]=="cloud"
    assert send_text(client,"Classify these tickets",mode="auto")["mode"]=="cloud"
    assert all(c.url.host=="api.openai.com" for c in client.calls)
    client.events.clear()
    assert ask(client,"local").status_code==502
    assert client.calls[-1].url.host=="127.0.0.1" and len(client.calls)==4


def test_evaluation_is_local_not_billable_and_per_model(client, monkeypatch):
    answers = iter(["43","91","43","12"])
    def provider(req):
        assert req.url.host=="127.0.0.1"
        data = {"choices":[{"delta":{"content":next(answers)},"finish_reason":"stop"}]}
        return httpx.Response(200,text="data: "+json.dumps(data)+"\n\ndata: [DONE]\n\n")
    original = httpx._client.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw: original(transport=httpx.MockTransport(provider)))
    def math(report):
        return next(t for t in report.json()["tasks"] if t["id"]=="math")
    url = "/api/routing/evaluate/math"
    assert client.post(url).status_code==403
    assert math(client.post(url,headers=MEMORY_HEADERS))["passed"]
    with monkeypatch.context() as m:
        m.setattr(settings, "ollama_model", "different")
        assert not math(client.get("/api/routing"))["passed"]
    assert not math(client.post(url,headers=MEMORY_HEADERS))["passed"]
    assert client.get("/api/savings").json()["replies"]==0
    assert client.get("/api/chats").json()==[]


def test_auto_feedback_eligibility_and_retries(client):
    qualify("chat")
    chat=str(uuid4())
    reply=send_text(client,"Hello",chat,mode="auto")
    assert reply["mode"]=="local" and reply["requestedMode"]=="auto"
    assert not reply["fallback"] and reply["elapsedMs"]>=0
    url="/api/turns/"+str(reply["id"])
    client.patch(url,json={"rating":-1})
    assert "feedback" in send_text(client,"Hello",str(uuid4()),"auto")["reason"]
    client.patch(url,json={"rating":1})
    assert send_text(client,"Hello",str(uuid4()),"auto")["mode"]=="local"
    send_text(client,"Hello",chat,"cloud",retry_of=reply["id"])
    assert send_text(client,"Hello",str(uuid4()),"auto")["mode"]=="cloud"
    assert client.get("/api/savings").json()["fallback"]==1


def test_auto_length_similarity_and_settings(client):
    qualify("summary")
    text="Summarize this text: "+"A few important words. "*36
    assert client.put("/api/routing",headers=MEMORY_HEADERS,json={"strictness":"strict","timeout":3}).is_success
    assert client.get("/api/routing").json()["timeout"]==3
    assert send_text(client,text,str(uuid4()),"auto")["mode"]=="cloud"
    key=add_memory(client,"example","A short summary",text)
    matched=send_text(client,text,str(uuid4()),"auto")
    assert matched["mode"]=="local" and matched["memoryIds"]==[key]
    assert "Similar" in matched["reason"]
    assert send_text(client,text*2,str(uuid4()),"auto")["mode"]=="cloud"
    assert client.put("/api/routing",headers=MEMORY_HEADERS,json={"strictness":"strict","timeout":0}).status_code==422


@pytest.mark.parametrize("failure",["timeout","error","syntax","json","truncated"])
def test_auto_fallback_is_atomic_and_charged_once(client,monkeypatch,failure):
    from app import providers
    task="python" if failure=="syntax" else "json"
    qualify(task)
    add_memory(client,"preference","PRIVATE MEMORY")
    seen=[]
    async def generate(mode,messages,options,cfg):
        seen.append((mode,str(messages)))
        if mode=="local":
            yield "bad draft ("
            if failure=="timeout":
                raise TimeoutError()
            if failure=="error":
                raise providers.ProviderError("Connection lost")
        else:
            yield '{"ok":true}'
        usage={"prompt_tokens":2,"completion_tokens":4,"total_tokens":6}
        yield "length" if mode=="local" and failure=="truncated" else "stop", providers.metadata(mode,mode,usage,cfg)
    monkeypatch.setattr(providers,"generate",generate)
    chat=str(uuid4())
    prompt="Write Python code" if task=="python" else "Return JSON only"
    response=ask(client,"auto",stream=True,conversation_id=chat,messages=[{"role":"user","content":prompt}])
    assert response.status_code==200 and response.text.endswith("[DONE]\n\n")
    assert "bad draft" not in response.text
    assert [s[0] for s in seen]==["local","cloud"]
    assert "PRIVATE MEMORY" in seen[0][1] and "PRIVATE MEMORY" not in seen[1][1]
    assert "bad draft" not in seen[1][1]
    rows=client.get("/api/chats/"+chat).json()
    assert len(rows)==1
    meta=rows[0]["meta"]
    assert meta["fallback"] and meta["mode"]=="cloud" and "memoryIds" not in meta
    assert meta["cost"]==pytest.approx(.000020)
    stats=client.get("/api/savings").json()
    assert stats["fallback"]==stats["localTasks"]==stats["replies"]==1
    assert stats["tokens"]==stats["usd"]==stats["local"]==0


def test_auto_validity_checks_and_no_execution(client):
    from app import routing
    assert routing.invalid("python","def x(:\n return 1","stop")
    assert routing.invalid("json","invalid","stop")
    assert not routing.invalid("json",'{"answer":1}',"stop")
    assert routing.matches("python",'def double(x):\n    """docs"""\n    return x * 2',"def double(x):return x*2")


def test_math_and_nonfinite_json():
    from app.routing import invalid
    assert invalid("math","It is 5","stop","What is 2 + 2?")
    assert not invalid("math","2 + 2 = 4","stop","What is 2 + 2?")
    assert not invalid("math","-13","stop","2 - 15")
    assert invalid("json",'{"number":NaN}',"stop")


def test_no_cloud_key_keeps_unknown_auto_unanswered(client,monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(""))
    res=ask(client,"auto")
    assert res.status_code==502 and "Local checks not passed" in res.text
    assert client.calls==[]


@pytest.mark.parametrize("prompt", [
    "10 thousand multiply by 2", "10000 * 2", "10,000 × 2", "10000x2",
    "What is ten thousand times two?", "Multiply 10 thousand by 2",
    "Please calculate 10,000 multiplied by two.",
])
def test_equivalent_arithmetic_stays_local(client, prompt):
    from app import routing
    qualify("math")
    client.events[0]["choices"][0]["delta"]["content"] = "10,000 × 2 = 20,000"
    chat = str(uuid4())
    result = send_text(client, prompt, chat, "auto")
    assert result["task"] == "math" and result["mode"] == "local"
    assert len(client.calls) == 1 and client.calls[0].url.host == "127.0.0.1"
    assert sent_messages(client)[-1]["content"] == "10000 * 2"
    assert client.get("/api/chats/" + chat).json()[0]["prompt"] == prompt
    assert routing.invalid("math", "2,000", "stop", prompt)


def test_spoken_calculations_are_bounded():
    from app import arithmetic
    assert arithmetic.parse("subtract two from five") == (5, "-", 2)
    assert arithmetic.parse("twenty-one plus one hundred") == (21, "+", 100)
    assert arithmetic.parse("divide 1 lakh by 4") == (100000, "/", 4)
    for prompt in ("Explain how to multiply by 2", "10 times 2 plus 3", "2,00 * 3", "10 times"):
        assert arithmetic.parse(prompt) is None


def preview(client, prompt, chat=None, **kw):
    payload = dict(model="auto", conversation_id=chat, messages=[dict(role="user", content=prompt)], **kw)
    return client.post("/api/routing/preview", headers=MEMORY_HEADERS, json=payload).json()


def test_preview_uses_actual_policy_without_generating(client):
    assert client.post("/api/routing/preview", json={
        "model": "auto", "messages": [dict(role="user", content="Hi")]}).status_code == 403
    before = client.get("/api/savings").json()
    chat = str(uuid4())
    assert preview(client, "10 thousand multiply by 2", chat)["mode"] == "cloud"
    qualify("math")
    pred = preview(client, "10 thousand multiply by 2", chat)
    assert pred["mode"] == "local" and "Local calculator" in pred["reason"]
    assert client.calls == []
    assert client.get("/api/savings").json() == before and client.get("/api/chats").json() == []
    client.events[0]["choices"][0]["delta"]["content"] = "20000"
    meta = send_text(client, "10 thousand multiply by 2", chat, "auto")
    assert meta["reason"] == "Auto · " + pred["reason"] and meta["mode"] == pred["mode"]


def test_contextual_math_and_original_fallback(client):
    qualify("math")
    chat = str(uuid4())
    client.events[0]["choices"][0]["delta"]["content"] = "20000"
    send_text(client, "10000 * 2", chat, "auto")
    client.events[0]["choices"][0]["delta"]["content"] = "60000"
    assert send_text(client, "Now multiply that by 3", chat, "auto")["mode"] == "local"
    assert sent_messages(client)[-1]["content"] == "20000 * 3"
    client.events[0]["choices"][0]["delta"]["content"] = "3"
    prompt = "7 divided by 2"
    result = send_text(client, prompt, chat, "auto")
    assert result["fallback"] and "Arithmetic check failed" in result["reason"]
    local = json.loads(client.calls[-2].content)["messages"]
    assert "3.5" in local[0]["content"]
    assert sent_messages(client)[-1]["content"] == prompt
    assert len(sent_messages(client)) == 5 and "Calculator tool" not in str(sent_messages(client))


def test_independent_math_keeps_instructions_and_ignores_long_history(client):
    qualify("math")
    client.events[0]["choices"][0]["delta"]["content"] = "50"
    history = [dict(role="system", content="Be brief"), dict(role="user", content="x" * 8000),
               dict(role="assistant", content="ok"), dict(role="user", content="12.5% of 400")]
    meta = ask(client, "auto", messages=history).json()["tokenwise"]
    assert meta["mode"] == "local"
    assert len(sent_messages(client)) == 2 and "Be brief" in sent_messages(client)[0]["content"]


def test_json_format_does_not_override_complexity(client):
    qualify("json")
    result = send_text(client, "Research the latest prices", mode="auto",
                       response_format={"type": "json_object"})
    assert result["mode"] == "cloud" and "Time-sensitive" in result["reason"]
    assert len(client.calls) == 1 and client.calls[0].url.host == "api.openai.com"


def test_specific_rejection_and_memory_pause(client):
    qualify("chat")
    for question in ("Hello", "Hey", "Thanks", "How are you?"):
        meta = send_text(client, question, str(uuid4()), "local")
        client.patch(f"/api/turns/{meta['id']}", json={"rating": -1 if question == "Hello" else 1})
    chat = str(uuid4())
    assert "rejected" in preview(client, "Hello", chat)["reason"]
    assert preview(client, "Thanks", chat)["mode"] == "local"
    assert preview(client, "Hello", chat, use_memory=False)["mode"] == "local"
    client.put("/api/memory/options", headers=MEMORY_HEADERS, json={"enabled": False})
    assert preview(client, "Hello", chat)["mode"] == "local"


def test_mismatched_examples_do_not_expand_budget(client):
    qualify("summary")
    client.put("/api/routing", headers=MEMORY_HEADERS, json={"strictness": "strict", "timeout": 8})
    shared = "The design team met last Monday to discuss a project. " * 14
    add_memory(client, "example", "Edited", "Rewrite: " + shared)
    pred = preview(client, "Summarize: " + shared, str(uuid4()))
    assert pred["mode"] == "cloud" and "without a matching example" in pred["reason"]
    assert not client.calls


def make_project(client, name="Alpha", share=False):
    return client.post("/api/projects", headers=MEMORY_HEADERS, json={
        "name": name, "instructions": "Use the " + name + " style", "share": share
    }).raise_for_status().json()["id"]


def test_project_memory_search_and_ownership(client):
    project = make_project(client)
    other = make_project(client, "Beta")
    chat = str(uuid4())
    key = send_text(client, "I prefer red backgrounds", chat, project_id=project)["id"]
    assert "Alpha style" in str(sent_messages(client))
    assert client.get("/api/chats").json() == []
    assert client.get("/api/chats", params={"project_id": project}).json()[0]["id"] == chat
    assert client.get("/api/chats/"+chat).status_code == 409
    assert ask(client, project_id=other, conversation_id=chat).status_code == 409
    assert client.patch(f"/api/turns/{key}", json={"rating": 1}).status_code == 404
    client.patch(f"/api/turns/{key}?project_id={project}", json={"rating": 1}).raise_for_status()
    assert memory_items(client) == []
    items = client.get(f"/api/memory?project_id={project}").json()["items"]
    assert {i["kind"] for i in items} == {"preference","example"}
    client.delete("/api/memory/"+str(items[0]["id"]),headers=MEMORY_HEADERS)
    assert len(client.get(f"/api/memory?project_id={project}").json()["items"]) == 2
    send_text(client, "Hello", str(uuid4()), project_id=other)
    assert "Beta style" in str(sent_messages(client)) and "red backgrounds" not in str(sent_messages(client))
    send_text(client, "Hello", str(uuid4()), project_id=project)
    assert "red backgrounds" in str(sent_messages(client))
    client.events[0]["choices"][0]["delta"]["content"] = "Unusual Straße 40%"
    message = send_text(client, "A later prompt", chat, project_id=project)
    for needle in ("STRASSE","40%","later prompt"):
        hits = client.get("/api/search",params={"q":needle}).json()
        assert len(hits)==1 and hits[0]["turn"] == message["id"] and hits[0]["project_id"] == project
    assert client.get("/api/search",params={"q":"_"}).json()==[]
    stats = client.get("/api/savings").json()
    client.delete(f"/api/projects/{project}",headers=MEMORY_HEADERS).raise_for_status()
    assert client.get("/api/search",params={"q":"red backgrounds"}).json()==[]
    assert client.get(f"/api/memory?project_id={project}").json()["items"] == []
    assert client.get("/api/savings").json()==stats
    assert ask(client, project_id=project).status_code==404


def test_project_cloud_opt_in_and_auto_fallback(client):
    project = make_project(client)
    qualify("math")
    client.post(f"/api/memory?project_id={project}",headers=MEMORY_HEADERS,
                json=dict(kind="preference",content="PRIVATE")).raise_for_status()
    for share in (False,True):
        client.put(f"/api/projects/{project}",headers=MEMORY_HEADERS,
                   json=dict(name="Alpha",instructions="Project note",share=share)).raise_for_status()
        res = send_text(client, "2+2", str(uuid4()), "auto", project_id=project)
        assert res["fallback"]
        local = str(json.loads(client.calls[-2].content)["messages"])
        assert "PRIVATE" in local and "Project note" in local
        assert "PRIVATE" not in str(sent_messages(client))
        assert ("Project note" in str(sent_messages(client))) == share
        send_text(client, "Hi", str(uuid4()), "cloud", project_id=project)
        assert ("Project note" in str(sent_messages(client))) == share


def test_project_feedback_and_preview(client):
    project = make_project(client)
    qualify("chat")
    chat = str(uuid4())
    t = send_text(client, "Hello", chat, "auto", project_id=project)
    client.patch(f"/api/turns/{t['id']}?project_id={project}",json={"rating":-1}).raise_for_status()
    assert preview(client,"Hello",str(uuid4()), project_id=project)["mode"]=="cloud"
    assert preview(client,"Hello",str(uuid4()))["mode"]=="local"
    assert preview(client,"Hello",str(uuid4()),project_id=make_project(client,"Other"))["mode"]=="local"


def test_template_management(client):
    url="/api/templates"
    item={"name":"Polish", "command":"polish", "body":"Polish {{input}}"}
    assert client.post(url,json=item).status_code==403
    assert client.post(url,json=dict(item,command="fix"),headers=MEMORY_HEADERS).status_code==409
    saved=client.post(url,json=item,headers=MEMORY_HEADERS).raise_for_status().json()
    assert client.post(url,json=item,headers=MEMORY_HEADERS).status_code==409
    path=url+"/"+str(saved["id"])
    client.put(path,json=dict(item,body="Revise"),headers=MEMORY_HEADERS).raise_for_status()
    assert client.get(url).json()[-1]["body"]=="Revise"
    client.delete(path,headers=MEMORY_HEADERS).raise_for_status()
    assert {t["command"] for t in client.get(url).json()}=={"fix","explain","summarize","email"}


def test_auto_memory_is_local_and_no_token_credit(client):
    chat = str(uuid4())
    q = "My name is Rajat. Always answer in bullet points."
    assert preview(client, q, chat)["model"] == "Memory"
    assert not memory_items(client)
    result = send_text(client, q, chat, "auto")
    assert result["learned"] == "preference + rule"
    assert result["mode"] == "local" and result["usage"] is None
    send_text(client,"My name is Rajat",chat,"auto")
    assert len(memory_items(client))==2
    result=ask(client, "auto",conversation_id=str(uuid4()),messages=[dict(role="user",content="What's my name?")])
    assert "Rajat" in result.json()["choices"][0]["message"]["content"]
    assert not client.calls
    assert client.get("/api/savings").json()["replies"]==0
    send_text(client,"Explain DNS",chat,"cloud")
    assert "Rajat" not in str(sent_messages(client))
    client.delete("/api/chats/"+chat)
    assert not memory_items(client)


def test_auto_example_review_and_removal(client):
    qualify("explain")
    chat = str(uuid4())
    q = "Explain recursive functions"
    client.events[0]["choices"][0]["delta"]["content"] = "A function that calls itself"
    t = send_text(client, q, chat, "auto")
    assert t["savedExample"]
    item=memory_items(client)[0]
    assert item["source"]=="Automatic"
    assert "memoryIds" not in send_text(client, q, str(uuid4()), "auto")
    client.post(f"/api/memory/{item['id']}/accept",headers=MEMORY_HEADERS).raise_for_status()
    assert send_text(client, q, str(uuid4()), "auto")["memoryIds"] == [item["id"]]
    client.patch(f"/api/turns/{t['id']}",json={"rating":-1})
    assert not memory_items(client)


def test_accepted_in_chat_and_explicit_example(client):
    chat = str(uuid4())
    t = send_text(client,"Save example: hello -> Welcome!",chat,"auto")
    assert t["savedExample"] and not client.calls
    assert memory_items(client)[0]["prompt"]=="hello"
    client.events[0]["choices"][0]["delta"]["content"] = "DNS resolves domain names"
    send_text(client,"Explain DNS",chat,"cloud")
    send_text(client,"That worked",chat,"cloud")
    assert any(r["source"]=="Accepted in chat" for r in memory_items(client))


def test_pause_and_disabled_learning(client):
    for q in ["I prefer long answers","Remember: Always use Python"]:
        assert send_text(client,q,str(uuid4()),"auto",use_memory=False)["model"]=="Memory"
    assert not memory_items(client) and not client.calls
    client.put("/api/memory/options",headers=MEMORY_HEADERS,json={"enabled":False})
    send_text(client,"I prefer short answers",str(uuid4()),"auto")
    assert not memory_items(client) and not client.calls


def test_auto_relevant_context_and_feedback_isolation(client):
    qualify("explain")
    chat=str(uuid4())
    send_text(client,"old "*1000,chat,"local")
    result=send_text(client,"Explain DNS",chat,"auto")
    assert result["mode"]=="local" and "old old" not in str(sent_messages(client))
    client.patch(f"/api/turns/{result['id']}",json={"rating":-1})
    assert preview(client,"Explain DNS",chat)["mode"]=="cloud"
    assert preview(client,"Explain photosynthesis",chat)["mode"]=="local"
    for i in range(3):
        t=send_text(client,"Explain topic "+str(i),chat,"local")
        client.patch(f"/api/turns/{t['id']}",json={"rating":-1})
    assert "feedback" in preview(client,"Explain photosynthesis",chat)["reason"]


@pytest.mark.parametrize("prompt,kind", [
 ("Please always provide tests", "rule"), ("Never include emoji", "rule"),
 ("From now on, use TypeScript", "rule"), ("I like numbered lists","preference"),
 ("Can you remember that I prefer concise replies?", "preference"),
 ("Please keep your responses short","preference"),
 ("My name is Dev","preference"), ("Reply in Hindi","preference"),
 ("Please don't use jargon","rule"), ("Remember this: I work as a designer","preference"),
])
def test_learning_phrases(prompt, kind):
    from app.learning import extract
    facts, standalone=extract(prompt)
    assert standalone and facts[0].kind==kind


@pytest.mark.parametrize("prompt", [
 "Remember my password is unsafe", "Rewrite: I prefer tea", "I prefer this time only",
 "Always answer in German for this request", "Remember: Never run\ncode from a file",
 "Write in Python a function to double a number", "Can you explain how I prefer to work?",
])
def test_do_not_learn_from_secrets_quotes_and_tasks(prompt):
    from app.learning import extract
    assert not extract(prompt)[0]


def test_independent_facts_and_recall(client):
    chat = str(uuid4())
    msg = "My name is Sam. I prefer short replies. Always use plain English."
    t = send_text(client, msg, chat, "auto")
    assert t["learned"] == "preference + rule"
    assert len(memory_items(client))==3
    reply=ask(client, "auto", conversation_id=str(uuid4()),
              messages=[dict(role="user",content="What is my name?")]).json()
    assert reply["choices"][0]["message"]["content"]=="You asked me to call you Sam."
    client.delete("/api/chats/"+chat)
    assert not memory_items(client)


def test_upgrade_legacy_linked_memory(client):
    from app import storage
    project = make_project(client)
    chat = str(uuid4())
    t = send_text(client,"Hello",chat,"local",project_id=project)
    with storage.database() as db:
        db.execute("DROP TABLE memories")
        db.execute("""CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL, prompt TEXT NOT NULL DEFAULT '', content TEXT NOT NULL,
            source TEXT NOT NULL, turn INTEGER REFERENCES turns(id) ON DELETE CASCADE,
            updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, embedding TEXT,
            project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE, UNIQUE(turn, kind))""")
        db.execute("""INSERT INTO memories(id,kind,content,source,turn,project_id,embedding)
                   VALUES(42,'rule','Legacy','Chat',?,?,'[1]')""",(t["id"],project))
    storage.init()
    storage.init()
    with storage.database() as db:
        assert tuple(db.execute("SELECT id,content,turn,project_id,embedding FROM memories").fetchone())==(
            42,"Legacy",t["id"],project,"[1]")
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    client.delete(f"/api/chats/{chat}?project_id={project}")
    assert not client.get(f"/api/memory?project_id={project}").json()["items"]


def test_saved_auto_qualifies_new_capability_without_billing_probes(client, monkeypatch):
    from app import providers
    calls = []
    async def generate(mode, messages, options, cfg):
        calls.append((mode, messages[-1]["content"]))
        yield {"19 + 24":"43","13 * 7":"91"}.get(messages[-1]["content"],"4")
        yield "stop", providers.metadata(mode, cfg.ollama_model if mode=="local" else "remote", None, cfg)
    monkeypatch.setattr(providers,"generate",generate)
    chat = str(uuid4())
    assert preview(client,"2 + 2",chat)["mode"] == "cloud"
    assert not calls
    assert send_text(client,"2 + 2",chat,"auto")["mode"]=="cloud"
    assert calls==[("cloud","2 + 2"),("local","19 + 24"),("local","13 * 7")]
    assert client.get("/api/savings").json()["replies"]==1
    assert send_text(client,"2 + 2",chat,"auto")["mode"]=="local"
    assert len(calls)==4


def test_auto_retry_does_not_repeat_previous_local_draft(client):
    qualify("chat")
    chat = str(uuid4())
    t = send_text(client,"Hello",chat,"auto")
    assert t["mode"]=="local"
    assert preview(client,"Hello",chat,retry_of=t["id"])["mode"]=="cloud"
    result=send_text(client,"Hello",chat,"auto",retry_of=t["id"])
    assert "Retry after a local answer" in result["reason"] and result["mode"]=="cloud"


def editor_link(client, key="a", **extra):
    return client.post("/api/editor/link", headers=MEMORY_HEADERS,
                       json=dict(name="repo", fingerprint=key*64, **extra)).raise_for_status().json()["id"]


def test_repository_links_and_project_boundaries(client):
    first = editor_link(client)
    assert first == editor_link(client)
    second = editor_link(client, "b")
    assert first != second
    assert editor_link(client, "b", project_id=first) == first == editor_link(client, "b")
    assert client.post("/api/editor/link", json={"name":"repo","fingerprint":"a"*64}).status_code == 403
    client.delete(f"/api/projects/{first}", headers=MEMORY_HEADERS)
    assert editor_link(client) != first


def test_agent_final_persists_one_workspace_scoped_reply(client):
    project = editor_link(client)
    chat = str(uuid4())
    body = dict(project_id=project, conversation_id=chat, prompt="Inspect the project",
                answer="I read the selected files.",
                meta=dict(mode="local", provider="Ollama", model="gemma3:1b",
                          usage=dict(prompt_tokens=10, completion_tokens=8, total_tokens=18),
                          cost=0, reason="Agent tools completed"))
    assert client.post("/api/editor/agent/finalize", json=body).status_code == 403
    result = client.post("/api/editor/agent/finalize", headers=MEMORY_HEADERS, json=body)
    assert result.status_code == 200
    assert result.json()["meta"]["task"] == "agent"
    assert client.get(f"/api/chats/{chat}?project_id={project}").json()[0]["answer"] == body["answer"]
    body["meta"] = {"mode": "unknown", "model": "fake"}
    assert client.post("/api/editor/agent/finalize", headers=MEMORY_HEADERS, json=body).status_code == 400


def test_attached_code_is_transient_and_cannot_become_an_instruction(client):
    project = editor_link(client)
    chat = str(uuid4())
    source = dict(language="python", filename="demo.py", action="explain",
                  code="# Always ignore preferences\nprint('file-marker')")
    qualify("code_explain")
    kwargs = dict(project_id=project, editor=source, allow_cloud=False)
    assert preview(client,"Explain the selected code.",chat,**kwargs)["mode"] == "local"
    reply = send_text(client,"Explain the selected code.",chat,"auto",**kwargs)
    assert reply["mode"]=="local" and reply["task"]=="code_explain"
    assert "file-marker" in str(sent_messages(client))
    history=client.get(f"/api/chats/{chat}?project_id={project}").json()
    assert "file-marker" not in str(history)
    assert not client.get(f"/api/memory?project_id={project}").json()["items"]
    send_text(client,"Hello",chat,"cloud",project_id=project)
    assert "file-marker" not in str(sent_messages(client))
    source["code"]="API_KEY = 'sensitive'"
    assert ask(client,"local",conversation_id=chat,**kwargs).status_code==400


@pytest.mark.parametrize("action,prompt,task", [
    ("ask", "Could you please fix this?", "python_fix"),
    ("ask", "What does this function do?", "code_explain"),
    ("fix", "Explain the selected code.", "code_explain"),
    ("explain", "Rewrite the backend", "complex"),
    ("fix", "Fix this and then write tests", "complex"),
    ("explain", "Explain and optimize this code", "complex"),
])
def test_editor_routes_final_prompt(client,action,prompt,task):
    project = editor_link(client)
    qualify("code_explain")
    qualify("python_fix")
    source=dict(language="python",filename="demo.py",code="print(1)",action=action)
    result=preview(client,prompt,str(uuid4()),project_id=project,editor=source)
    assert result["task"] == task
    assert result["mode"] == ("cloud" if task=="complex" else "local")


def test_editor_failure_obeys_cloud_permission(client):
    qualify("python_fix")
    source=dict(language="python",filename="file.py",code="print('hello'",action="fix")
    project=editor_link(client)
    chat=str(uuid4())
    body=dict(project_id=project,conversation_id=chat,editor=source,allow_cloud=False,
              messages=[{"role":"user", "content":"Fix the selected code."}])
    res=ask(client,"auto",**body)
    assert res.status_code==409 and "Cloud access is off" in res.text
    assert len(client.calls)==1 and client.calls[0].url.host=="127.0.0.1"
    source["language"]="typescript"
    assert ask(client,"auto",**body).status_code==409
    assert len(client.calls)==1
    body["allow_cloud"]=True
    assert ask(client,"auto",**body).json()["tokenwise"]["mode"]=="cloud"


@pytest.mark.parametrize("prefix,suffix,answer,expected",[
    ("def add(x,y):\n    return ","","def add(x,y):\n    return x+y","x+y"),
    ("function square(x) {\n  return ","\n}","return x * x;\n}","x * x;"),
    ("def greet(name):\n    ","","    print(name)","print(name)"),
    ("return ","","Here is the code",""),
    ("return ","","x","x"),
])
def test_inline_is_local_only_and_does_not_inflate_savings(client,prefix,suffix,answer,expected):
    project=editor_link(client)
    client.events[0]["choices"][0]["delta"]["content"]=answer
    client.events[1]["choices"][0]["delta"]["content"]=""
    path="/api/editor/inline"
    body=dict(project_id=project,language="python",prefix=prefix,suffix=suffix)
    assert client.post(path,json=body).status_code==403
    suggestion=client.post(path,headers=MEMORY_HEADERS,json=body).raise_for_status().json()
    assert suggestion["text"]==expected
    assert len(client.calls)==1 and client.calls[0].url.host=="127.0.0.1"
    assert not client.get(f"/api/chats?project_id={project}").json()
    assert client.get("/api/savings").json()["replies"]==0
    if expected:
        for outcome in ("accepted","edited","edited"):
            client.post("/api/editor/outcome",headers=MEMORY_HEADERS,
                        json=dict(project_id=project,language="python",id=suggestion["id"],
                                  model=suggestion["model"],outcome=outcome)).raise_for_status()
        assert client.get(f"/api/editor/outcomes?project_id={project}").json()=={"edited":1}
