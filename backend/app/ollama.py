import asyncio
import hashlib
import json
import os
import platform
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import settings
from .connections import Model

router = APIRouter(prefix="/api/ollama")
# Pinned official Linux x86_64 release. Verify the entire archive before unpacking.
VERSION = "v0.40.26"
URL = f"https://github.com/ollama/ollama/releases/download/{VERSION}/ollama-linux-amd64.tar.zst"
DIGEST = "af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d"
HOME = Path.home() / ".local/share/tokenwise"
INSTALL = HOME / VERSION
job = None
process = None
progress = {"busy": False, "message": "", "percent": None, "error": False}


def binary():
    local = INSTALL / "bin/ollama"
    return str(local) if local.is_file() else shutil.which("ollama")


def supported():
    return (platform.system() == "Linux" and platform.machine() == "x86_64"
            and bool(shutil.which("zstd") and shutil.which("tar")))


def address():
    return settings.ollama_base_url.rstrip("/")


async def capabilities(client, model):
    try:
        response = await client.post(address() + "/api/show", json={"model":model})
        response.raise_for_status()
        return response.json().get("capabilities") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []


async def models():
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            response = await client.get(address() + "/api/tags")
            response.raise_for_status()
            return [m["name"] for m in response.json()["models"]
                    if not m.get("remote_model") and not m["name"].startswith("tokenwise-ft-")]
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
        return None


@router.get("")
async def status():
    names = await models()
    chat = []
    if names:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            for offset in range(0, len(names), 5):
                batch = names[offset:offset+5]
                details = await asyncio.gather(*(capabilities(client, m) for m in batch))
                chat.extend(m for m, caps in zip(batch, details)
                            if (not caps or "completion" in caps)
                            and not m.lower().endswith(("-cloud", ":cloud")))
    return dict(installed=bool(binary()) or names is not None, connected=names is not None,
                chatModels=chat,
                supported=supported(), models=names or [], **progress)


async def install():
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if shutil.disk_usage(HOME).free < 10_000_000_000:
        raise RuntimeError("Free at least 10 GB for installation and temporary files.")
    with tempfile.TemporaryDirectory(dir=HOME) as staging:
        archive = Path(staging) / "ollama.tar.zst"
        dest = Path(staging) / "release"
        dest.mkdir()
        digest = hashlib.sha256()
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            async with client.stream("GET", URL) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", 0))
                with archive.open("wb") as out:
                    async for data in response.aiter_bytes(1024 * 256):
                        digest.update(data)
                        out.write(data)
                        progress.update(message=f"Downloading Ollama · {out.tell() // 1000000} MB",
                                        percent=int(out.tell()*100/total) if total else None)
        if digest.hexdigest() != DIGEST:
            raise RuntimeError("Download failed verification. Please retry.")
        progress.update(message="Verified download. Installing Ollama…", percent=None)
        tar = await asyncio.create_subprocess_exec(
            "tar", "--zstd", "--no-same-owner", "-xf", str(archive), "-C", str(dest))
        try:
            if await tar.wait() or not (dest / "bin/ollama").is_file():
                raise RuntimeError("Could not unpack Ollama. Check free space and retry.")
        finally:
            if tar.returncode is None:
                tar.kill()
                await tar.wait()
        dest.rename(INSTALL)


async def start():
    global process
    if await models() is not None:
        return
    progress.update(message="Starting Ollama…", percent=None)
    env = {k: v for k, v in os.environ.items()
           if k in {"HOME", "PATH", "USER", "LANG", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"}}
    env.update(OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1",
               OLLAMA_MODELS=str(settings.ollama_models.expanduser().resolve()))
    if process is None or process.returncode is not None:
        process = await asyncio.create_subprocess_exec(binary(), "serve", env=env,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    for _ in range(30):
        await asyncio.sleep(.5)
        if await models() is not None:
            return
        if process.returncode is not None:
            break
    raise RuntimeError("Ollama did not start. Check port 11434 and try connecting again.")


async def pull(name):
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        async with client.stream("POST", address() + "/api/pull",
                                 json={"model": name, "stream": True}) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                data = json.loads(line)
                if data.get("error"):
                    raise RuntimeError("Download failed. Check the model name and available space.")
                if data.get("status") == "success":
                    return
                total = data.get("total")
                progress.update(message=f"{name} · {data.get('status', 'Downloading')}",
                                percent=int(100*data.get("completed", 0)/total) if total else None)
    raise RuntimeError("Model download interrupted. Retry to resume.")


async def run(action, model):
    try:
        if action == "install":
            await install()
        if action == "pull":
            await pull(model)
            progress.update(message=f"{model} downloaded. Save to use it.")
        else:
            await start()
            progress.update(message="Ollama connected.")
    except asyncio.CancelledError:
        progress.update(message="Setup stopped.")
        raise
    except RuntimeError as exc:
        progress.update(error=True, message=str(exc))
    except (httpx.HTTPError, OSError, ValueError, TypeError):
        progress.update(error=True, message="Setup failed. Check your connection, disk space and model name.")
    finally:
        progress.update(busy=False, percent=None)


class Action(BaseModel):
    action: Literal["install", "start", "pull", "cancel"]
    model: Model = "qwen2.5:7b"


@router.post("")
async def setup(body: Action):
    global job
    if body.action == "cancel":
        if job and not job.done():
            job.cancel()
            with suppress(asyncio.CancelledError):
                await job
        progress.update(busy=False)
        return progress
    if progress["busy"]:
        raise HTTPException(409, "Another setup task is running.")
    if body.action == "install" and (not supported() or binary()):
        raise HTTPException(400, "Installation unavailable. Check for an existing Ollama installation.")
    if body.action == "start" and not binary():
        raise HTTPException(400, "Install Ollama first.")
    if body.action != "pull" and address() not in ("http://127.0.0.1:11434", "http://localhost:11434"):
        raise HTTPException(400, "Use the default local address to start Ollama here.")
    if body.model.lower().endswith(("-cloud", ":cloud")):
        raise HTTPException(400, "Choose a local model.")
    progress.update(busy=True, message="Preparing…", percent=None, error=False)
    job = asyncio.create_task(run(body.action, body.model))
    return progress


async def shutdown():
    if job and not job.done():
        job.cancel()
        with suppress(asyncio.CancelledError):
            await job
    if process and process.returncode is None:
        process.terminate()
        await process.wait()
