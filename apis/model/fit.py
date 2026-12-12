"""Each route's context fit, measured on the final payload before dispatch (#95, #96).

A route is dispatched only when a pinned accounting profile for that exact route measures the request and finds
room for its input and all of max_tokens in the route's window. Every candidate route is measured on its own: the
primary and each fallback. A route without a profile, a payload the profile can't render, or a request that
doesn't fit is refused before any reservation or call; nothing is truncated and no other route's window stands in.

Profiles come from the manifest named by installation.json model_api.fit_profiles:
  {"<route>": {"directory": "...", "hashes": {"tokenizer.json": "<sha256>", ...}, "window_tokens": N,
               "source": "where the window and rendering rule were verified",
               "response_format_source": "optional: where the route's json_schema handling was verified"}}
A route without response_format_source can't measure a response format, so a request with one isn't sent to it.
Each is a context_window.LocalChatWindow over hash-pinned local tokenizer and template files.
"""
from __future__ import annotations

import json
from pathlib import Path



class Unfit(Exception):
    """The route can't take this request as it is: no profile (`no_profile`), a payload its profile can't render
    (`unrenderable`), or input plus max_tokens beyond its window (`overflow`). Not a budget refusal: the request
    may fit after compaction or on another route. `accounting` is the measurement when there was one."""

    def __init__(self, cause: str, message: str, accounting=None):
        super().__init__(message)
        self.cause, self.accounting = cause, accounting

    def entry(self) -> dict:
        return {"unfit": self.cause, "error": str(self), "fit": self.accounting}


def load(manifest_path) -> dict:
    """route -> profile, from the manifest. A malformed manifest or artifact fails loudly at startup."""
    from context_window import LocalChatWindow
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("fit_profiles manifest must map routes to profiles")
    return {route: LocalChatWindow(p["directory"], p["hashes"], route=route, window_tokens=p["window_tokens"],
                                   source=p["source"], response_format_source=p.get("response_format_source"))
            for route, p in manifest.items()}


def check(profiles: dict, route: str, payload: dict) -> dict:
    """The route's measurement of this payload, or Unfit."""
    profile = profiles.get(route)
    if profile is None:
        raise Unfit("no_profile", f"route {route} has no verified accounting profile; its fit can't be measured, "
                    "so it isn't sent")
    try:
        accounting = profile.measure(payload)
    except Exception as e:  # a profile's refusal or a template that can't render this payload: the route can't take it
        raise Unfit("unrenderable", f"route {route} can't measure this request: {type(e).__name__}: {e}") from e
    if not accounting["fits"]:
        raise Unfit("overflow", f"route {route}: {accounting['input_tokens']} input + {accounting['output_tokens']} "
                    f"output tokens exceed its {accounting['window_tokens']}-token window", accounting)
    return accounting
