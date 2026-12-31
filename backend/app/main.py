import asyncio
import json
import time
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import providers, storage, connections, ollama, savings, memory, library, routing, workspace, ide_install
from .config import ROOT, settings, Provider
from .intent import Intent, recognize
from . import coach, learning, planner, training, editor as ide


@asynccontextmanager
async def lifespan(app):
    storage.init()
    maintenance = asyncio.create_task(training.maintenance())
    app.state.shadow = asyncio.Queue(maxsize=4)
    shadow = asyncio.create_task(coach.consume(app.state.shadow))
    try:
        yield
    finally:
        maintenance.cancel()
        shadow.cancel()
        await asyncio.gather(maintenance, shadow, return_exceptions=True)
        del app.state.shadow
        await training.shutdown()
        await ollama.shutdown()


app = FastAPI(title="TokenWise", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])


class Message(BaseModel):
    role: Literal["user", "system", "assistant", "developer"]
    content: str


class Completion(BaseModel):
    model: Literal["local", "cloud", "auto"]
    messages: list[Message] = Field(min_length=1)
    stream: bool = False
    stream_options: dict | None = None
    response_format: dict | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    conversation_id: UUID | None = None
    project_id: int | None = Field(None, ge=1)
    retry_of: int | None = None
    expected_provider: Provider | None = None
    use_memory: bool | None = None
    editor: ide.Source | None = None
    allow_cloud: bool = True


class Revision(BaseModel):
    rating: Literal[-1, 0, 1] | None = None
    answer: str | None = Field(None, min_length=1)


@app.middleware("http")
async def protect_ui(request, call_next):
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def guard(request: Request):
    if request.method != "GET" and request.headers.get("x-tokenwise") != "1":
        raise HTTPException(403, "Use the TokenWise interface for setup.")


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Never echo credentials from a malformed settings request.
    return JSONResponse({"detail": "Invalid request. Check model names and values."}, 422)


app.include_router(ide.router, dependencies=[Depends(guard)])
app.include_router(workspace.router, dependencies=[Depends(guard)])
app.include_router(connections.router, dependencies=[Depends(guard)])
app.include_router(ide_install.router, dependencies=[Depends(guard)])
app.include_router(ollama.router, dependencies=[Depends(guard)])
app.include_router(library.router)
app.include_router(routing.router, dependencies=[Depends(guard)])
app.include_router(memory.router, dependencies=[Depends(guard)])
app.include_router(training.router, dependencies=[Depends(guard)])
app.include_router(coach.router, dependencies=[Depends(guard)])
app.get("/api/savings")(savings.stats)


@app.get("/api/chats")
def chats(project_id: int | None = None):
    return storage.chats(project_id)


@app.get("/api/chats/{chat}")
def history(chat: UUID, project_id: int | None = None):
    return storage.history(chat, project_id)


@app.delete("/api/chats/{chat}")
def remove(chat: UUID, project_id: int | None = None):
    storage.delete(chat, project_id)


@app.patch("/api/turns/{turn}")
def revise(turn: int, body: Revision, project_id: int | None = None):
    return storage.revise(turn, body.answer, body.rating, project_id)


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [dict(id=mode, object="model", created=0,
                                             owned_by="tokenwise") for mode in ("local", "cloud", "auto")]}


def context(body):
    messages = [msg.model_dump() for msg in body.messages]
    if not body.conversation_id:
        return messages
    if len(messages) != 1 or messages[0]["role"] != "user":
        raise HTTPException(400, "A saved chat needs one new user message.")
    previous = []
    for row in storage.context_rows(body.conversation_id, body.project_id):
        if row["id"] == body.retry_of:
            break
        if row["task"] == "memory":
            continue
        previous.extend([dict(role="user", content=row["prompt"]),
                         dict(role="assistant", content=row["answer"])])
    else:
        if body.retry_of is not None:
            raise HTTPException(400, "Unknown retry target.")
    return previous + messages


def error(message):
    return {"error": {"message": str(message), "type": "provider_error"}}


