"""A side's client for its being's API: every request signed with the side's private key."""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Optional

import httpx

from client.signing import SessionCredential, load_private_key, sign


class AllowanceRefused(RuntimeError):
    """The model API definitely refused a funded call before dispatch (HTTP 402): no open envelope, the envelope's
    dollars, attempts, tool executions or time left can't cover it, the side is stopped, or an hourly limit is used
    up. `body` is the API's answer and names what refused. Nothing was sent to a provider."""

    def __init__(self, message: str, body: dict) -> None:
        super().__init__(message)
        self.body = body


class RequestUnfit(RuntimeError):
    """No route in the pointer can take this chat request as it is (HTTP 422): each attempt says why (`unfit`:
    no_profile, unrenderable or overflow, with its measurement) or that funding refused it. Not a budget
    refusal: the caller may compact the request or change it. Nothing was sent to a provider."""

    def __init__(self, message: str, body: dict) -> None:
        super().__init__(message)
        self.body = body


class ModelCallStopped(RuntimeError):
    """A Zaum API failure requires inspection before this work can call again."""


class WebAnsweredError(RuntimeError):
    """The authenticated web API received a complete failed upstream answer."""


class BeingClient:
    """Signs with a registered private key (`private_key_pem`) or with a device-certified session key
    (`credential`); exactly one."""

    def __init__(self, base_url: str, private_key_pem: Optional[bytes] = None,
                 credential: Optional[SessionCredential] = None, timeout: float = 330.0) -> None:
        if (private_key_pem is None) == (credential is None):
            raise ValueError("give either private_key_pem or credential")
        key = load_private_key(private_key_pem) if private_key_pem is not None else None
        self._sign = credential.sign if credential is not None else (lambda m, t, b: sign(key, m, t, b))
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def _call(self, method: str, target: str, payload: Optional[dict] = None, raw: Optional[bytes] = None,
              content_type: str = "application/json") -> Any:
        body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else b"")
        headers = self._sign(method, target, body)
        if body:
            headers["content-type"] = content_type
        r = self._http.request(method, target, content=body, headers=headers)
        if 400 <= r.status_code < 500 and r.headers.get("content-type", "").startswith("application/json"):
            answer = r.json()
            if answer.get("refused") == "allowance":
                raise AllowanceRefused(f"{method} {target}: refused (HTTP {r.status_code}): {answer.get('error')}", answer)
            if r.status_code == 422 and answer.get("unfit") is True:
                raise RequestUnfit(f"{method} {target}: unfit (HTTP 422): {answer.get('error')}", answer)
        if r.status_code >= 400:
            self._raise_http_error(method, target, r)
        return r.json()

    def _raise_http_error(self, method: str, target: str, response: httpx.Response) -> None:
        raise RuntimeError(f"{method} {target}: HTTP {response.status_code}: {response.text}")

    def start_session(self, cause: dict) -> dict:
        return self._call("POST", "/sessions", {"cause": cause})

    def tool_grants(self) -> list:
        """Active inside grants; the authenticated API enforces scope and expiry."""
        return self._call('GET', '/tool-grants')['grants']

    def end_session(self, session_id: int, ending: dict) -> dict:
        return self._call("POST", f"/sessions/{session_id}/end", {"ending": ending})

    def say(self, session_id: int, body: str, refs: Optional[dict] = None) -> dict:
        return self._call("POST", f"/sessions/{session_id}/turns", {"body": body, "refs": refs or {}})

    def send_dialogue(self, body: str, transaction_id: str, reply_to: Optional[int] = None,
                      sources: Optional[list] = None, funding: Optional[dict] = None) -> dict:
        """A message to the other side in the continuous internal dialogue; the same transaction id is one message."""
        payload = {"body": body, "transaction_id": transaction_id}
        for key, value in (("reply_to", reply_to), ("sources", sources), ("funding", funding)):
            if value is not None:
                payload[key] = value
        return self._call("POST", "/dialogue", payload)

    def read_dialogue(self, after: int = 0, limit: int = 100) -> list[dict]:
        return self._call("GET", f"/dialogue?after={after}&limit={limit}")["messages"]

    def dialogue_message(self, message_id: int) -> dict:
        return self._call("GET", f"/dialogue/{message_id}")

    def record_turn(self, record: dict) -> dict:
        """Records one finished turn of the caller's loop: trigger, steps, note, outcome, cost."""
        return self._call("POST", "/loop_turns", record)

    def enqueue(self, source_key: str, kind: str, payload: dict) -> dict:
        """Queues something that moves the caller's own loop, once per source_key."""
        return self._call("POST", "/queue", {"source_key": source_key, "kind": kind, "payload": payload})

    def claim(self, owner: str, wait_s: float) -> Optional[dict]:
        """The caller's next unit of work, or None after waiting wait_s seconds for one."""
        return self._call("POST", "/work/claim", {"owner": owner, "wait": wait_s})["work"]

    def append_work(self, work_id: int, owner: str, messages: list, steps: list,
                    session_id: Optional[int] = None) -> dict:
        return self._call("POST", f"/work/{work_id}/append", {"owner": owner, "messages": messages,
                                                               "steps": steps, "session_id": session_id})

    def schedule(self, text: str, room_id: str, at: str, every_s: Optional[int] = None,
                 why: Optional[str] = None) -> dict:
        return self._call("POST", "/schedule", {"text": text, "room_id": room_id, "at": at, "every_s": every_s,
                                                 "why": why})["scheduled"]

    def due_schedule(self) -> list:
        return self._call("GET", "/schedule?due=1")["schedule"]

    def schedule_sent(self, schedule_id: int, event: str) -> dict:
        return self._call("POST", f"/schedule/{schedule_id}/sent", {"event": event})["scheduled"]

    def cancel_schedule(self, schedule_id: int) -> dict:
        return self._call("POST", f"/schedule/{schedule_id}/cancel", {})["scheduled"]

    def summaries(self, scope: str) -> list:
        from urllib.parse import quote
        return self._call("GET", f"/summaries?scope={quote(scope, safe='')}")["summaries"]

    def add_summary(self, scope: str, level: int, covers: list, text: str, route: Optional[str] = None,
                    call_id: Optional[int] = None) -> dict:
        return self._call("POST", "/summaries", {"scope": scope, "level": level, "covers": covers, "text": text,
                                                  "route": route, "call_id": call_id})

    def read_work(self, work_id: int) -> dict:
        return self._call("GET", f"/work/{work_id}")["work"]

    def finish_work(self, work_id: int, owner: str, outcome: str, note: Optional[str] = None,
                    error: Optional[str] = None, retry_after_s: float = 0) -> dict:
        return self._call("POST", f"/work/{work_id}/finish", {"owner": owner, "outcome": outcome, "note": note,
                                                               "error": error, "retry_after_s": retry_after_s})

    def session(self, session_id: int) -> dict:
        return self._call("GET", f"/sessions/{session_id}")

    def wait(self, after: int, wait_s: float) -> list[dict]:
        return self._call("GET", f"/turns?after={after}&wait={wait_s:g}")["turns"]

    def archive_text(self, local_id: str, kind: str, captured_at: str, text: str, session_id: Optional[int] = None,
                     content_type: str = "text/plain; charset=utf-8", source: Optional[dict] = None,
                     meta: Optional[dict] = None) -> dict:
        return self._call("POST", "/archive/items", {
            "local_id": local_id, "kind": kind, "captured_at": captured_at, "text": text, "session_id": session_id,
            "content_type": content_type, "source": source or {}, "meta": meta or {}})

    def archive_blob(self, local_id: str, data: bytes, kind: str, content_type: str, captured_at: str,
                     sha256: str, session_id: Optional[int] = None, source: Optional[dict] = None,
                     meta: Optional[dict] = None) -> dict:
        from urllib.parse import quote, urlencode
        query = {"kind": kind, "content_type": content_type, "captured_at": captured_at, "sha256": sha256,
                 "meta": json.dumps({"source": source or {}, "meta": meta or {}}, separators=(",", ":"))}
        if session_id is not None:
            query["session_id"] = str(session_id)
        target = f"/archive/blobs/{quote(local_id, safe='')}?" + urlencode(query, quote_via=quote)
        return self._call("PUT", target, raw=data, content_type="application/octet-stream")

    def archive_item(self, local_id: str, *, from_char: Optional[int] = None,
                     count: Optional[int] = None) -> dict:
        from urllib.parse import quote
        target = f"/archive/items/{quote(local_id, safe='')}"
        if from_char is not None or count is not None:
            if type(from_char) is not int or from_char < 0 or type(count) is not int or count < 1:
                raise ValueError('archive paging requires nonnegative from_char and positive count')
            target += f'?from_char={from_char}&count={count}'
        return self._call("GET", target)["item"]

    def archive_find(self, query: Optional[str] = None, kind: Optional[str] = None,
                     session_id: Optional[int] = None, before: Optional[int] = None) -> dict:
        """The outside's own archive, newest first, a page at a time (outside only)."""
        return self._call("POST", "/archive/find", {"query": query, "kind": kind, "session_id": session_id,
                                                     "before": before})

    def read_blob(self, local_id: str) -> bytes:
        """An archived file's bytes (outside only)."""
        target = f"/archive/blobs/{local_id}"
        r = self._http.request("GET", target, headers=self._sign("GET", target, b""))
        if r.status_code >= 400:
            raise RuntimeError(f"GET {target}: HTTP {r.status_code}: {r.text}")
        return r.content

    def query_store(self, sql: str, params: list | None = None) -> dict:
        body = {"sql": sql}
        if params is not None:
            body["params"] = params
        return self._call("POST", "/store/query", body)

    def search_archive(self, query: str, session_id: int) -> dict:
        return self._call("POST", "/archive/search", {"query": query, "session_id": session_id})

    def close(self) -> None:
        self._http.close()


