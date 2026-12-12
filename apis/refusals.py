"""Every refused request, counted by API and cause with its source address (private-api-edge 2.1).

One line per refusal on the process's stderr, so journald keeps it under the API's unit, and
services/refusal_exporter sends it to home-ops, which counts it and alerts the human. The line carries the API,
the cause, the caller's address and the UTC second, and nothing from the request."""
from __future__ import annotations

import ipaddress
import json
import sys
from datetime import datetime, timezone

CAUSES = frozenset({"unknown_key", "bad_signature", "replayed_nonce", "stale_timestamp", "revoked_token",
                    "unknown_token", "malformed", "no_grant", "wrong_host", "expired_token"})
PREFIX = "zaum.refusal "


def line(api: str, cause: str, source: str, at: datetime) -> str:
    if cause not in CAUSES:
        raise ValueError(f"unknown refusal cause {cause!r}")
    ipaddress.ip_address(source)
    return PREFIX + json.dumps({"api": api, "cause": cause, "source": source,
                                "at": at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                               separators=(",", ":"))


def denied(api: str, request, response):
    """Passes a handler's response through, recording a no_grant refusal when it denies an authenticated caller
    (403): a caller probing what it may not reach is counted like one whose signature fails."""
    if response.status_code == 403:
        record(api, "no_grant", request)
    return response


def record(api: str, cause: str, request) -> None:
    """Writes the refusal line for this request. A request with no peer address is an error, not a blank."""
    if request.client is None:
        raise RuntimeError("a refused request has no peer address")
    print(line(api, cause, request.client.host, datetime.now(timezone.utc)), file=sys.stderr, flush=True)
