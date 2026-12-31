"""Provider endpoints are fixed server-side. Keys never follow redirects."""
import re

import httpx
from fastapi import HTTPException

from .config import Provider

NAMES = {
    "openai": "OpenAI", "gemini": "Google Gemini", "anthropic": "Anthropic Claude",
    "xai": "xAI Grok", "deepseek": "DeepSeek",
}
BASE = {
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com/v1",
    "xai": "https://api.grok.com/v1",
    "deepseek": "https://api.deepseek.com",
}
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$"


def headers(provider, key, *, listing=False):
    if provider == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider == "gemini" and listing:
        return {"x-goog-api-key": key}
    return {"Authorization": "Bearer " + key}


def chat_id(provider, row):
    if provider == "gemini":
        if "generateContent" not in row.get("supportedGenerationMethods", []):
            return None
        name = row["name"].removeprefix("models/")
    else:
        name = row["id"]
    if not re.fullmatch(MODEL_PATTERN, name):
        return None
    # Some vendors list all model types without a chat-capability field.
    if re.search(r"(^|[-.:_])(embed\w*|moderation|whisper|tts|audio|transcribe|realtime|"
                 r"image|imagen|video|veo|sora|dall-e|imagine|live|native-audio)([-.:_]|$)", name, re.I):
        return None
    if provider == "openai" and name.startswith(("babbage-", "davinci-", "gpt-3.5-turbo-instruct")):
        return None
    return name


async def discover(provider: Provider, key: str):
    if not key:
        raise HTTPException(400, f"Enter a {NAMES[provider]} API key first.")
    params = {}
    ids = set()
    seen = set()
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            while True:
                response = await client.get(BASE[provider] + "/models", params=params,
                                            headers=headers(provider, key, listing=True))
                response.raise_for_status()
                page = response.json()
                rows = page["models" if provider == "gemini" else "data"]
                if not isinstance(rows, list):
                    raise ValueError()
                for row in rows:
                    name = chat_id(provider, row)
                    if name:
                        ids.add(name)
                if provider == "gemini":
                    cursor = page.get("nextPageToken")
                    field = "pageToken"
                elif page.get("has_more"):
                    cursor = page["last_id"]
                    field = "after_id" if provider == "anthropic" else "after"
                else:
                    break
                if not cursor:
                    break
                if cursor in seen or len(seen) >= 99:
                    raise ValueError()
                seen.add(cursor)
                params = {field: cursor}
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        hint = "Check the key and permissions." if status in (400,401,403) else "Try again later."
        raise HTTPException(502, f"{NAMES[provider]} returned HTTP {status}. {hint}") from None
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(502, f"Could not load {NAMES[provider]} models. Try refreshing.") from None
    return sorted(ids, key=str.casefold)
