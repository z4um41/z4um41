"""Calling a model by explicit route: inference_provider/model_provider/model.

Zero silent fallbacks between providers. Every provider call is explicit, bounded, and metered.
"""
from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx

import runtime_config

OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
OPENAI_TRANSCRIBE = "https://api.openai.com/v1/audio/transcriptions"
OPENAI_SPEECH = "https://api.openai.com/v1/audio/speech"
OPENAI_REALTIME_SESSIONS = "https://api.openai.com/v1/realtime/sessions"
ANTHROPIC_MESSAGES = "https://api.anthropic.com/v1/messages"
OPENROUTER_CHAT = "https://openrouter.ai/api/v1/chat/completions"
HF_ROUTER = "https://router.huggingface.co/v1/chat/completions"
GOOGLE_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
ELEVENLABS = "https://api.elevenlabs.io"

# Fields passed through to an OpenAI-compatible chat completion; anything else in a request is refused.
PASS_THROUGH = {"messages", "tools", "tool_choice", "max_tokens", "temperature", "top_p", "response_format", "stop"}
CLOUD_CHAT_PROVIDERS = {"huggingface", "openai", "anthropic", "google", "openrouter"}


class ProviderError(Exception):
    """A failed attempt. `uncertain` is True when the provider may still be working on it (a transport error or a
    deadline after the request may have been sent); False when its outcome is known (the server answered, or the
    connection never opened)."""

    def __init__(self, message: str, status: Optional[int] = None, uncertain: bool = False) -> None:
        super().__init__(message)
        self.status, self.uncertain = status, uncertain


NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout)


@dataclass
class Answer:
    route: str
    body: dict
    latency_ms: int


def chat_hosts() -> dict:
    """Configured local/self-hosted chat servers (installation config, chat_hosts), by name."""
    return {k: v for k, v in runtime_config.installation().get("chat_hosts", {}).items() if k != "comment"}


def transcription_hosts() -> dict:
    """Configured local/self-hosted Whisper transcription endpoints, by name."""
    return {k: v for k, v in runtime_config.installation().get("transcription_hosts", {}).items() if k != "comment"}


def speech_hosts() -> dict:
    """Configured local/self-hosted TTS endpoints, by name."""
    return {k: v for k, v in runtime_config.installation().get("speech_hosts", {}).items() if k != "comment"}


def _require_key(keys: dict[str, str], name: str) -> str:
    key = keys.get(name)
    if not key:
        raise ProviderError(f"the model API holds no {name} key")
    return key


async def _post_openai_compatible(http: httpx.AsyncClient, url: str, headers: dict[str, str],
                                  route: str, model_id: str, request: dict[str, Any],
                                  timeout_s: float) -> Answer:
    payload = {k: v for k, v in request.items() if k in PASS_THROUGH}
    payload["model"] = model_id
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(http.post(url, json=payload, headers=headers, timeout=timeout_s), timeout_s)
    except asyncio.TimeoutError:
        raise ProviderError(f"no answer within the {timeout_s} s deadline", uncertain=True) from None
    except NOT_SENT as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}", uncertain=True) from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text}", r.status_code)
    body = r.json()
    if not body.get("choices"):
        raise ProviderError(f"no choices in the answer: {body}")
    return Answer(route, body, latency)


def _to_anthropic_payload(model: str, request: dict[str, Any]) -> dict[str, Any]:
    system_parts: list[str] = []
    messages: list[dict[str, Any]] = []
    for msg in request["messages"]:
        role = msg["role"]
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content:
                system_parts.append(content)
            continue
        if role == "assistant" and msg.get("tool_calls"):
            blocks: list[dict[str, Any]] = []
            if isinstance(content, str) and content:
                blocks.append({"type": "text", "text": content})
            for tc in msg["tool_calls"]:
                fn = tc["function"]
                raw_args = fn.get("arguments", "{}")
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                blocks.append({"type": "tool_use", "id": tc["id"], "name": fn["name"], "input": parsed_args})
            messages.append({"role": "assistant", "content": blocks})
            continue
        if role == "tool":
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            block = {"type": "tool_result", "tool_use_id": msg["tool_call_id"], "content": text}
            if messages and messages[-1]["role"] == "user" and isinstance(messages[-1]["content"], list):
                messages[-1]["content"].append(block)
            else:
                messages.append({"role": "user", "content": [block]})
            continue
        messages.append({"role": role, "content": content if content is not None else ""})

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": request.get("max_tokens") or 1024,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if request.get("temperature") is not None:
        payload["temperature"] = request["temperature"]
    if request.get("top_p") is not None:
        payload["top_p"] = request["top_p"]
    if request.get("stop") is not None:
        stop = request["stop"]
        payload["stop_sequences"] = [stop] if isinstance(stop, str) else list(stop)
    if request.get("tools"):
        payload["tools"] = [
            {
                "name": t["function"]["name"],
                "description": t["function"].get("description", ""),
                "input_schema": t["function"].get("parameters", {"type": "object", "properties": {}}),
            }
            for t in request["tools"]
        ]
    return payload


