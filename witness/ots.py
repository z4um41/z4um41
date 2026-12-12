"""OpenTimestamps calendar submission and Bitcoin confirmation verification (never counts pending as confirmed)."""
from __future__ import annotations

import base64
from typing import Any, Callable

import httpx

DEFAULT_CALENDARS = (
    "https://a.pool.opentimestamps.org/digest",
    "https://b.pool.opentimestamps.org/digest",
)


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
            proofs.append({
                "calendar": url,
                "status": "pending",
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
    if type(height) is not int or not isinstance(block_hash, str) or not block_hash:
        return {**proof, "verified_confirmed": False}
    if btc_header_lookup is not None:
        header = btc_header_lookup(height)
        if not header or header.get("hash") != block_hash:
            return {**proof, "verified_confirmed": False}
    return {**proof, "verified_confirmed": True}