class WebClient(BeingClient):
    """A side's client for ЗАУМ's web API: web search and page reading."""

    @classmethod
    def beside(cls, other: BeingClient, base_url: str, timeout: float = 120.0) -> "WebClient":
        """A client for another API that signs as `other` does."""
        made = cls.__new__(cls)
        made._sign = other._sign
        made._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)
        return made

    def _raise_http_error(self, method: str, target: str, response: httpx.Response) -> None:
        # Only the web service's explicit complete-answer receipt carries this
        # meaning. A generic proxy 502 or a timeout is not such a receipt.
        if (method == "POST" and target == "/search" and response.status_code == 502
                and response.headers.get("content-type", "").startswith("application/json")):
            answer = response.json()
            if (isinstance(answer, dict) and answer.get('web_outcome') == 'answered'
                    and type(answer.get('upstream_status')) is int
                    and 100 <= answer['upstream_status'] <= 599 and answer['upstream_status'] != 200
                    and isinstance(answer.get('error'), str)):
                raise WebAnsweredError(f"{method} {target}: {answer['error']}")
        super()._raise_http_error(method, target, response)

    def search(self, query: str, kind: str = "web", count: Optional[int] = None, page: Optional[int] = None) -> dict:
        return self._call("POST", "/search", {"query": query, "kind": kind,
                                              **({"count": count} if count else {}), **({"page": page} if page else {})})

    def page(self, url: str) -> dict:
        return self._call("POST", "/page", {"url": url})


