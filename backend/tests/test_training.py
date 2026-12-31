import asyncio
import time
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import gemma, providers, storage, training
from app.config import settings
from app.main import app


def test_blockwise_full_softmax_and_lora_gradients():
    rng = np.random.default_rng(12)
    rand = lambda *shape: rng.normal(size=shape).astype("f")
    head = rand(13, 5)
    f = gemma.Features(
        rand(4, 7),
        rand(4, 5),
        rand(4, 5),
        rand(5),
        rand(5),
        np.array([2, 9, 10, 5]),
        np.array([True, True, True, False]),
    )
    a, b = rand(7, 2), rand(2, 5)
    blocks = [(0, head[:5]), (5, head[5:])]
    loss, pred, grads = gemma.evaluate(f, a, b, blocks)

    def reference():
        residual = f.residual + gemma.rms(f.down + f.inputs @ a @ b, f.post)
        logits = gemma.rms(residual, f.output) @ head.T
        return np.logaddexp.reduce(logits, axis=1) - logits[np.arange(4), f.labels], logits.argmax(
            axis=1
        )

    true, expected = reference()
    np.testing.assert_allclose(loss, true, atol=2e-6)
    np.testing.assert_array_equal(pred, expected)
    for param, grad in zip((a, b), grads):
        idx = np.unravel_index(np.argmax(abs(grad)), grad.shape)
        old = param[idx]
        param[idx] = old + 0.001
        plus = reference()[0][f.train].mean()
        param[idx] = old - 0.001
        minus = reference()[0][f.train].mean()
        param[idx] = old
        assert grad[idx] == pytest.approx((plus - minus) / 0.002, abs=0.001)
    f.labels[-1] = 4
    for old, new in zip(grads, gemma.evaluate(f, a, b, blocks)[2]):
        np.testing.assert_array_equal(old, new)


def test_optimizer_learns_real_weights_and_keeps_best():
    rng = np.random.default_rng(7)
    f = gemma.Features(
        rng.normal(size=(5, 8)).astype("f"),
        np.eye(5, dtype="f"),
        np.zeros((5, 5), "f"),
        np.ones(5, "f"),
        np.ones(5, "f"),
        np.array([1, 2, 3, 4, 0]),
        np.ones(5, bool),
    )
    blocks = lambda: [(0, np.eye(5, dtype="f"))]
    losses = []
    checkpoint = gemma.optimize(f, blocks, 8, lambda i, best, l, h: losses.append(float(l.mean())))
    assert checkpoint and min(losses) < losses[0]
    import io

    with np.load(io.BytesIO(checkpoint), allow_pickle=False) as weights:
        restored = gemma.evaluate(f, weights["a"], weights["b"], blocks())[0]
        assert restored.mean() == pytest.approx(min(losses))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database", tmp_path / "db.sqlite3")
    monkeypatch.setattr(settings, "ollama_model", "original")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(training, "base_file", lambda: ("model", "a" * 64))

    async def fake_worker(run, data, folder):
        if data["mode"] == "train":
            (folder / "weights.npz").write_bytes(b"checkpoint")

    async def fake_deploy(run, path, tag):
        assert tag.startswith("tokenwise-ft-")

    async def fake_chat(mode, messages, options, cfg):
        yield "Example answer"
        yield "stop", providers.metadata(mode, cfg.ollama_model, None, cfg)

    async def no_cleanup():
        pass

    monkeypatch.setattr(training, "cleanup", no_cleanup)
    monkeypatch.setattr(training, "worker", fake_worker)
    monkeypatch.setattr(training, "deploy", fake_deploy)
    monkeypatch.setattr(providers, "generate", fake_chat)
    with TestClient(app, headers={"X-TokenWise": "1"}) as client:
        yield client


def report(client, scope=""):
    for _ in range(100):
        result = client.get("/api/training" + scope).raise_for_status().json()
        if not result["busy"]:
            return result
        time.sleep(0.01)
    raise AssertionError("Worker did not finish")


def create(client, n=1, scope=""):
    for i in range(n):
        client.post(
            "/api/memory" + scope, json=dict(kind="example", prompt=f"Prompt {i}", content="Target")
        ).raise_for_status()
    return report(client, scope)["examples"]


def test_project_deployment_lifecycle(client):
    pid = client.post("/api/projects", json={"name": "Training"}).json()["id"]
    scope = f"?project_id={pid}"
    examples = create(client, 5, scope)
    body = {"examples": examples, "epochs": 4}
    assert client.post("/api/training/runs", json=body).status_code == 409
    assert client.post("/api/training/runs" + scope, json=body).status_code == 202
    run = report(client, scope)["runs"][0]
    assert run["bytes"] and len([s for s in run["sources"] if s["split"] == "validation"]) == 1
    url = "/api/training/runs/" + str(run["id"])
    assert client.post(url + "/activate").status_code == 404
    assert client.post(url + "/activate" + scope).status_code == 202
    tag = report(client, scope)["runs"][0]["tag"]
    prompt = {"model": "local", "messages": [{"role": "user", "content": "test"}]}

    def answer(**extra):
        return client.post("/v1/chat/completions", json={**prompt, **extra}).json()["tokenwise"]

    assert answer()["model"] == "original"
    assert answer(project_id=pid)["model"] == tag
    assert client.put("/api/config", json={"local": tag}).status_code == 400
    assert not client.post("/api/training/deactivate" + scope).json()
    assert answer(project_id=pid)["model"] == "original"
    assert client.delete(url).status_code == 404
    client.delete("/api/projects/" + str(pid)).raise_for_status()
    assert client.get("/api/training" + scope).status_code == 404
    with storage.database() as db:
        assert not db.execute("SELECT * FROM training_runs").fetchall()
        assert db.execute("SELECT tag FROM training_cleanup").fetchone()[0] == tag