def inspect_request(body, messages):
    structured = bool(body.response_format and body.response_format.get("type") == "json_object")
    intent = recognize(messages[-1]["content"], messages[:-1], structured)
    use_memory = body.use_memory if body.use_memory is not None else bool(body.conversation_id)
    with storage.database() as db:
        scope = workspace.project(db, body.project_id)
        use_memory = use_memory and memory.enabled(db)
    facts, standalone = [], False
    if body.editor:
        if not body.project_id or not body.conversation_id:
            raise HTTPException(400, "Use a project conversation for editor context.")
        intent = ide.classify(body.editor, messages[-1]["content"])
        if structured:
            intent = Intent("complex", "Structured editor request")
    elif body.conversation_id and not body.retry_of:
        prompt = messages[-1]["content"]
        facts, standalone = learning.extract(prompt)
        if body.model == "auto" and not structured:
            if standalone or learning.RECALL.fullmatch(prompt.strip()):
                intent = Intent("memory")
            elif learning.SECRET.search(prompt) and prompt.lower().startswith(("remember ", "remember:", "save ")):
                raise HTTPException(400, "Remove sensitive information before saving to memory.")
    return intent, structured, use_memory, scope, facts


@app.post("/api/routing/preview", dependencies=[Depends(guard)])
async def preview(body: Completion):
    if body.model != "auto":
        raise HTTPException(400, "Preview is available for Auto mode.")
    cfg = settings.model_copy()
    messages = context(body)
    intent, _, use_memory, scope, _ = inspect_request(body, messages)
    messages = ide.attach(messages, body.editor)
    route = await planner.plan(intent, workspace.instructions(messages, scope), body, cfg, use_memory)
    profile = cfg.profile()
    model = "Memory" if route.action else cfg.ollama_model if route.local else profile["model"]
    return dict(task=intent.task, reason=route.reason, mode="local" if route.local else "cloud",
                model=model, available=bool(route.local or (profile["api_key"].get_secret_value() and model)))