def _from_anthropic_response(body: dict[str, Any]) -> dict[str, Any]:
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in body.get("content") or []:
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            tool_calls.append({
                "id": block["id"],
                "type": "function",
                "function": {"name": block["name"], "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False)},
            })
    stop_reason = body.get("stop_reason")
    finish_reason = "tool_calls" if stop_reason == "tool_use" else ("length" if stop_reason == "max_tokens" else "stop")
    message: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts)}
    if tool_calls:
        message["tool_calls"] = tool_calls
    usage = body.get("usage") or {}
    return {
        "id": body.get("id"),
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": {
            "prompt_tokens": usage.get("input_tokens", 0),
            "completion_tokens": usage.get("output_tokens", 0),
        },
    }


async def _call_anthropic(http: httpx.AsyncClient, key: str, route: str, model: str,
                          request: dict[str, Any], timeout_s: float) -> Answer:
    payload = _to_anthropic_payload(model, request)
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(http.post(ANTHROPIC_MESSAGES, json=payload, headers=headers, timeout=timeout_s), timeout_s)
    except asyncio.TimeoutError:
        raise ProviderError(f"no answer within the {timeout_s} s deadline", uncertain=True) from None
    except NOT_SENT as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}", uncertain=True) from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text}", r.status_code)
    normalized = _from_anthropic_response(r.json())
    return Answer(route, normalized, latency)


def _to_google_payload(request: dict[str, Any]) -> dict[str, Any]:
    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []
    for msg in request["messages"]:
        role = msg["role"]
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content:
                system_parts.append({"text": content})
            continue
        if role == "assistant":
            parts: list[dict[str, Any]] = []
            if isinstance(content, str) and content:
                parts.append({"text": content})
            for tc in msg.get("tool_calls") or []:
                fn = tc["function"]
                raw_args = fn.get("arguments", "{}")
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                parts.append({"functionCall": {"name": fn["name"], "args": parsed_args}})
            contents.append({"role": "model", "parts": parts or [{"text": ""}]})
            continue
        if role == "tool":
            resp_obj = content if isinstance(content, dict) else {"result": content}
            contents.append({"role": "user", "parts": [{"functionResponse": {"name": msg.get("name", "tool"), "response": resp_obj}}]})
            continue
        if isinstance(content, list):
            parts = []
            for part in content:
                if part.get("type") == "text":
                    parts.append({"text": part["text"]})
                elif part.get("type") == "image_url":
                    url = part["image_url"]["url"]
                    if url.startswith("data:") and ";base64," in url:
                        header, b64 = url.split(";base64,", 1)
                        parts.append({"inlineData": {"mimeType": header[5:], "data": b64}})
            contents.append({"role": "user", "parts": parts})
        else:
            contents.append({"role": "user", "parts": [{"text": str(content or "")}]})

    payload: dict[str, Any] = {"contents": contents}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    gen_cfg: dict[str, Any] = {}
    if request.get("max_tokens") is not None:
        gen_cfg["maxOutputTokens"] = request["max_tokens"]
    if request.get("temperature") is not None:
        gen_cfg["temperature"] = request["temperature"]
    if request.get("top_p") is not None:
        gen_cfg["topP"] = request["top_p"]
    if request.get("stop") is not None:
        stop = request["stop"]
        gen_cfg["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)
    if gen_cfg:
        payload["generationConfig"] = gen_cfg
    if request.get("tools"):
        payload["tools"] = [{"functionDeclarations": [
            {
                "name": t["function"]["name"],
                "description": t["function"].get("description", ""),
                "parameters": t["function"].get("parameters", {"type": "object", "properties": {}}),
            }
            for t in request["tools"]
        ]}]
    return payload


def _from_google_response(body: dict[str, Any]) -> dict[str, Any]:
    candidates = body.get("candidates") or []
    if not candidates:
        raise ProviderError(f"no candidates in Gemini response: {body}")
    cand = candidates[0]
    parts = (cand.get("content") or {}).get("parts") or []
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for idx, part in enumerate(parts):
        if "text" in part:
            texts.append(part["text"])
        if "functionCall" in part:
            fc = part["functionCall"]
            tool_calls.append({
                "id": f"gemini-call-{idx}",
                "type": "function",
                "function": {"name": fc["name"], "arguments": json.dumps(fc.get("args") or {}, ensure_ascii=False)},
            })
    raw_finish = cand.get("finishReason", "STOP")
    finish_reason = "tool_calls" if tool_calls else ("length" if raw_finish == "MAX_TOKENS" else "stop")
    message: dict[str, Any] = {"role": "assistant", "content": "".join(texts)}
    if tool_calls:
        message["tool_calls"] = tool_calls
    meta = body.get("usageMetadata") or {}
    return {
        "id": body.get("responseId"),
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": {
            "prompt_tokens": meta.get("promptTokenCount", 0),
            "completion_tokens": meta.get("candidatesTokenCount", 0),
        },
    }


