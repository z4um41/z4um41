"""Pre-pickup predictive arrival engine for ZAUM Face.

Before speaking the first word on an incoming call, ZAUM forms an explicit,
falsifiable prediction about:
  - who is likely calling (with quantifiable confidence & signal breakdown),
  - what they are likely calling about (without disclosing private state before auth),
  - how they are likely to respond to our natural, zero-preamble greeting.

Caller ID *never* authenticates on its own: confidence is strictly capped below 1.0
until verified. Predictions are logged to `predictions.jsonl` so outcomes can be
scored (Brier score / hit rate) over time.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
from typing import Any, Mapping

# Explicit signal weights (kept in one place; caller ID alone never reaches auth).
SIGNAL_WEIGHTS: dict[str, float] = {
    "caller_id_owner_match": 0.45,
    "caller_id_contact_match": 0.40,
    "stir_verstat_a": 0.20,
    "recent_call_24h": 0.12,
    "same_region": 0.08,
}
MAX_PRE_AUTH_CONFIDENCE = 0.85


@dataclass
class CallPrediction:
    prediction_id: str
    ts: str
    call_sid: str
    predicted_caller_tier: str  # "likely_owner" | "known_contact" | "unknown"
    predicted_caller_label: str | None
    confidence: float
    signals: dict[str, float] = field(default_factory=dict)
    predicted_topics: list[str] = field(default_factory=list)
    expected_responses: list[str] = field(default_factory=list)
    pressing_item: str | None = None
    greeting: str = "Hey."
    auth_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _norm_phone(num: str | None) -> str:
    if not num:
        return ""
    digits = "".join(ch for ch in str(num) if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def _predictions_path(memory_dir: str | Path | None = None) -> Path:
    base = Path(memory_dir or os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))
    return base / "predictions.jsonl"


def _load_recent_context(memory_dir: str | Path | None) -> tuple[list[str], float | None]:
    """Extract safe, compact topic hints and hours since last turn from `turns.jsonl`."""
    if memory_dir is None:
        return [], None
    turns_path = Path(memory_dir) / "turns.jsonl"
    if not turns_path.is_file():
        return [], None
    recent_user: list[str] = []
    last_ts: datetime | None = None
    try:
        lines = turns_path.read_text(encoding="utf-8").splitlines()[-12:]
        for line in lines:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            ts_raw = row.get("timestamp")
            if isinstance(ts_raw, str) and ts_raw:
                try:
                    last_ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                except ValueError:
                    pass
            if row.get("role") == "user" and row.get("text"):
                txt = str(row["text"]).strip()
                if txt:
                    recent_user.append(txt[:80])
    except (OSError, json.JSONDecodeError):
        return [], None
    hours_since: float | None = None
    if last_ts is not None:
        hours_since = max(0.0, (datetime.now(timezone.utc) - last_ts).total_seconds() / 3600.0)
    return recent_user[-3:], hours_since


def choose_natural_greeting(
    *,
    predicted_caller_tier: str,
    confidence: float,
    first_name: str | None = None,
    pressing_item: str | None = None,
    auth_verified: bool = False,
) -> str:
    """Return a brief, human, zero-preamble greeting.

    Never reveals sensitive owner info or presumes full identity prior to auth.
    """
    if auth_verified and first_name and pressing_item:
        return f"Hey {first_name} — quick thing before we jump in: {pressing_item}"
    if auth_verified and first_name:
        return f"Hey {first_name}."
    if predicted_caller_tier == "known_contact" and confidence >= 0.55 and first_name:
        return f"Hey {first_name}."
    if predicted_caller_tier == "likely_owner" and confidence >= 0.60:
        return "Hey."
    return "Hey, what's up?"


def predict_call_arrival(
    call_metadata: Mapping[str, Any] | None = None,
    *,
    owner_numbers: tuple[str, ...] | list[str] = (),
    known_contacts: Mapping[str, str] | None = None,
    expected_region: str | None = None,
    pressing_item: str | None = None,
    auth_verified: bool = False,
    memory_dir: str | Path | None = None,
    persist: bool = True,
) -> CallPrediction:
    """Build (and optionally log) a pre-pickup prediction before the first spoken word."""
    meta = dict(call_metadata or {})
    caller_norm = _norm_phone(meta.get("From"))
    call_sid = str(meta.get("CallSid") or "")
    stir = str(meta.get("StirVerstat") or "").strip().upper()
    from_state = str(meta.get("FromState") or "").strip().upper()

    signals: dict[str, float] = {}
    tier = "unknown"
    label: str | None = None

    owner_norms = {_norm_phone(n) for n in owner_numbers if _norm_phone(n)}
    contact_map = {_norm_phone(k): str(v).strip() for k, v in (known_contacts or {}).items() if _norm_phone(k)}

    if caller_norm and caller_norm in owner_norms:
        tier = "likely_owner"
        signals["caller_id_owner_match"] = SIGNAL_WEIGHTS["caller_id_owner_match"]
    elif caller_norm and caller_norm in contact_map:
        tier = "known_contact"
        label = contact_map[caller_norm]
        signals["caller_id_contact_match"] = SIGNAL_WEIGHTS["caller_id_contact_match"]

    if stir.startswith("TN-VALIDATION-PASSED-A"):
        signals["stir_verstat_a"] = SIGNAL_WEIGHTS["stir_verstat_a"]

    recent_topics, hours_since = _load_recent_context(memory_dir if tier == "likely_owner" else None)
    if tier == "likely_owner" and hours_since is not None and hours_since <= 24.0:
        signals["recent_call_24h"] = SIGNAL_WEIGHTS["recent_call_24h"]

    if expected_region and from_state and from_state == expected_region.strip().upper():
        signals["same_region"] = SIGNAL_WEIGHTS["same_region"]

    raw_conf = sum(signals.values())
    confidence = round(min(MAX_PRE_AUTH_CONFIDENCE, raw_conf) if not auth_verified else min(1.0, raw_conf), 3)

    if tier == "likely_owner":
        predicted_topics = recent_topics or ["follow_up", "check_in"]
        expected_responses = [
            "jumps straight into continuing the previous thread",
            "asks for a quick status or verification step",
            "raises a new task or question",
        ]
    elif tier == "known_contact":
        predicted_topics = ["relay_message", "check_availability"]
        expected_responses = [
            "states why they are calling",
            "asks to pass along a note",
        ]
    else:
        predicted_topics = ["general_inquiry", "introduction"]
        expected_responses = [
            "introduces themselves or asks who this is",
            "states what they need",
        ]

    # Only include a first name in the greeting for known contacts or verified owner (no owner leak before auth).
    greeting_name = label.split()[0] if (label and (tier == "known_contact" or auth_verified)) else None
    safe_pressing = pressing_item if auth_verified else None
    greeting = choose_natural_greeting(
        predicted_caller_tier=tier,
        confidence=confidence,
        first_name=greeting_name,
        pressing_item=safe_pressing,
        auth_verified=auth_verified,
    )

    pred = CallPrediction(
        prediction_id=f"pred-{secrets.token_hex(6)}",
        ts=_utc_now(),
        call_sid=call_sid,
        predicted_caller_tier=tier,
        predicted_caller_label=label,
        confidence=confidence,
        signals=signals,
        predicted_topics=predicted_topics,
        expected_responses=expected_responses,
        pressing_item=safe_pressing,
        greeting=greeting,
        auth_verified=auth_verified,
    )
    if persist and memory_dir is not None:
        try:
            path = _predictions_path(memory_dir)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({**pred.to_dict(), "outcome": None}, separators=(",", ":")) + "\n")
        except OSError as exc:
            print(f"zaum.predictor warning: failed to write prediction: {exc}", flush=True)
    return pred


def record_prediction_outcome(
    prediction_id: str,
    *,
    actual_caller_tier: str,
    actual_topic: str = "",
    memory_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Score a logged prediction against the actual call outcome (computes Brier error)."""
    path = _predictions_path(memory_dir)
    if not path.is_file():
        raise FileNotFoundError(f"predictions log not found: {path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    updated_record: dict[str, Any] | None = None
    out_lines: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("prediction_id") == prediction_id:
            hit = 1.0 if row.get("predicted_caller_tier") == actual_caller_tier else 0.0
            conf = float(row.get("confidence") or 0.0)
            row["outcome"] = {
                "recorded_at": _utc_now(),
                "actual_caller_tier": actual_caller_tier,
                "actual_topic": actual_topic,
                "caller_hit": bool(hit),
                "brier_error": round((conf - hit) ** 2, 4),
            }
            updated_record = row
        out_lines.append(json.dumps(row, separators=(",", ":")))
    if updated_record is None:
        raise KeyError(f"prediction not found: {prediction_id}")
    path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return updated_record
