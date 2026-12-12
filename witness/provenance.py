"""Provenance Memory: link durable memory entries and summaries to Held History Witness commits."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .disclosure import export_disclosure
from .store import WitnessStore, canonical_json, sha256_hex
from .verify import VerificationError, verify_bundle

MEMORY_PROVENANCE_KIND = "memory_provenance"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _normalize_timestamp(created_at: str | datetime | None) -> str:
    if created_at is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(created_at, datetime):
        dt = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(created_at, str) and created_at.strip():
        return created_at.strip()
    raise ValueError("created_at must be a datetime, ISO-8601 string, or None")


def _resolve_content_sha256(
    content: str | bytes | None = None,
    content_sha256: str | None = None,
) -> str:
    computed = sha256_hex(content) if content is not None else None
    if content_sha256 is not None:
        normalized = content_sha256.strip().lower()
        if not _HEX64.fullmatch(normalized):
            raise ValueError("content_sha256 must be a 64-character lowercase hex SHA-256 digest")
        if computed is not None and computed != normalized:
            raise ValueError("Provided content_sha256 does not match content digest")
        return normalized
    if computed is not None:
        return computed
    raise ValueError("Either content or content_sha256 must be provided")


def _build_memory_record(
    *,
    memory_id: str,
    content: str | bytes | None = None,
    content_sha256: str | None = None,
    created_at: str | datetime | None = None,
    source_kind: str = "summary",
    source_refs: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(memory_id, str) or not memory_id.strip():
        raise ValueError("memory_id must be a non-empty string")
    if not isinstance(source_kind, str) or not source_kind.strip():
        raise ValueError("source_kind must be a non-empty string")
    digest = _resolve_content_sha256(content=content, content_sha256=content_sha256)
    ts = _normalize_timestamp(created_at)
    clean_id = memory_id.strip()
    clean_kind = source_kind.strip()
    refs = [str(r) for r in (source_refs or [])]
    meta = dict(metadata or {})
    return {
        "kind": MEMORY_PROVENANCE_KIND,
        "id": clean_id,
        "body": {
            "memory_id": clean_id,
            "content_sha256": digest,
            "created_at": ts,
            "source_kind": clean_kind,
            "source_refs": refs,
            "metadata": meta,
        },
    }


def link_memory_to_witness(
    store: WitnessStore,
    *,
    memory_id: str,
    content: str | bytes | None = None,
    content_sha256: str | None = None,
    created_at: str | datetime | None = None,
    source_kind: str = "summary",
    source_refs: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    prev_btc_hash: str | None = None,
) -> dict[str, Any]:
    """Commit a durable memory provenance record into Witness and return its selective-disclosure bundle."""
    record = _build_memory_record(
        memory_id=memory_id,
        content=content,
        content_sha256=content_sha256,
        created_at=created_at,
        source_kind=source_kind,
        source_refs=source_refs,
        metadata=metadata,
    )
    commit, overflow = store.commit_tick([record], prev_btc_hash=prev_btc_hash)
    if overflow:
        raise RuntimeError("Unexpected overflow committing single memory provenance record")
    bundle = export_disclosure(store, MEMORY_PROVENANCE_KIND, record["id"])
    body = record["body"]
    return {
        "memory_id": body["memory_id"],
        "content_sha256": body["content_sha256"],
        "created_at": body["created_at"],
        "source_kind": body["source_kind"],
        "source_refs": body["source_refs"],
        "metadata": body["metadata"],
        "commit_hash": commit["commit_hash"],
        "seq": commit["commit_body"]["seq"],
        "bundle": bundle,
    }


def verify_memory_provenance(
    bundle: dict[str, Any],
    *,
    expected_memory_id: str | None = None,
    expected_content: str | bytes | None = None,
    expected_content_sha256: str | None = None,
    expected_source_kind: str | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
    require_confirmed: bool = False,
) -> dict[str, Any]:
    """Verify a memory provenance selective-disclosure bundle completely offline via `verify_bundle`."""
    summary = verify_bundle(
        bundle,
        btc_headers=btc_headers,
        require_confirmed=require_confirmed,
    )
    entry = bundle.get("entry")
    if not isinstance(entry, dict) or entry.get("kind") != MEMORY_PROVENANCE_KIND:
        raise VerificationError("Bundle is not a memory_provenance disclosure")
    body = entry.get("body")
    if not isinstance(body, dict):
        raise VerificationError("memory_provenance entry is missing body")
    for field in ("memory_id", "content_sha256", "created_at", "source_kind"):
        if not isinstance(body.get(field), str) or not body[field]:
            raise VerificationError(f"memory_provenance entry is missing required field {field!r}")
    if entry.get("id") != body["memory_id"]:
        raise VerificationError("memory_provenance entry id does not match body.memory_id")
    if not _HEX64.fullmatch(body["content_sha256"]):
        raise VerificationError("memory_provenance content_sha256 is not a valid SHA-256 hex digest")

    if expected_memory_id is not None and body["memory_id"] != expected_memory_id:
        raise VerificationError(
            f"memory_id mismatch: expected {expected_memory_id!r}, got {body['memory_id']!r}"
        )
    if expected_source_kind is not None and body["source_kind"] != expected_source_kind:
        raise VerificationError(
            f"source_kind mismatch: expected {expected_source_kind!r}, got {body['source_kind']!r}"
        )
    if expected_content is not None:
        actual_digest = sha256_hex(expected_content)
        if actual_digest != body["content_sha256"]:
            raise VerificationError("Memory content SHA-256 mismatch against witnessed provenance")
    if expected_content_sha256 is not None:
        if expected_content_sha256.strip().lower() != body["content_sha256"]:
            raise VerificationError("Expected content_sha256 does not match witnessed provenance")

    return {
        **summary,
        "memory_id": body["memory_id"],
        "content_sha256": body["content_sha256"],
        "created_at": body["created_at"],
        "source_kind": body["source_kind"],
        "source_refs": list(body.get("source_refs") or []),
    }


class ProvenanceMemoryIndex:
    """Durable index mapping memory entries/summaries to Witness commits and offline-verifiable disclosure bundles."""

    def __init__(self, store: WitnessStore, *, index_path: Path | str | None = None):
        self.store = store
        self.index_path = Path(index_path) if index_path is not None else (store.root / "provenance_index.json")

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.index_path.is_file():
            return {}
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.index_path.with_suffix(".json.tmp")
        tmp_path.write_text(canonical_json(data), encoding="utf-8")
        os.replace(tmp_path, self.index_path)

    def link(
        self,
        *,
        memory_id: str,
        content: str | bytes | None = None,
        content_sha256: str | None = None,
        created_at: str | datetime | None = None,
        source_kind: str = "summary",
        source_refs: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        prev_btc_hash: str | None = None,
    ) -> dict[str, Any]:
        """Link a single durable memory entry to Witness, persist it in the index, and return the link + bundle."""
        linked = link_memory_to_witness(
            self.store,
            memory_id=memory_id,
            content=content,
            content_sha256=content_sha256,
            created_at=created_at,
            source_kind=source_kind,
            source_refs=source_refs,
            metadata=metadata,
            prev_btc_hash=prev_btc_hash,
        )
        index = self._load()
        index[linked["memory_id"]] = {
            "memory_id": linked["memory_id"],
            "content_sha256": linked["content_sha256"],
            "created_at": linked["created_at"],
            "source_kind": linked["source_kind"],
            "source_refs": linked["source_refs"],
            "metadata": linked["metadata"],
            "commit_hash": linked["commit_hash"],
            "seq": linked["seq"],
        }
        self._save(index)
        return linked

    def link_batch(
        self,
        entries: list[dict[str, Any]],
        *,
        prev_btc_hash: str | None = None,
    ) -> list[dict[str, Any]]:
        """Commit a batch of durable memory entries into Witness (spanning ticks on overflow) and index them."""
        if not entries:
            return []
        records = [
            _build_memory_record(
                memory_id=e["memory_id"],
                content=e.get("content"),
                content_sha256=e.get("content_sha256"),
                created_at=e.get("created_at"),
                source_kind=e.get("source_kind", "summary"),
                source_refs=e.get("source_refs"),
                metadata=e.get("metadata"),
            )
            for e in entries
        ]
        remaining = list(records)
        commit_by_id: dict[str, dict[str, Any]] = {}
        while remaining:
            batch_size = min(len(remaining), self.store.slots_per_tick)
            batch_records = remaining[:batch_size]
            commit, remaining = self.store.commit_tick(remaining, prev_btc_hash=prev_btc_hash)
            prev_btc_hash = None
            for rec in batch_records:
                commit_by_id[rec["id"]] = commit

        index = self._load()
        results: list[dict[str, Any]] = []
        for rec in records:
            body = rec["body"]
            commit = commit_by_id[rec["id"]]
            bundle = export_disclosure(self.store, MEMORY_PROVENANCE_KIND, rec["id"])
            item = {
                "memory_id": body["memory_id"],
                "content_sha256": body["content_sha256"],
                "created_at": body["created_at"],
                "source_kind": body["source_kind"],
                "source_refs": body["source_refs"],
                "metadata": body["metadata"],
                "commit_hash": commit["commit_hash"],
                "seq": commit["commit_body"]["seq"],
            }
            index[body["memory_id"]] = item
            results.append({**item, "bundle": bundle})
        self._save(index)
        return results

    def get(self, memory_id: str) -> dict[str, Any] | None:
        return self._load().get(memory_id)

    def list_entries(self, *, source_kind: str | None = None) -> list[dict[str, Any]]:
        entries = list(self._load().values())
        if source_kind is not None:
            entries = [e for e in entries if e.get("source_kind") == source_kind]
        return entries

    def find_by_content_sha256(self, content_sha256: str) -> list[dict[str, Any]]:
        target = content_sha256.strip().lower()
        return [e for e in self._load().values() if e.get("content_sha256") == target]

    def export_bundle(self, memory_id: str) -> dict[str, Any]:
        """Export a fresh selective-disclosure bundle (picking up any upgraded OTS proofs)."""
        if self.get(memory_id) is None:
            raise FileNotFoundError(f"Memory provenance entry not found: {memory_id!r}")
        return export_disclosure(self.store, MEMORY_PROVENANCE_KIND, memory_id)

    def verify(
        self,
        memory_id: str,
        *,
        expected_content: str | bytes | None = None,
        expected_content_sha256: str | None = None,
        expected_source_kind: str | None = None,
        btc_headers: dict[int, dict[str, Any]] | None = None,
        require_confirmed: bool = False,
    ) -> dict[str, Any]:
        bundle = self.export_bundle(memory_id)
        return verify_memory_provenance(
            bundle,
            expected_memory_id=memory_id,
            expected_content=expected_content,
            expected_content_sha256=expected_content_sha256,
            expected_source_kind=expected_source_kind,
            btc_headers=btc_headers,
            require_confirmed=require_confirmed,
        )