async def _call_google(http: httpx.AsyncClient, key: str, route: str, model: str,
                       request: dict[str, Any], timeout_s: float) -> Answer:
    url = f"{GOOGLE_GEMINI_BASE}/{model}:generateContent"
    payload = _to_google_payload(request)
    headers = {"x-goog-api-key": key, "content-type": "application/json"}
    started = time.monotonic()
    try:
        r = await asyncio.wait_for(http.post(url, json=payload, headers=headers, timeout=timeout_s), timeout_s)
    except asyncio.TimeoutError:
        raise ProviderError(f"no answer within the {timeout_s} s deadline", uncertain=True) from None
    except NOT_SENT as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}", uncertain=True) from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text}", r.status_code)
    return Answer(route, _from_google_response(r.json()), latency)


async def call(http: httpx.AsyncClient, keys: dict[str, str], route: str, request: dict[str, Any],
               timeout_s: float) -> Answer:
    inference_provider, model_provider, model = route.split("/")
    hosts = chat_hosts()
    if inference_provider in hosts:
        return await _call_host(http, hosts[inference_provider], route, f"{model_provider}/{model}", request,
                                min(float(timeout_s), float(hosts[inference_provider]["timeout_s"])))
    if inference_provider == "huggingface":
        key = _require_key(keys, "huggingface")
        return await _post_openai_compatible(http, HF_ROUTER, {"Authorization": f"Bearer {key}"},
                                             route, f"{model_provider}/{model}", request, timeout_s)
    if inference_provider == "openai":
        key = _require_key(keys, "openai")
        return await _post_openai_compatible(http, OPENAI_CHAT, {"Authorization": f"Bearer {key}"},
                                             route, model, request, timeout_s)
    if inference_provider == "openrouter":
        key = _require_key(keys, "openrouter")
        return await _post_openai_compatible(http, OPENROUTER_CHAT, {"Authorization": f"Bearer {key}"},
                                             route, f"{model_provider}/{model}", request, timeout_s)
    if inference_provider == "anthropic":
        key = _require_key(keys, "anthropic")
        return await _call_anthropic(http, key, route, model, request, timeout_s)
    if inference_provider == "google":
        key = _require_key(keys, "google")
        return await _call_google(http, key, route, model, request, timeout_s)
    raise ProviderError(f"inference provider {inference_provider} is not wired into the model API")


async def _call_host(http: httpx.AsyncClient, host: dict, route: str, model: str, request: dict[str, Any],
                     timeout_s: float) -> Answer:
    """A chat completion from a configured self-hosted/local server."""
    if model not in host["served_as"]:
        raise ProviderError(f"{route}: that host serves {sorted(host['served_as'])}, not {model}")
    return await _post_openai_compatible(http, host["url"], {}, route, host["served_as"][model], request, timeout_s)


async def transcribe(http: httpx.AsyncClient, keys: dict[str, str], route: str, audio: bytes, content_type: str,
                     language: Optional[str], prompt: Optional[str], timeout_s: float) -> Answer:
    inference_provider, _model_provider, model = route.split("/")
    hosts = transcription_hosts()
    headers: dict[str, str] = {}
    if inference_provider in hosts:
        url = hosts[inference_provider]["url"]
    elif inference_provider == "openai":
        url = OPENAI_TRANSCRIBE
        headers["Authorization"] = f"Bearer {_require_key(keys, 'openai')}"
    else:
        raise ProviderError(f"inference provider {inference_provider} serves no transcription in the model API")
    data = {"model": model, "response_format": "verbose_json"}
    if language:
        data["language"] = language
    if prompt:
        data["prompt"] = prompt
    started = time.monotonic()
    try:
        r = await http.post(url, data=data, files={"file": ("media", audio, content_type)}, headers=headers,
                            timeout=timeout_s)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text}", r.status_code)
    return Answer(route, r.json(), latency)