@app.post("/v1/chat/completions")
async def complete(body: Completion, request: Request, background: BackgroundTasks):
    started = time.monotonic()
    messages = context(body)
    options = body.model_dump(include={"temperature", "max_tokens"}, exclude_none=True)
    common = dict(id="chatcmpl-" + uuid4().hex, created=int(time.time()), model=body.model)
    cfg = settings.model_copy()
    if body.model in ("auto","cloud") and body.expected_provider and body.expected_provider != cfg.cloud_provider:
        return JSONResponse(error("Cloud provider changed. Reload before sending."), status_code=409)
    intent, structured, use_memory, scope, facts = inspect_request(body, messages)
    auto = body.model == "auto"
    target = body.model
    trained = training.active_model(body.project_id) if target == "local" else None
    if trained:
        cfg.ollama_model = trained["tag"]
    task = intent.task
    if structured and cfg.cloud_provider != "anthropic":
        options["response_format"] = {"type":"json_object"}
    used, reason, fallback, validated = [], "", False, None
    original = ide.attach(messages, body.editor)
    if auto:
        route = await planner.plan(intent, workspace.instructions(original, scope), body, cfg, use_memory)
        if route.evaluate:
            background.add_task(routing.qualify, task, cfg, automatic=True)
        local, reason, used, seconds = route.messages, route.reason, route.used, route.timeout
        target = "cloud"
        if route.action:
            target = "local"
            with storage.database() as db:
                confirmation = learning.memory_reply(db, original[-1]["content"], body.project_id, use_memory)
            meta = dict(mode="local", provider="TokenWise", model="Memory", usage=None, cost=0)
            validated = ([confirmation], "stop", meta)
        elif local is not None:
            attempt = None
            try:
                local_options = routing.local_options(task, options)
                parts, finish, attempt = await routing.collect(local, local_options, cfg, seconds)
                parts = routing.clean(task, parts)
                check_prompt = "json object" if structured else local[-1]["content"]
                problem = routing.invalid(task, "".join(parts), finish, check_prompt,
                                          calculation=intent.calculation)
                if not problem:
                    validated = (parts, finish, attempt)
                    target = "local"
            except TimeoutError:
                problem = f"Local time limit ({seconds}s)"
            except providers.ProviderError as exc:
                problem = str(exc)
            if problem:
                fallback = True
                used = []
                reason = f"{routing.LABELS[task]} · {problem} · Cloud fallback"
                with storage.database() as db:
                    savings.record(db, body.model_copy(update={"model":"local"}),
                                   common["id"]+"-draft", cfg, "fallback", attempt)
        if target == "cloud" and await request.is_disconnected():
            return JSONResponse(error("Request stopped."), status_code=499)
    elif target == "local":
        messages = workspace.instructions(original, scope)
        if use_memory:
            messages, used = await memory.personalize(messages, body.conversation_id, project_id=body.project_id)
    if target == "cloud":
        if not body.allow_cloud:
            return JSONResponse(error(f"{reason}. Cloud access is off for this request. Choose Local or configure cloud in TokenWise."), status_code=409)
        messages = workspace.instructions(original, scope, cloud=True)

    async def replay(result):
        parts, finish, meta = result
        for part in parts:
            yield part
        yield finish, meta

    resolved = body.model_copy(update={"model":target})
    chunks = replay(validated) if validated else providers.generate(target, messages, options, cfg)

    def log(status, meta=None, answer=None, finish=None):
        with storage.database() as db:
            if meta is not None:
                meta.update(task=task, requestedMode=body.model, fallback=fallback,
                            elapsedMs=round((time.monotonic()-started)*1000))
                if body.editor:
                    meta["editorAction"] = ide.requested_action(body.messages[-1].content)
                if auto:
                    meta["reason"] = "Auto · " + reason
                if trained:
                    meta.update(trainingRun=trained["id"], reason=f"Local · Training run #{trained['id']}")
            if meta is not None and used:
                meta["memoryIds"] = used
            if answer is not None and body.conversation_id:
                meta["id"] = storage.save(db, body.conversation_id, body.messages[-1].content,
                                          answer, meta, body.project_id)
                if body.retry_of:
                    memory.forget_example(db, body.retry_of)
                elif use_memory and finish == "stop" and not body.editor:
                    learned = memory.capture(db, meta["id"], original[-1]["content"], answer,
                                             task, body.project_id, facts,
                                             verified=auto and task == "math" and target == "local")
                    if "example" in learned:
                        meta["savedExample"] = True
                    elif learned:
                        meta["learned"] = " + ".join(learned)
                if target == "cloud" and use_memory and finish == "stop" and not body.editor:
                    coach.record(db, request.app.state.shadow, meta, messages, answer, intent, cfg, structured)
            if task == "memory":
                return
            savings.record(db, resolved, common["id"], cfg, status, meta)

    try:
        first = await anext(chunks)
        if not isinstance(first, str):
            raise providers.ProviderError("Model returned an empty answer.")
    except asyncio.CancelledError:
        log("cancelled")
        raise
    except providers.ProviderError as exc:
        log("error")
        return JSONResponse(error(f"{reason}. {exc}" if auto else exc), status_code=502)

    if auto:
        common["model"] = target

    async def events():
        parts = [first]
        finished = False
        try:
            yield {"role": "assistant", "content": first}, None, None
            async for item in chunks:
                if isinstance(item, str):
                    parts.append(item)
                    yield {"content": item}, None, None
                else:
                    finish, meta = item
                    if body.retry_of:
                        meta["retry_of"] = body.retry_of
                    log("complete", meta, "".join(parts), finish)
                    finished = True
                    yield {}, finish, meta
        except providers.ProviderError:
            finished = True
            log("error")
            raise
        finally:
            if not finished:
                log("cancelled")
            await chunks.aclose()

    if not body.stream:
        parts = []
        try:
            async for delta, finish, meta in events():
                parts.append(delta.get("content", ""))
            message = dict(role="assistant", content="".join(parts))
            return dict(**common, object="chat.completion", tokenwise=meta, usage=meta["usage"],
                        choices=[dict(index=0, message=message, finish_reason=finish)])
        except providers.ProviderError as exc:
            return JSONResponse(error(exc), status_code=502)

    async def stream():
        base = dict(**common, object="chat.completion.chunk")
        try:
            async for delta, finish, meta in events():
                choice = dict(index=0, delta=delta, finish_reason=finish)
                packet = dict(**base, choices=[choice])
                if meta:
                    packet["tokenwise"] = meta
                yield f"data: {json.dumps(packet)}\n\n"
                if meta and (body.stream_options or {}).get("include_usage"):
                    yield "data: " + json.dumps(dict(**base, choices=[], usage=meta["usage"])) + "\n\n"
        except providers.ProviderError as exc:
            yield "data: " + json.dumps(error(exc)) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


dist = ROOT.parent / "frontend/dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True))