def test_provenance_review_and_forgetting(client):
    chat = str(uuid4())
    turn = client.post(
        "/v1/chat/completions",
        json={
            "conversation_id": chat,
            "model": "local",
            "messages": [{"role": "user", "content": "Explain apples"}],
        },
    ).json()["tokenwise"]["id"]
    item = report(client)["examples"][0]
    assert item["reason"] and item["chat"] == chat and item["model"] == "original"
    assert client.post("/api/training/runs", json={"examples": [item]}).status_code == 409
    client.post(f"/api/memory/{item['id']}/accept").raise_for_status()
    accepted = report(client)["examples"][0]
    assert not accepted["reason"]
    assert client.post("/api/training/runs", json={"examples": [item]}).status_code == 409
    client.post("/api/training/runs", json={"examples": [accepted]}).raise_for_status()
    run = report(client)["runs"][0]
    assert run["sources"][0]["turn"] == turn
    client.delete("/api/chats/" + chat).raise_for_status()
    assert not report(client)["runs"]


def test_unsafe_duplicate_and_changed_examples(client):
    item = create(client)[0]
    assert client.post("/api/training/runs", json={"examples": [item, item]}).status_code == 400
    client.post("/api/training/runs", json={"examples": [item]}).raise_for_status()
    assert report(client)["runs"]
    client.put(
        f"/api/memory/{item['id']}", json=dict(kind="example", prompt="Example", content="API key here")
    ).raise_for_status()
    result = report(client)
    assert result["runs"] == [] and not result["examples"][0]["content"]
    assert client.post("/api/training/runs", json={"examples": result["examples"]}).status_code == 409
    assert (
        client.post(
            "/api/training/runs", headers={"X-TokenWise": "0"}, json={"examples": [item]}
        ).status_code
        == 403
    )


def test_exclusive_job_and_cancellation(client, monkeypatch):
    async def slow(*args):
        await asyncio.sleep(300)

    monkeypatch.setattr(training, "worker", slow)
    body = {"examples": create(client)}
    run = client.post("/api/training/runs", json=body).json()["id"]
    assert client.post("/api/training/runs", json=body).status_code == 409
    client.post(f"/api/training/runs/{run}/cancel").raise_for_status()
    row = report(client)["runs"][0]
    assert row["status"] == "cancelled" and not row["bytes"]


def test_overfit_keeps_base_when_validation_worsens():
    # Opposing labels at exactly the same hidden state. A training gain hurts validation.
    f = gemma.Features(
        np.ones((2, 4), "f"),
        np.ones((2, 2), "f"),
        np.zeros((2, 2), "f"),
        np.ones(2, "f"),
        np.ones(2, "f"),
        np.array([0, 1]),
        np.array([True, False]),
    )
    metrics = []
    checkpoint = gemma.optimize(
        f, lambda: [(0, np.eye(2, dtype="f"))], 4, lambda epoch, best, loss, hits: metrics.append(loss)
    )
    assert metrics[-1][0] < metrics[0][0] and metrics[-1][1] > metrics[0][1]
    assert checkpoint is None


def test_comparison_is_stateless_and_local(client, monkeypatch):
    import httpx

    calls = []

    def respond(request):
        import json

        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content)
        assert body["messages"] == [{"role": "user", "content": "Test only"}]
        calls.append(body["model"])
        return httpx.Response(200, json={"message": {"content": "test reply"}, "done_reason": "stop"})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond), **kw)
    )
    client.post("/api/training/runs", json={"examples": create(client)}).raise_for_status()
    run = report(client)["runs"][0]
    url = f"/api/training/runs/{run['id']}"
    body = {"prompt": "Test only"}
    assert client.post(url + "/compare", json=body).status_code == 409
    client.post(url + "/activate").raise_for_status()
    tag = report(client)["runs"][0]["tag"]
    assert client.post(url + "/compare", json=body).json()["trained"]["text"] == "test reply"
    assert calls == ["gemma3:1b", tag]
    assert client.get("/api/savings").json()["replies"] == 0
    assert not client.get("/api/chats").json()


def test_explicit_example_can_train_without_including_memory_acknowledgement(client):
    client.post(
        "/v1/chat/completions",
        json={
            "model": "auto",
            "conversation_id": str(uuid4()),
            "messages": [{"role": "user", "content": "Save example: hello -> Welcome!"}],
        },
    ).raise_for_status()
    item = report(client)["examples"][0]
    assert item["content"] == "Welcome!" and not item["reason"] and not item["provider"]
