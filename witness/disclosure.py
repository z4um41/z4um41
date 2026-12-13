"""Selective disclosure exporter: reveals one entry, its salt, and its Merkle path without leaking sibling content."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any

from .store import WitnessStore, canonical_json

VALID_ATTESTATION_TIERS = frozenset({"self_reported", "device_signed", "third_party"})


def _parse_iso_utc(raw: str, field_name: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Unobserved interval '{field_name}' must be a non-empty ISO-8601 string")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO-8601 timestamp for '{field_name}': {raw!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_attestation(attestation: Any) -> dict[str, Any]:
    if not isinstance(attestation, dict):
        raise ValueError("attestation must be a dict with 'tier' and 'attester'")
    allowed_keys = {"tier", "attester"}
    extra = set(attestation) - allowed_keys
    if extra:
        raise ValueError(f"Unexpected attestation fields: {sorted(extra)}")
    tier = attestation.get("tier")
    if tier not in VALID_ATTESTATION_TIERS:
        raise ValueError(f"Invalid attestation tier: {tier!r}")
    attester = attestation.get("attester")
    if attester is not None:
        if not isinstance(attester, str) or not attester.strip():
            raise ValueError("attestation 'attester' must be a non-empty string or None")
        attester = attester.strip()
    if tier == "third_party" and not attester:
        raise ValueError("Attestation tier 'third_party' requires a named 'attester'")
    if tier == "self_reported" and attester is not None:
        raise ValueError("Attestation tier 'self_reported' must not specify a third-party 'attester'")
    return {"tier": tier, "attester": attester}


def infer_attestation(entry: dict[str, Any]) -> dict[str, Any]:
    kind = entry.get("kind")
    body = entry.get("body")
    if kind == "soma_observation" and isinstance(body, dict) and "device_signature_b64" in body:
        obs = body.get("observation")
        device_id = obs.get("device_id") if isinstance(obs, dict) else None
        attester = device_id.strip() if isinstance(device_id, str) and device_id.strip() else None
        return {"tier": "device_signed", "attester": attester}
    if kind == "signin_receipt" and isinstance(body, dict):
        issuer = body.get("issuer")
        if isinstance(issuer, str) and issuer.strip():
            return {"tier": "third_party", "attester": issuer.strip()}
    return {"tier": "self_reported", "attester": None}


def normalize_unobserved_intervals(intervals: Any) -> list[dict[str, str]]:
    if intervals is None:
        return []
    if not isinstance(intervals, list):
        raise ValueError("unobserved_intervals must be a list of {start, end, reason} dicts")
    normalized: list[dict[str, str]] = []
    for item in intervals:
        if not isinstance(item, dict):
            raise ValueError("Each unobserved interval must be a dict")
        if set(item) != {"start", "end", "reason"}:
            raise ValueError("Each unobserved interval must have exact keys: start, end, reason")
        start_raw = item["start"]
        end_raw = item["end"]
        reason = item["reason"]
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Unobserved interval 'reason' must be a non-empty string")
        start_dt = _parse_iso_utc(start_raw, "start")
        end_dt = _parse_iso_utc(end_raw, "end")
        if end_dt < start_dt:
            raise ValueError("Unobserved interval 'end' must not precede 'start'")
        normalized.append({
            "start": start_raw.strip(),
            "end": end_raw.strip(),
            "reason": reason.strip(),
        })
    return normalized


def infer_unobserved_intervals(entry: dict[str, Any]) -> list[dict[str, str]]:
    if entry.get("kind") != "soma_observation":
        return []
    body = entry.get("body")
    if not isinstance(body, dict):
        return []
    obs = body.get("observation")
    if not isinstance(obs, dict):
        return []
    person = obs.get("person_state")
    if not isinstance(person, dict) or person.get("status") != "unobserved":
        return []
    unobserved_since = person.get("unobserved_since")
    recorded_at = obs.get("recorded_at")
    if not isinstance(unobserved_since, str) or not isinstance(recorded_at, str):
        return []
    coupling = obs.get("coupling_state")
    mode = coupling.get("mode") if isinstance(coupling, dict) else None
    reason = f"device_separated:{mode}" if isinstance(mode, str) and mode else "device_separated"
    try:
        return normalize_unobserved_intervals([{"start": unobserved_since, "end": recorded_at, "reason": reason}])
    except ValueError:
        return []


def disclosure_metadata_payload(
    commit_hash: str,
    slot_index: int,
    attestation: dict[str, Any],
    unobserved_intervals: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "commit_hash": commit_hash,
        "slot_index": slot_index,
        "attestation": attestation,
        "unobserved_intervals": unobserved_intervals,
    }


def export_disclosure(
    store: WitnessStore,
    kind: str,
    record_id: str,
    *,
    attestation: dict[str, Any] | None = None,
    unobserved_intervals: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    key = f"{kind}__{record_id}".replace("/", "_")
    rec_path = store.records_dir / f"{key}.json"
    if not rec_path.is_file():
        raise FileNotFoundError(f"No witnessed record for {kind}:{record_id}")
    meta = json.loads(rec_path.read_text(encoding="utf-8"))
    commit = store.read_commit(meta["commit_hash"])
    ots_proofs = store.load_ots_proofs().get(meta["commit_hash"], [])

    resolved_attestation = (
        normalize_attestation(attestation)
        if attestation is not None
        else infer_attestation(meta["entry"])
    )
    resolved_intervals = (
        normalize_unobserved_intervals(unobserved_intervals)
        if unobserved_intervals is not None
        else infer_unobserved_intervals(meta["entry"])
    )
    meta_payload = disclosure_metadata_payload(
        commit["commit_hash"],
        meta["slot_index"],
        resolved_attestation,
        resolved_intervals,
    )
    meta_sig = store._private_key.sign(canonical_json(meta_payload).encode("utf-8"))

    return {
        "version": 1,
        "entry": meta["entry"],
        "salt": meta["salt"],
        "slot_index": meta["slot_index"],
        "tree_path": meta["tree_path"],
        "commit_hash": commit["commit_hash"],
        "commit_body": commit["commit_body"],
        "signature_b64": commit["signature_b64"],
        "witness_pubkey_pem": commit["witness_pubkey_pem"],
        "ots_proofs": ots_proofs,
        "attestation": resolved_attestation,
        "unobserved_intervals": resolved_intervals,
        "disclosure_signature_b64": base64.b64encode(meta_sig).decode("ascii"),
    }
