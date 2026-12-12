"""OpenTimestamps calendar submission, upgrade polling, and Bitcoin confirmation verification (never counts pending as confirmed)."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlsplit

import httpx

if TYPE_CHECKING:
    from .store import WitnessStore

DEFAULT_CALENDARS = (
    "https://a.pool.opentimestamps.org/digest",
    "https://b.pool.opentimestamps.org/digest",
)

# OpenTimestamps BitcoinBlockHeaderAttestation 8-byte tag
_BTC_ATTESTATION_TAG = bytes.fromhex("0588960d73d71901")


def _read_varint(buf: bytes, offset: int) -> tuple[int, int]:
    """Decode an unsigned LEB128 varint starting at offset."""
    value = 0
    shift = 0
    pos = offset
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("OTS varint overflow")
    raise ValueError("Truncated OTS varint")


def _commitment_hex_from_bytes(raw: bytes) -> str:
    if len(raw) == 32:
        return raw.hex()
    return hashlib.sha256(raw).hexdigest()


def _calendar_origin(calendar_url: str) -> str:
    parts = urlsplit(calendar_url)
    if not parts.scheme or not parts.netloc:
        raise ValueError(f"Invalid OTS calendar URL: {calendar_url!r}")
    return f"{parts.scheme}://{parts.netloc}"


def derive_upgrade_url(proof: dict[str, Any]) -> str:
    """Derive the calendar upgrade polling URL (`/timestamp/<commitment_hex>` or explicit `upgrade_url`)."""
    explicit = proof.get("upgrade_url")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    calendar = proof.get("calendar")
    if not isinstance(calendar, str) or not calendar.strip():
        raise ValueError("OTS proof is missing both upgrade_url and calendar")
    origin = _calendar_origin(calendar.strip())
    commitment_hex = proof.get("commitment_hex")
    if not isinstance(commitment_hex, str) or not commitment_hex.strip():
        ots_b64 = proof.get("ots_b64")
        if isinstance(ots_b64, str) and ots_b64:
            raw = base64.b64decode(ots_b64, validate=True)
            commitment_hex = _commitment_hex_from_bytes(raw)
        elif isinstance(proof.get("commit_hash"), str) and proof["commit_hash"]:
            commitment_hex = proof["commit_hash"]
        else:
            raise ValueError("Cannot derive OTS commitment_hex from proof")
    return f"{origin}/timestamp/{commitment_hex.strip()}"


def _parse_ots_binary_bitcoin_attestation(payload: bytes) -> int | None:
    """Extract Bitcoin block height from a raw OTS BitcoinBlockHeaderAttestation payload if present."""
    idx = payload.find(_BTC_ATTESTATION_TAG)
    if idx < 0:
        return None
    pos = idx + len(_BTC_ATTESTATION_TAG)
    try:
        payload_len, pos = _read_varint(payload, pos)
        if payload_len <= 0 or pos + payload_len > len(payload):
            return None
        height, end_pos = _read_varint(payload, pos)
        if end_pos > pos + payload_len:
            return None
        return height
    except ValueError:
        return None


def submit_commit(
    commit_hash_hex: str,
    calendars: tuple[str, ...] = DEFAULT_CALENDARS,
    *,
    timeout_s: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Submit a 32-byte SHA-256 commit digest to OpenTimestamps calendars. Returns pending proof records."""
    digest = bytes.fromhex(commit_hash_hex)
    if len(digest) != 32:
        raise ValueError("commit_hash_hex must be 32 bytes")
    if len(calendars) < 2:
        raise ValueError("At least two OpenTimestamps calendars are required")
    proofs: list[dict[str, Any]] = []
    with httpx.Client(timeout=timeout_s, trust_env=False, transport=transport) as client:
        for url in calendars:
            resp = client.post(url, content=digest, headers={"Content-Type": "application/x-www-form-urlencoded"})
            if resp.status_code != 200 or not resp.content:
                raise RuntimeError(f"OTS calendar {url} refused digest: HTTP {resp.status_code}")
            commitment_hex = _commitment_hex_from_bytes(resp.content)
            origin = _calendar_origin(url)
            proofs.append({
                "calendar": url,
                "status": "pending",
                "commit_hash": commit_hash_hex,
                "commitment_hex": commitment_hex,
                "upgrade_url": f"{origin}/timestamp/{commitment_hex}",
                "ots_b64": base64.b64encode(resp.content).decode("ascii"),
                "btc_block_height": None,
                "btc_block_hash": None,
            })
    return proofs