async def synthesize_speech(http: httpx.AsyncClient, keys: dict[str, str], route: str, text: str,
                            voice: str, timeout_s: float, *, response_format: str = "mp3") -> Answer:
    """Synthesize speech via OpenAI TTS, ElevenLabs, or a configured local TTS host."""
    inference_provider, _model_provider, model = route.split("/")
    if inference_provider == "elevenlabs":
        return await speech(http, keys, voice, model, text, timeout_s)
    headers: dict[str, str] = {}
    hosts = speech_hosts()
    if inference_provider in hosts:
        url = hosts[inference_provider]["url"]
    elif inference_provider == "openai":
        url = OPENAI_SPEECH
        headers["Authorization"] = f"Bearer {_require_key(keys, 'openai')}"
    else:
        raise ProviderError(f"inference provider {inference_provider} serves no speech synthesis")
    started = time.monotonic()
    try:
        r = await http.post(url, json={"model": model, "input": text, "voice": voice, "response_format": response_format},
                            headers=headers, timeout=timeout_s)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}", r.status_code)
    ctype = "audio/mpeg" if response_format == "mp3" else f"audio/{response_format}"
    return Answer(route, {"data": r.content, "content_type": ctype, "characters_billed": str(len(text))}, latency)


async def mint_realtime_session(http: httpx.AsyncClient, keys: dict[str, str], route: str,
                                voice: str, timeout_s: float) -> Answer:
    """Mint an ephemeral client token for OpenAI Realtime voice sessions."""
    inference_provider, _model_provider, model = route.split("/")
    if inference_provider != "openai":
        raise ProviderError(f"realtime session minting is wired for openai, not {inference_provider}")
    key = _require_key(keys, "openai")
    started = time.monotonic()
    try:
        r = await http.post(OPENAI_REALTIME_SESSIONS, json={"model": model, "voice": voice},
                            headers={"Authorization": f"Bearer {key}"}, timeout=timeout_s)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    latency = int((time.monotonic() - started) * 1000)
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}", r.status_code)
    return Answer(route, r.json(), latency)


async def image(http: httpx.AsyncClient, keys: dict[str, str], route: str, path: str, prompt: str, size: Optional[str],
                timeout_s: float) -> Answer:
    key = _require_key(keys, "huggingface")
    payload = {"prompt": prompt, **({"image_size": size} if size else {})}
    started = time.monotonic()
    try:
        r = await http.post(f"https://router.huggingface.co/{path}", json=payload,
                            headers={"Authorization": f"Bearer {key}"}, timeout=timeout_s)
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}", r.status_code)
        said = r.json()
        first = (said.get("images") or [None])[0]
        if not first or not first.get("url"):
            raise ProviderError(f"no image in the answer: {str(said)[:400]}")
        got = await http.get(first["url"], timeout=timeout_s)
        if got.status_code != 200:
            raise ProviderError(f"the picture at {first['url']} answered HTTP {got.status_code}", got.status_code)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    latency = int((time.monotonic() - started) * 1000)
    return Answer(route, {"data": got.content, "content_type": first.get("content_type") or got.headers.get("content-type"),
                          "width": first.get("width"), "height": first.get("height"), "seed": said.get("seed"),
                          "flagged": said.get("has_nsfw_concepts")}, latency)


LOOK = ("Describe exactly what this picture shows, for someone who cannot see it: what is in it and where, the "
        "colours and light, the style, any writing in it word for word, and anything malformed or odd.")


async def look(http: httpx.AsyncClient, keys: dict[str, str], route: str, picture: bytes, content_type: str,
               question: Optional[str], timeout_s: float) -> Answer:
    address = f"data:{content_type.split(';')[0].strip()};base64,{base64.b64encode(picture).decode()}"
    got = await call(http, keys, route, {"messages": [{"role": "user", "content": [
        {"type": "text", "text": question or LOOK}, {"type": "image_url", "image_url": {"url": address}}]}]}, timeout_s)
    choice = got.body["choices"][0]
    text = (choice.get("message") or {}).get("content")
    if not text:
        raise ProviderError(f"the model said nothing of the picture: {str(choice)[:400]}")
    return Answer(route, {"text": text, "usage": got.body.get("usage") or {}, "finish_reason": choice.get("finish_reason"),
                          "question": question or LOOK}, got.latency_ms)