class MemoryClient(BeingClient):
    """A side's client for shared memory. What it may reach is decided there, from who signs."""

    def access(self, room_id: str) -> dict:
        return self._call("POST", "/access", {"room_id": room_id})

    def search(self, query: str, count: Optional[int] = None, scope: Optional[dict] = None, *,
               operation: str) -> dict:
        """Search with the stable work/invocation key used to replay an interrupted request safely."""
        if not isinstance(operation, str) or not operation:
            raise ValueError("memory search needs a stable operation identity")
        return self._call("POST", "/search", {"query": query,
                          **({"count": count} if count is not None else {}),
                          **({"scope": scope} if scope is not None else {}), "operation": operation})

    def index_dialogue(self) -> dict:
        """Index canonical rows read by the Memory API from this being's read-only store role."""
        return self._call("POST", "/dialogue/index", {})

    def search_dialogue(self, query: str, count: int, *, operation: str,
                        exclude_event_ids: Optional[list[str]] = None, speaker: Optional[str] = None) -> dict:
        """Search only the authenticated side's own being dialogue; the API derives the scope from the signature."""
        if not isinstance(operation, str) or not operation:
            raise ValueError("dialogue search needs a stable operation identity")
        payload = {"query": query, "count": count, "operation": operation}
        if exclude_event_ids is not None:
            payload["exclude_event_ids"] = exclude_event_ids
        if speaker is not None:
            payload["speaker"] = speaker
        return self._call("POST", "/dialogue/search", payload)


