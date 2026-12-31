import os
import re
import tempfile
from pathlib import Path
from typing import Annotated

import httpx
from dotenv import set_key
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, SecretStr

from .config import ROOT, settings, Provider
from . import catalog

router = APIRouter(prefix="/api")
ENV = ROOT / ".env"
Model = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}$")]
Rate = Annotated[float, Field(ge=0, le=1000000, allow_inf_nan=False)]


class ConfigUpdate(BaseModel):
    local: Model
    provider: Provider | None = None
    cloud: Annotated[str, Field(pattern=catalog.MODEL_PATTERN)] | None = None
    key: SecretStr | None = None
    removeKey: bool = False
    inputPrice: Rate | None = None
    outputPrice: Rate | None = None


def write_env(changes):
    # Replace the whole file only after all changes succeed.
    with tempfile.NamedTemporaryFile(dir=ENV.parent, delete=False) as temp:
        path = Path(temp.name)
    try:
        if ENV.exists():
            path.write_bytes(ENV.read_bytes())
        for name, value in changes.items():
            if isinstance(value, SecretStr):
                value = value.get_secret_value()
            set_key(str(path), name.upper(), "" if value is None else str(value))
        path.chmod(0o600)
        os.replace(path, ENV)
    finally:
        path.unlink(missing_ok=True)


def public(provider):
    profile = settings.profile(provider)
    return {"id": provider, "name": catalog.NAMES[provider], "cloud": profile["model"],
            "hasKey": bool(profile["api_key"].get_secret_value()),
            "inputPrice": profile["input_per_million"], "outputPrice": profile["output_per_million"]}


@router.get("/config")
def config():
    return {"local": settings.ollama_model, "provider": settings.cloud_provider,
            **public(settings.cloud_provider), "providers": [public(p) for p in catalog.NAMES]}


def validated(key):
    value = key.get_secret_value()
    if not re.fullmatch(r"[a-zA-Z0-9._-]{10,500}", value):
        raise HTTPException(400, "Check your API key for missing or invalid characters.")
    return value


class CatalogRequest(BaseModel):
    provider: Provider
    key: SecretStr | None = None


@router.post("/cloud/models")
async def model_list(body: CatalogRequest):
    key = validated(body.key) if body.key else settings.profile(body.provider)["api_key"].get_secret_value()
    return {"models": await catalog.discover(body.provider, key)}


@router.put("/config")
async def update(body: ConfigUpdate):
    if (body.inputPrice is None) != (body.outputPrice is None):
        raise HTTPException(400, "Enter both prices or leave both blank.")
    if body.local.lower().endswith(("-cloud", ":cloud")):
        raise HTTPException(400, "Choose an on-device Ollama model.")
    if body.local.lower().startswith("tokenwise-ft-"):
        raise HTTPException(400, "Activate trained models in the project's Training dashboard.")
    changes = {"ollama_model": body.local}
    if body.cloud:
        provider = body.provider or settings.cloud_provider
        if not body.removeKey:
            changes["cloud_provider"] = provider
        changes.update({f"{provider}_model": body.cloud,
                        f"{provider}_input_per_million": body.inputPrice,
                        f"{provider}_output_per_million": body.outputPrice})
        if body.removeKey:
            changes[f"{provider}_api_key"] = SecretStr("")
        elif body.key:
            validated(body.key)
            changes[f"{provider}_api_key"] = body.key
    elif body.key or body.removeKey or body.provider:
        raise HTTPException(400, "Select a cloud model first.")
    try:
        write_env(changes)
    except OSError:
        raise HTTPException(500, "Could not write the backend settings file.") from None
    for name, value in changes.items():
        setattr(settings, name, value)
    return config()


@router.post("/cloud/test")
async def test_cloud():
    provider = settings.cloud_provider
    profile = settings.profile()
    key = profile["api_key"].get_secret_value()
    if not key:
        raise HTTPException(400, "Save an API key first.")
    if provider == "openai":
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                result = await client.get(catalog.BASE[provider] + "/models/" + profile["model"],
                                          headers=catalog.headers(provider, key))
                result.raise_for_status()
        except httpx.HTTPError:
            raise HTTPException(502, "Check your OpenAI key, model access and connection.") from None
    elif profile["model"] not in await catalog.discover(provider, key):
        raise HTTPException(400, "This model is no longer listed. Refresh and select another.")
    return {"message": f"{catalog.NAMES[provider]} confirmed model access."}