def confirm_proof(
    proof: dict[str, Any],
    commit_hash_hex: str,
    *,
    btc_header_lookup: Callable[[int], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Verify whether an OTS proof is confirmed against a Bitcoin block header. Pending never passes as confirmed."""
    if proof.get("status") != "confirmed":
        return {**proof, "verified_confirmed": False}
    height = proof.get("btc_block_height")
    block_hash = proof.get("btc_block_hash")
    if type(height) is not int or height < 0 or not isinstance(block_hash, str) or not block_hash:
        return {**proof, "verified_confirmed": False}
    if btc_header_lookup is not None:
        header = btc_header_lookup(height)
        if not header or header.get("hash") != block_hash:
            return {**proof, "verified_confirmed": False}
    return {**proof, "verified_confirmed": True}


def _extract_attestation_fields(
    resp: httpx.Response,
    existing_ots_b64: str | None,
    btc_headers: dict[int, dict[str, Any]] | None,
) -> tuple[int | None, str | None, str | None]:
    """Parse completed Bitcoin attestation fields from JSON or binary OTS calendar response."""
    content = resp.content
    if not content:
        return None, None, existing_ots_b64

    content_type = resp.headers.get("content-type", "").lower()
    if "json" in content_type or content.lstrip().startswith(b"{"):
        try:
            data = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, None, existing_ots_b64
        if not isinstance(data, dict):
            return None, None, existing_ots_b64
        if data.get("status") == "pending":
            return None, None, existing_ots_b64
        height = data.get("btc_block_height")
        if height is None:
            height = data.get("block_height")
        block_hash = data.get("btc_block_hash") or data.get("block_hash")
        ots_b64 = data.get("ots_b64") or existing_ots_b64
        if type(height) is int and isinstance(block_hash, str) and block_hash:
            return height, block_hash, ots_b64
        return None, None, existing_ots_b64

    height = _parse_ots_binary_bitcoin_attestation(content)
    if height is None:
        return None, None, existing_ots_b64
    block_hash = resp.headers.get("x-btc-block-hash")
    if not block_hash and btc_headers is not None:
        hdr = btc_headers.get(height)
        if isinstance(hdr, dict) and isinstance(hdr.get("hash"), str):
            block_hash = hdr["hash"]
    upgraded_b64 = base64.b64encode(content).decode("ascii")
    return height, block_hash, upgraded_b64


def upgrade_proof(
    proof: dict[str, Any],
    *,
    timeout_s: float = 10.0,
    transport: httpx.BaseTransport | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
    commit_hash_hex: str | None = None,
) -> dict[str, Any]:
    """Poll the OTS calendar upgrade endpoint for a pending proof.

    HTTP 404/202 (and any unverified or malformed payload) keep the proof in
    `"status": "pending"` and NEVER promote it to `"confirmed"`.
    When a completed Bitcoin attestation payload is returned, it is verified via
    `confirm_proof(...)` before marking `"status": "confirmed"`.
    """
    commit_hash = commit_hash_hex or str(proof.get("commit_hash") or "")
    lookup = (lambda h: btc_headers.get(h)) if btc_headers is not None else None

    if proof.get("status") == "confirmed":
        checked = confirm_proof(proof, commit_hash, btc_header_lookup=lookup)
        if checked["verified_confirmed"]:
            return dict(proof)
        return {
            **proof,
            "status": "pending",
            "btc_block_height": None,
            "btc_block_hash": None,
        }

    url = derive_upgrade_url(proof)
    pending_result = {
        **proof,
        "status": "pending",
        "upgrade_url": url,
        "btc_block_height": None,
        "btc_block_hash": None,
    }

    try:
        with httpx.Client(timeout=timeout_s, trust_env=False, transport=transport) as client:
            resp = client.get(
                url,
                headers={"Accept": "application/vnd.opentimestamps.v1, application/json"},
            )
    except httpx.HTTPError as exc:
        pending_result["last_upgrade_error"] = str(exc)
        return pending_result

    if resp.status_code in (202, 404):
        pending_result.pop("last_upgrade_error", None)
        return pending_result

    if resp.status_code != 200:
        pending_result["last_upgrade_error"] = f"HTTP {resp.status_code}"
        return pending_result

    height, block_hash, upgraded_b64 = _extract_attestation_fields(
        resp, proof.get("ots_b64"), btc_headers
    )
    if type(height) is not int or not isinstance(block_hash, str) or not block_hash:
        pending_result["last_upgrade_error"] = "Incomplete Bitcoin attestation payload"
        return pending_result

    candidate = {
        **proof,
        "status": "confirmed",
        "upgrade_url": url,
        "ots_b64": upgraded_b64,
        "btc_block_height": height,
        "btc_block_hash": block_hash,
    }
    candidate.pop("last_upgrade_error", None)

    verified = confirm_proof(candidate, commit_hash, btc_header_lookup=lookup)
    if not verified["verified_confirmed"]:
        pending_result["last_upgrade_error"] = "Bitcoin header verification failed"
        return pending_result

    candidate["upgraded_at"] = datetime.now(timezone.utc).isoformat()
    return candidate


def upgrade_pending_proofs(
    store: WitnessStore,
    *,
    timeout_s: float = 10.0,
    transport: httpx.BaseTransport | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Poll calendars for all pending OTS proofs in `store` and persist confirmed upgrades."""
    all_proofs = store.load_ots_proofs()
    checked = 0
    upgraded = 0
    still_pending = 0
    already_confirmed = 0
    commits_updated: list[str] = []

    for commit_hash, proofs in all_proofs.items():
        updated_list: list[dict[str, Any]] = []
        changed = False
        for proof in proofs:
            if proof.get("status") == "confirmed":
                already_confirmed += 1
                updated_list.append(proof)
                continue
            checked += 1
            new_proof = upgrade_proof(
                proof,
                timeout_s=timeout_s,
                transport=transport,
                btc_headers=btc_headers,
                commit_hash_hex=commit_hash,
            )
            if new_proof.get("status") == "confirmed":
                upgraded += 1
            else:
                still_pending += 1
            if new_proof != proof:
                changed = True
            updated_list.append(new_proof)
        if changed:
            store.save_ots_proofs(commit_hash, updated_list)
            commits_updated.append(commit_hash)

    return {
        "checked": checked,
        "upgraded": upgraded,
        "still_pending": still_pending,
        "already_confirmed": already_confirmed,
        "commits_updated": commits_updated,
    }
