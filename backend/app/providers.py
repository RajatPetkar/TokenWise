import json

import httpx

from . import catalog


class ProviderError(Exception):
    pass


def metadata(mode, model, usage, settings):
    profile = settings.profile()
    cost = 0 if mode == "local" else None
    price_in = profile["input_per_million"]
    price_out = profile["output_per_million"]
    if mode == "cloud" and usage and price_in is not None and price_out is not None:
        cost = (usage["prompt_tokens"] * price_in + usage["completion_tokens"] * price_out) / 1e6
    provider = "Ollama" if mode == "local" else catalog.NAMES[settings.cloud_provider]
    return dict(mode=mode, provider=provider, model=model, usage=usage, cost=cost,
                reason=f"{mode.capitalize()} selected manually")


def request(mode, messages, options, cfg):
    model = cfg.ollama_model
    endpoint = cfg.ollama_base_url.rstrip("/") + "/v1"
    provider = "ollama"
    headers = {}
    if mode == "cloud":
        provider = cfg.cloud_provider
        profile = cfg.profile()
        model = profile["model"]
        key = profile["api_key"].get_secret_value()
        if not key:
            raise ProviderError(f"Add your {catalog.NAMES[provider]} key ({provider.upper()}_API_KEY) in Connections.")
        if not model:
            raise ProviderError("Choose a model in Connections.")
        endpoint = catalog.BASE[provider]
        headers = catalog.headers(provider, key)
    if provider == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] in ("system","developer"))
        turns = [m for m in messages if m["role"] in ("user", "assistant")]
        body = {"model": model, "messages": turns, "stream": True, "max_tokens": 4096, **options}
        if system:
            body["system"] = system
        return endpoint + "/messages", headers, body
    if provider == "gemini":
        endpoint += "/openai"
    if provider == "openai" and "max_tokens" in options:
        options = dict(options)
        options["max_completion_tokens"] = options.pop("max_tokens")
    body = dict(model=model, messages=messages, stream=True,
                stream_options={"include_usage": True}, **options)
    return endpoint + "/chat/completions", headers, body


def counts(prompt, completion):
    if all(type(n) is int and n >= 0 for n in (prompt, completion)):
        return dict(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt+completion)


async def generate(mode, messages, options, settings):
    local = mode == "local"
    name = "Ollama" if local else catalog.NAMES[settings.cloud_provider]
    url, headers, body = request(mode, messages, options, settings)
    model = body["model"]
    usage = finish = prompt = None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5)) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                if response.status_code == 404 and local:
                    raise ProviderError(f"Download {model} in Connections and try again.")
                if local and response.status_code == 400:
                    raise ProviderError("Ollama rejected the chat. Check that the selected model supports chat in Connections.")
                if response.status_code >= 300:
                    raise ProviderError(f"{name} returned HTTP {response.status_code}. "
                                        "Check the key and refresh models in Connections.")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    event = json.loads(data)
                    if event.get("error"):
                        raise ProviderError(f"{name} reported a streaming error. Please retry.")
                    if not local and settings.cloud_provider == "anthropic":
                        kind = event.get("type")
                        delta = event.get("delta", {})
                        if kind == "message_start":
                            initial = event["message"].get("usage", {})
                            prompt = initial.get("input_tokens")
                            if prompt is not None:
                                prompt += initial.get("cache_creation_input_tokens", 0)
                                prompt += initial.get("cache_read_input_tokens", 0)
                        elif kind == "content_block_delta" and delta.get("type") == "text_delta":
                            if delta.get("text"):
                                yield delta["text"]
                        elif kind == "message_delta":
                            usage = counts(prompt, event.get("usage", {}).get("output_tokens"))
                            if delta.get("stop_reason"):
                                finish = "length" if delta["stop_reason"] == "max_tokens" else "stop"
                        continue
                    if event.get("usage"):
                        raw = event["usage"]
                        normalized = counts(raw.get("prompt_tokens"), raw.get("completion_tokens"))
                        if normalized:
                            usage = {**raw, **normalized}
                    if event.get("choices"):
                        choice = event["choices"][0]
                        if token := choice.get("delta", {}).get("content"):
                            yield token
                        finish = choice.get("finish_reason") or finish
        if not finish:
            raise ProviderError("Stream ended unexpectedly. Please retry.")
        yield finish, metadata(mode, model, usage, settings)
    except httpx.TimeoutException:
        raise ProviderError("The model timed out. Please retry.") from None
    except httpx.HTTPError:
        raise ProviderError("Can't reach Ollama. Open Connections to install or start it." if local
                            else f"Can't reach {name}. Check your connection and retry.") from None
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ProviderError("Invalid response from the model server.") from None