async def video(http: httpx.AsyncClient, keys: dict[str, str], route: str, path: str, prompt: str,
                picture: Optional[tuple[bytes, str]], timeout_s: float) -> Answer:
    key = _require_key(keys, "huggingface")
    payload = {"prompt": prompt}
    if picture:
        payload["image_url"] = f"data:{picture[1].split(';')[0].strip()};base64,{base64.b64encode(picture[0]).decode()}"
    started = time.monotonic()
    try:
        r = await http.post(f"https://router.huggingface.co/{path}", json=payload,
                            headers={"Authorization": f"Bearer {key}"}, timeout=timeout_s)
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}", r.status_code)
        said = r.json()
        made = said.get("video")
        if not made or not made.get("url"):
            raise ProviderError(f"no video in the answer: {str(said)[:400]}")
        got = await http.get(made["url"], timeout=timeout_s)
        if got.status_code != 200:
            raise ProviderError(f"the video at {made['url']} answered HTTP {got.status_code}", got.status_code)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    return Answer(route, {"data": got.content, "content_type": made.get("content_type") or "video/mp4",
                          "seed": said.get("seed"), "billable_units": r.headers.get("x-fal-billable-units")},
                  int((time.monotonic() - started) * 1000))


async def _elevenlabs(http: httpx.AsyncClient, keys: dict[str, str], method: str, path: str, timeout_s: float,
                      **kwargs: Any) -> httpx.Response:
    key = _require_key(keys, "elevenlabs")
    try:
        r = await http.request(method, ELEVENLABS + path, headers={"xi-api-key": key}, timeout=timeout_s, **kwargs)
    except httpx.HTTPError as e:
        raise ProviderError(f"{type(e).__name__}: {e}") from None
    if r.status_code != 200:
        raise ProviderError(f"HTTP {r.status_code}: {r.text[:500]}", r.status_code)
    return r


async def voices(http: httpx.AsyncClient, keys: dict[str, str], categories: list[str], also: dict[str, str],
                 timeout_s: float) -> list[dict]:
    r = await _elevenlabs(http, keys, "GET", "/v2/voices", timeout_s, params={"page_size": 100})
    return [{"voice": v["voice_id"], "name": v["name"], "about": also.get(v["voice_id"]) or v.get("description"),
             **(v.get("labels") or {})}
            for v in r.json()["voices"] if v.get("category") in categories or v["voice_id"] in also]


async def account(http: httpx.AsyncClient, keys: dict[str, str], timeout_s: float) -> dict:
    s = (await _elevenlabs(http, keys, "GET", "/v1/user/subscription", timeout_s)).json()
    return {"characters_used": s.get("character_count"), "characters_in_period": s.get("character_limit"),
            "period_ends_unix": s.get("next_character_count_reset_unix")}


async def speech(http: httpx.AsyncClient, keys: dict[str, str], voice: str, model: str, text: str,
                 timeout_s: float) -> Answer:
    started = time.monotonic()
    r = await _elevenlabs(http, keys, "POST", f"/v1/text-to-speech/{voice}", timeout_s,
                          params={"output_format": "mp3_44100_128"}, json={"text": text, "model_id": model})
    return Answer(f"elevenlabs/elevenlabs/{model}", {"data": r.content, "content_type": "audio/mpeg",
                                                      "characters_billed": r.headers.get("character-cost")},
                  int((time.monotonic() - started) * 1000))


async def sound(http: httpx.AsyncClient, keys: dict[str, str], text: str, seconds: Optional[float],
                timeout_s: float) -> Answer:
    started = time.monotonic()
    r = await _elevenlabs(http, keys, "POST", "/v1/sound-generation", timeout_s,
                          json={"text": text, **({"duration_seconds": seconds} if seconds else {})})
    return Answer("elevenlabs/elevenlabs/sound-generation", {"data": r.content, "content_type": "audio/mpeg",
                                                             "characters_billed": r.headers.get("character-cost")},
                  int((time.monotonic() - started) * 1000))


async def design_voice(http: httpx.AsyncClient, keys: dict[str, str], description: str, text: Optional[str],
                       timeout_s: float) -> Answer:
    started = time.monotonic()
    r = await _elevenlabs(http, keys, "POST", "/v1/text-to-voice/design", timeout_s,
                          json={"voice_description": description, **({"text": text} if text else {"auto_generate_text": True})})
    return Answer("elevenlabs/elevenlabs/text-to-voice", {**r.json(), "characters_billed": r.headers.get("character-cost")},
                  int((time.monotonic() - started) * 1000))


async def keep_voice(http: httpx.AsyncClient, keys: dict[str, str], preview: str, name: str, description: str,
                     labels: dict, timeout_s: float) -> dict:
    r = await _elevenlabs(http, keys, "POST", "/v1/text-to-voice", timeout_s,
                          json={"voice_name": name, "voice_description": description, "generated_voice_id": preview,
                                "labels": labels})
    return r.json()
