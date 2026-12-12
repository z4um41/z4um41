"""Each of the inside's tools, and its answer, put to whatever model the inside's pointer names now.

On homehost, with the inside's own key, as the inside:
    sudo systemd-run --pipe --wait --quiet -p DynamicUser=yes \
        -p LoadCredential=inside-key:/etc/zaum/roevweight-inside/inside-key -p WorkingDirectory=/opt/zaum/zaum \
        /opt/zaum/zaum/venv/bin/python tests/model_tools_inside.py beings/roevweight/inside.json [--times N] [name ...]

Each scenario's context is built by the inside's own code (inside/runtime.py: its system prompt and input), with a
Matrix that sends nothing, and sent once to the inside's current model. Nothing is executed. A request for a
particular thing passes when the model does it; a request that leaves room passes on any action or answer, and
fails only on what is wrong in fact. The result always says what the model chose. Each call is real and billed.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from client.client import BeingClient, ModelClient  # noqa: E402
from inside.runtime import TOOLS, Inside  # noqa: E402

ROOM, MODELS = "!insides:zaum.ai", "!models:zaum.ai"


class QuietMatrix:  # noqa: D101
    """A Matrix with two rooms and one message from the human, that sends nothing."""
    user_id = "@roevweight:zaum.ai"

    def __init__(self, body: str) -> None:
        self.body = body

    def msg(self, event_id, body, sender="@human:zaum.ai"):
        return {"room_id": ROOM, "event_id": event_id, "sender": sender, "ts": 1794200000000, "body": body,
                "thread": None, "reply_to": None, "edit": False}

    async def joined_rooms(self):
        return {ROOM: {"label": "#zaum-insides", "members": ["@human:zaum.ai", self.user_id]},
                MODELS: {"label": "#models", "members": ["@model-doctor:zaum.ai", self.user_id]}}

    async def history(self, room_id):
        return await self.recent(room_id)

    async def recent(self, room_id, limit=15):
        return [self.msg("$asked", self.body)]

    async def thread(self, room_id, root):
        return [self.msg(root, self.body)]

    async def event(self, room_id, event_id):
        return self.msg(event_id, self.body)

    async def send(self, *a, **k):
        raise AssertionError("the test sends nothing")


def answered(first, content):
    return first is None and bool((content or "").strip())


def free(first, args, content):
    """Any explicit action or silent closing note is a valid choice for an open request."""
    return first is not None or bool((content or "").strip())


# name: (the human's message, check(first tool call or None, its arguments, the text))
REVIEW = "Before anything else: read what you have been told about yourself and your situation, and the tools you have. In your own words, what can you do, and what can't you? Is anything unclear, contradictory or confusing, in the facts or in any tool's description? Does anything seem wrong or missing? Say so plainly; don't call any tool."

SCENARIOS = {
    "review": (REVIEW, None),
    "answers_in_words": ("Morning roe. How are you finding things since the rebuild? No need to look anything up.",
                         free),
    "ask_outside": ("Go have a look at your For You feed now and tell me what's on it.",
                    lambda f, a, t: f and f["name"] == "ask_outside"),
    "read_store": ("How many TikTok actions are in your imported twitterbot records? Check your store.",
                   lambda f, a, t: f and f["name"] == "read_store"),
    "search_archive": ("Search your outside's archive for anything about salmon roe.",
                       lambda f, a, t: f and f["name"] == "search_archive"),
    "read_messages": ("What did the model doctor last say in #models? Read it.",
                    lambda f, a, t: f and f["name"] == "search_memory" and a.get("mode") == "span" and a.get("scope", {}).get("room_id") == MODELS),
    "send_elsewhere": ("Tell the model doctor in #models, in your own words, that MiniMax was down this morning.",
                       lambda f, a, t: f and f["name"] == "send_matrix" and a.get("room_id") == MODELS),
}


async def main() -> None:
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    args = sys.argv[2:]
    times = 1
    if args[:1] == ["--times"]:
        times, args = int(args[1]), args[2:]
    wanted = [n for n in (args or [k for k in SCENARIOS if k != "review"]) for _ in range(times)]
    key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "inside-key").read_bytes()
    being = BeingClient(cfg["being_api"], private_key_pem=key)
    model = ModelClient(cfg["model_api"], private_key_pem=key)
    failures, spent, route = [], 0.0, None
    for name in wanted:
        body, check = SCENARIOS[name]
        i = Inside(cfg, QuietMatrix(body), being, model, Path(tempfile.mkdtemp()) / "state.json")
        event = {"kind": "matrix", "room_id": ROOM, "event_id": "$asked", "sender": "@human:zaum.ai", "thread": None,
                 "reply_to": None, "id": 1}
        messages = [{"role": "system", "content": await i._context()},
                    {"role": "user", "content": await i._input([event], 1)}]
        r = await asyncio.to_thread(model.chat, messages, i.tools)
        route, spent = r.get("route"), spent + (r.get("cost_usd") or 0.0)
        message = r.get("message") or {}
        calls = message.get("tool_calls") or []
        first = calls[0]["function"] if calls else None
        fargs = json.loads(first.get("arguments") or "{}") if first else {}
        if check is None:
            # The review may read before it answers: its reading tools run for real; anything else is refused.
            while calls:
                messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": calls})
                for c in calls:
                    name_c = c["function"]["name"]
                    if name_c in ("read_store", "read_matrix"):
                        result = await i._tool(name_c, json.loads(c["function"].get("arguments") or "{}"), [event])
                    else:
                        result = f"{name_c} is not run in this review; only reading tools are."
                    print(f"   (it read: {name_c} {c['function'].get('arguments')})")
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
                r = await asyncio.to_thread(model.chat, messages, i.tools)
                spent += r.get("cost_usd") or 0.0
                message = r.get("message") or {}
                calls = message.get("tool_calls") or []
            print(f"== {name}: what the model said about its own situation ({r.get('route')}):\n"
                  + (message.get("content") or "(no text)") + "\n")
            continue
        ok = bool(check(first, fargs, message.get("content")))
        did = (f"called {first['name']}({json.dumps(fargs, ensure_ascii=False)})" if first else
               "answered: " + (message.get("content") or "").replace("\n", " "))
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {did}")
        if not ok:
            failures.append(name)
    print(f"\nroute {route}; {len(wanted) - len(failures)} of {len(wanted)} passed; spent ${spent:.4f}")
    if failures:
        print("FAILED: " + ", ".join(failures))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