def memory_operation_id(*identity) -> str:
    """Derives a bounded, stable key from durable work/invocation identity (never from a transient retry)."""
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return "memory:v1:" + hashlib.sha256(encoded).hexdigest()


class ModelClient(BeingClient):
    """A side's client for ЗАУМ's model API. The model comes from the side's pointer, never from the caller. It waits
    as long as installation model_api.client_timeout_s for an answer, since a model on ЗАУМ's own machines may take
    minutes."""

    def __init__(self, base_url: str, private_key_pem: Optional[bytes] = None,
                 credential: Optional[SessionCredential] = None, timeout: Optional[float] = None) -> None:
        if timeout is None:
            import runtime_config
            timeout = float(runtime_config.installation()["model_api"]["client_timeout_s"])
        super().__init__(base_url, private_key_pem, credential, timeout)

    @staticmethod
    @staticmethod
    def _attribution(work_ref, request_ref) -> dict:
        if request_ref is not None and work_ref is None:
            raise ValueError("an attempt for an inside request names the work item serving it (work_ref)")
        return {**({"work_ref": work_ref} if work_ref is not None else {}),
                **({"request_ref": request_ref} if request_ref is not None else {})}

    @classmethod
    def _chat_payload(cls, messages, tools, kind, max_tokens, work_ref, request_ref, options) -> dict:
        if type(max_tokens) is not int or max_tokens <= 0:
            raise ValueError("max_tokens must be a positive integer: the output this call expects")
        if "allowance" in options:
            raise ValueError("a call names no allowance: the open installation envelope funds it")
        payload = {"messages": messages, "max_tokens": max_tokens, **options,
                   **cls._attribution(work_ref, request_ref)}
        if kind != "chat":
            payload["kind"] = kind
        if tools:
            payload["tools"] = tools
        return payload

    def chat(self, messages: list, tools: Optional[list] = None, kind: str = "chat", *, max_tokens: int,
             work_ref: Optional[str] = None, request_ref: Optional[str] = None, **options: Any) -> dict:
        """A chat completion on the side's pointer for `kind`: chat, or summary for summaries of its history.
        Each attempt is reserved against the open installation envelope and recorded under the side's standing
        allowance, naming `work_ref` (the work item) and `request_ref` (the inside request that caused it) when
        given. The answer's `attempts` carry each attempt's quote and `cost_usd` is measured usage at quoted prices,
        or None when unknown. Raises AllowanceRefused when nothing was dispatched because funding refused (#96)."""
        return self._call("POST", "/chat", self._chat_payload(messages, tools, kind, max_tokens, work_ref,
                                                              request_ref, options))

    def quote(self, messages: list, tools: Optional[list] = None, kind: str = "chat", *, max_tokens: int,
              work_ref: Optional[str] = None, request_ref: Optional[str] = None, **options: Any) -> dict:
        """What the same chat call would be quoted per route, and what governs it (the open envelope, the side's
        stop and hourly limits), with nothing dispatched or reserved (#96)."""
        return self._call("POST", "/quote", self._chat_payload(messages, tools, kind, max_tokens, work_ref,
                                                               request_ref, options))

    def admit_tool(self, kind: str, longest_s: float, operation: str, *, work_ref: Optional[str] = None,
                   request_ref: Optional[str] = None) -> dict:
        """Admits one specialty tool call before it runs (#96): {admission, seconds, ...}. `operation` is the
        caller's stable key for this call (its work and invocation): the same key and request return the same
        admission. Hold the call to `seconds`. Raises AllowanceRefused when the envelope, the side's stop or its
        hourly limits refuse."""
        return self._call("POST", "/tools/admit", {"kind": kind, "longest_s": longest_s, "operation": operation,
                                                   **self._attribution(work_ref, request_ref)})

    def start_tool(self, admission: int) -> dict:
        """Claims an admission for its one execution; a second start is refused."""
        return self._call("POST", "/tools/start", {"admission": admission})

    def tool_status(self, admission: int) -> dict:
        """One of this side's admissions as the server holds it, with the owner's reconciliation when there is one."""
        return self._call("POST", "/tools/status", {"admission": admission})

    def finish_tool(self, admission: int, outcome: str, usd: Optional[float] = None) -> dict:
        """known: the call is over (with its cost for a priced kind). uncertain: it may still be running; it
        stays counted until the owner reconciles it."""
        return self._call("POST", "/tools/finish", {"admission": admission, "outcome": outcome,
                                                    **({"usd": usd} if usd is not None else {})})

    def pointers(self) -> dict:
        return self._call("GET", "/pointers")

    def record_query(self, sql: str) -> dict:
        """The model doctor's read-only query of the whole model record."""
        return self._call("POST", "/record/query", {"sql": sql})

    def set_pointer(self, being: str, side: str, kind: str, route: str, fallbacks: list, reason: str,
                    asked_by: str) -> dict:
        """The model doctor's one power: a new pointer for a being's side and kind."""
        return self._call("PUT", f"/pointers/{being}/{side}", {"kind": kind, "route": route, "fallbacks": fallbacks,
                                                               "reason": reason, "asked_by": asked_by})

    def probe(self, route: str) -> dict:
        return self._call("POST", "/probe", {"route": route})

    def replay(self, call_id: int, route: str) -> dict:
        """A kept chat call sent again to another route (the model doctor only)."""
        return self._call("POST", "/replay", {"call_id": call_id, "route": route})

    def spend(self) -> dict:
        """What the caller's being has spent on models, by the model API's record."""
        return self._call("GET", "/spend")

    def image_routes(self) -> dict:
        return self._call("GET", "/image/routes")

    def image(self, prompt: str, route: Optional[str] = None, size: Optional[str] = None) -> dict:
        """One picture from words, by the caller's image pointer or a named route."""
        return self._call("POST", "/image", {"prompt": prompt, **({"route": route} if route else {}),
                                             **({"size": size} if size else {})})

    def video(self, prompt: str, route: Optional[str] = None, picture: Optional[tuple[bytes, str]] = None) -> dict:
        """One short video from words (and a first picture, for a route that takes one), with frames of it."""
        return self._call("POST", "/video", {"prompt": prompt, **({"route": route} if route else {}), **(
            {"picture": {"content_type": picture[1], "data_b64": base64.b64encode(picture[0]).decode()}}
            if picture else {})})

    def voices(self) -> dict:
        return self._call("GET", "/voices")

    def design_voice(self, description: str, sample_text: Optional[str] = None) -> dict:
        return self._call("POST", "/voices/design", {"description": description,
                                                     **({"sample_text": sample_text} if sample_text else {})})

    def keep_voice(self, preview: str, name: str, description: str) -> dict:
        return self._call("POST", "/voices/keep", {"preview": preview, "name": name, "description": description})

    def speech(self, text: str, voice: str, model: str) -> dict:
        return self._call("POST", "/speech", {"text": text, "voice": voice, "model": model})

    def sound(self, text: str, seconds: Optional[float] = None) -> dict:
        return self._call("POST", "/sound", {"text": text, **({"seconds": seconds} if seconds else {})})

    def assemble(self, parts: list, sounds: list, shape: Optional[str] = None, fit: Optional[str] = None) -> dict:
        return self._call("POST", "/assemble", {"parts": parts, "sounds": sounds, **({"shape": shape} if shape else {}),
                                                **({"fit": fit} if fit else {})})

    def hear(self, data: bytes, content_type: str) -> dict:
        """A sound's measures on a clock, and a spectrogram of it; no model listens."""
        return self._call("POST", "/hear", {"media": {"content_type": content_type,
                                                      "data_b64": base64.b64encode(data).decode()}})

    def analysis_kinds(self) -> dict:
        return self._call("GET", "/analysis/kinds")

    def analyze(self, kind: str, data: bytes, content_type: str, **options: Any) -> dict:
        """Runs one analysis kind on media, by the caller's pointer for that kind."""
        return self._call("POST", "/analyze", {"kind": kind, "media": {
            "content_type": content_type, "data_b64": base64.b64encode(data).decode()}, **options})
