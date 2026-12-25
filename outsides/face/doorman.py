"""Structurally isolated Doorman & living answering machine for unauthenticated PSTN callers.

Core security invariants:
  1. Caller ID is NEVER trusted as authentication. Even if `From` matches an owner phone
     number, `classify_caller()` returns `auth_tier = "doorman"` with `claimed_owner = True`
     until MFA succeeds via `PotsAuthPolicy`.
  2. `build_doorman_context()` receives ZERO owner dossier, ZERO memory graph, ZERO
     situational awareness, ZERO reports feed, and ZERO owner tools (`tools = []`).
  3. Obvious spam/robocalls are screened out before spending any LLM tokens.
  4. All tunables live explicitly in `beings/face/runtime.json`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import runtime_config
from outsides.face.pots import PotsAuthError, PotsAuthPolicy

_NON_DIGIT_RE = re.compile(r"[^0-9+]")


def load_face_doorman_config() -> dict[str, Any]:
    """Load and fail-loud validate `beings/face/runtime.json` doorman settings."""
    root = runtime_config.being("face")
    cfg = root.get("doorman")
    if not isinstance(cfg, dict):
        raise ValueError("beings/face/runtime.json missing 'doorman' object")
    required = (
        "greeting",
        "max_output_tokens",
        "pin_max_attempts",
        "pin_gather_timeout_s",
        "owner_gather_timeout_s",
        "spam_keywords",
    )
    missing = [k for k in required if k not in cfg]
    if missing:
        raise ValueError(f"beings/face/runtime.json doorman missing required keys: {missing}")
    if type(cfg["max_output_tokens"]) is not int or cfg["max_output_tokens"] <= 0:
        raise ValueError("doorman.max_output_tokens must be a positive integer")
    if type(cfg["pin_max_attempts"]) is not int or cfg["pin_max_attempts"] <= 0:
        raise ValueError("doorman.pin_max_attempts must be a positive integer")
    return dict(cfg)


def normalize_phone(number: str | None) -> str:
    raw = _NON_DIGIT_RE.sub("", (number or "").strip())
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    return raw


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class CallerIdentity:
    """Result of classifying an incoming PSTN caller. Never grants `owner` from Caller ID."""

    caller_number: str
    auth_tier: str = "doorman"  # "doorman" | "contact" | "owner" (only after MFA!)
    claimed_owner: bool = False
    contact_name: str | None = None
    relay_note: str | None = None
    blocked_spam: bool = False


@dataclass
class DoormanDirectory:
    """Explicit owner-published allowlist for answering-machine callers.

    Lives separately from `owner_dossier.json` and private memory so the Doorman
    never even opens sensitive owner files.
    """

    owner_numbers: frozenset[str] = field(default_factory=frozenset)
    blocked_numbers: frozenset[str] = field(default_factory=frozenset)
    contacts: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> DoormanDirectory:
        if not path.is_file():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid doorman directory at {path}")
        owners = frozenset(normalize_phone(n) for n in (raw.get("owner_numbers") or []) if normalize_phone(n))
        blocked = frozenset(normalize_phone(n) for n in (raw.get("blocked_numbers") or []) if normalize_phone(n))
        contacts: dict[str, dict[str, str]] = {}
        for num, meta in (raw.get("contacts") or {}).items():
            norm = normalize_phone(num)
            if norm and isinstance(meta, dict):
                contacts[norm] = {
                    "name": str(meta.get("name") or "").strip(),
                    "relay_note": str(meta.get("relay_note") or "").strip(),
                }
        return cls(owner_numbers=owners, blocked_numbers=blocked, contacts=contacts)


def classify_caller(caller_number: str | None, directory: DoormanDirectory) -> CallerIdentity:
    """Classify an incoming PSTN number. NEVER promotes to `auth_tier='owner'`."""
    norm = normalize_phone(caller_number)
    if norm and norm in directory.blocked_numbers:
        return CallerIdentity(caller_number=norm, auth_tier="doorman", blocked_spam=True)
    if norm and norm in directory.owner_numbers:
        # Caller ID is trivially spoofable: mark claim, stay in unauthenticated `doorman` tier.
        return CallerIdentity(caller_number=norm, auth_tier="doorman", claimed_owner=True)
    contact = directory.contacts.get(norm) if norm else None
    if contact:
        return CallerIdentity(
            caller_number=norm,
            auth_tier="contact",
            contact_name=contact.get("name") or None,
            relay_note=contact.get("relay_note") or None,
        )
    return CallerIdentity(caller_number=norm, auth_tier="doorman")


def is_likely_spam(transcript: str, config: Mapping[str, Any]) -> bool:
    """Cheap zero-LLM spam screen before spending model tokens."""
    low = (transcript or "").strip().lower()
    if not low:
        return False
    for kw in config.get("spam_keywords") or ():
        phrase = str(kw).strip().lower()
        if phrase and phrase in low:
            return True
    return False


def build_doorman_context(identity: CallerIdentity, config: Mapping[str, Any]) -> dict[str, Any]:
    """Assemble the strictly isolated prompt & empty tool surface for unauthenticated callers.

    Never reads owner dossier, conversation history, memory graph, situational awareness,
    reports feed, or any owner tool.
    """
    if identity.auth_tier == "owner":
        raise ValueError("Use PersonalFaceBrain for authenticated owner sessions, not Doorman context")
    lines = [
        "You are the living answering machine for this phone line.",
        "The caller is NOT authenticated as the owner.",
        "You have ZERO access to the owner's private memories, emails, calendar, records, or tools.",
        "Do NOT claim to know private details about the owner.",
        "Be brief, warm, and helpful: ask who is calling, why they are calling, and whether they want to leave a message or callback number.",
        "If the caller claims to be the owner, direct them to press star to verify with their PIN before accessing their account.",
    ]
    if identity.contact_name:
        lines.append(f"Caller directory label (unverified Caller ID): {identity.contact_name}.")
    if identity.relay_note:
        lines.append(f"Owner-approved public note to relay to this caller: {identity.relay_note}")
    return {
        "auth_tier": identity.auth_tier,
        "system_prompt": "\n".join(lines),
        "tools": [],
        "max_output_tokens": int(config["max_output_tokens"]),
        "greeting": str(config["greeting"]),
    }


def record_visitor_message(
    messages_path: Path,
    *,
    identity: CallerIdentity,
    summary: str,
    callback_number: str | None = None,
    urgent: bool = False,
) -> dict[str, Any]:
    """Append a structured answering-machine message to `visitors/messages.jsonl`."""
    record = {
        "received_at": _utc_now(),
        "caller_number": identity.caller_number,
        "contact_name": identity.contact_name,
        "claimed_owner": identity.claimed_owner,
        "auth_tier": identity.auth_tier,
        "callback_number": normalize_phone(callback_number) if callback_number else identity.caller_number,
        "urgent": bool(urgent),
        "summary": summary.strip(),
    }
    messages_path.parent.mkdir(parents=True, exist_ok=True)
    with messages_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def promote_to_owner(
    identity: CallerIdentity,
    *,
    candidate_pin: str,
    policy: PotsAuthPolicy,
    on_auth_attempt: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[CallerIdentity, dict[str, Any]]:
    """Verify MFA PIN via `PotsAuthPolicy` before promoting a PSTN caller to `auth_tier='owner'`."""
    try:
        result = policy.verify_pin(candidate_pin)
    except PotsAuthError as exc:
        event = {
            "kind": "auth_validation",
            "outcome": "locked",
            "provider": "pots",
            "caller_number": identity.caller_number,
            "claimed_owner": identity.claimed_owner,
            "detail": exc.detail,
            "occurred_at": _utc_now(),
        }
        if on_auth_attempt is not None:
            on_auth_attempt(event)
        raise

    ok = bool(result.get("authenticated"))
    event = {
        "kind": "auth_validation",
        "outcome": "ok" if ok else "denied",
        "provider": "pots",
        "caller_number": identity.caller_number,
        "claimed_owner": identity.claimed_owner,
        "occurred_at": _utc_now(),
    }
    if on_auth_attempt is not None:
        on_auth_attempt(event)

    if not ok:
        return identity, result
    promoted = CallerIdentity(
        caller_number=identity.caller_number,
        auth_tier="owner",
        claimed_owner=identity.claimed_owner,
        contact_name=identity.contact_name,
        relay_note=None,
    )
    return promoted, result
