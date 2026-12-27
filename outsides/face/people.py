"""Unified `Person` primitive and append-only temporal relationship graph.

One node shape represents every real human — the owner is simply
`person_id = "owner"`, and every personal contact, caller, collaborator, or
CRM record uses the exact same structure:
  - `people.json`: `Person` nodes with identifiers, trust-but-verify fields,
    external CRM refs (`external_refs`), and linked 3d receipt IDs.
  - `edges.jsonl`: append-only time-stamped `Edge` events connecting any two
    people over time, queryable relative to `"owner"`.

Pure standard library so Face Outside stays lightweight and severable.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
from typing import Any

OWNER_PERSON_ID = "owner"
VALID_FIELD_STATUSES = frozenset({"unknown", "inferred", "confirmed"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _norm_phone(num: str | None) -> str:
    if not num:
        return ""
    digits = "".join(ch for ch in str(num) if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def _norm_email(email: str | None) -> str:
    return str(email or "").strip().lower()


def _blank_identifiers() -> dict[str, Any]:
    return {
        "phones": [],
        "emails": [],
        "handles": [],
        "voiceprint_ids": [],
        "external_refs": [],
    }


class PeopleGraph:
    """Sovereign `Person` + temporal `Edge` graph stored under `memory_dir`."""

    def __init__(self, memory_dir: str | Path | None = None) -> None:
        base = Path(memory_dir or os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory"))
        self.people_path = base / "people.json"
        self.edges_path = base / "edges.jsonl"

    def _load_people(self) -> dict[str, dict[str, Any]]:
        if not self.people_path.is_file():
            return {}
        try:
            raw = json.loads(self.people_path.read_text(encoding="utf-8"))
            return dict(raw.get("people") or {})
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_people(self, people: dict[str, dict[str, Any]]) -> None:
        self.people_path.parent.mkdir(parents=True, exist_ok=True)
        self.people_path.write_text(
            json.dumps({"schema": "zaum.people/v1", "people": people, "updated_at": _utc_now()}, indent=2) + "\n",
            encoding="utf-8",
        )

    def get_person(self, person_id: str) -> dict[str, Any] | None:
        return self._load_people().get(person_id)

    def list_people(self) -> list[dict[str, Any]]:
        return list(self._load_people().values())

    def upsert_person(
        self,
        *,
        person_id: str | None = None,
        display_name: str = "",
        phone: str | None = None,
        email: str | None = None,
        handle: str | None = None,
        voiceprint_id: str | None = None,
        witness_record_id: str | None = None,
    ) -> dict[str, Any]:
        people = self._load_people()
        pid = (person_id or "").strip() or f"p-{secrets.token_hex(4)}"
        now = _utc_now()
        rec = dict(people.get(pid) or {
            "person_id": pid,
            "display_name": display_name.strip(),
            "identifiers": _blank_identifiers(),
            "fields": {},
            "witness_record_ids": [],
            "created_at": now,
            "updated_at": now,
        })
        if display_name.strip():
            rec["display_name"] = display_name.strip()
        idents = dict(_blank_identifiers())
        idents.update(rec.get("identifiers") or {})
        if phone and _norm_phone(phone):
            norm = _norm_phone(phone)
            if norm not in {_norm_phone(p) for p in idents["phones"]}:
                idents["phones"].append(phone.strip())
        if email and _norm_email(email):
            em = _norm_email(email)
            if em not in {_norm_email(e) for e in idents["emails"]}:
                idents["emails"].append(em)
        if handle and handle.strip() and handle.strip() not in idents["handles"]:
            idents["handles"].append(handle.strip())
        if voiceprint_id and voiceprint_id.strip() and voiceprint_id.strip() not in idents["voiceprint_ids"]:
            idents["voiceprint_ids"].append(voiceprint_id.strip())
        rec["identifiers"] = idents
        wids = list(rec.get("witness_record_ids") or [])
        if witness_record_id and witness_record_id.strip() and witness_record_id.strip() not in wids:
            wids.append(witness_record_id.strip())
        rec["witness_record_ids"] = wids
        rec["updated_at"] = now
        people[pid] = rec
        self._save_people(people)
        return rec

    def set_field(
        self,
        person_id: str,
        key: str,
        value: str,
        *,
        status: str = "inferred",
        source: str = "conversation",
    ) -> dict[str, Any]:
        """Trust-but-verify field update (confirmed values are never silently overwritten)."""
        clean_status = status.strip().lower()
        if clean_status not in VALID_FIELD_STATUSES:
            raise ValueError(f"status must be one of {sorted(VALID_FIELD_STATUSES)}")
        people = self._load_people()
        if person_id not in people:
            raise KeyError(f"unknown person: {person_id}")
        rec = dict(people[person_id])
        fields = dict(rec.get("fields") or {})
        now = _utc_now()
        clean_key = key.strip().lower()
        clean_val = value.strip()
        prev = dict(fields.get(clean_key) or {})
        if prev.get("status") == "confirmed" and clean_status != "confirmed" and prev.get("value") != clean_val:
            prev["candidate_value"] = clean_val
            prev["updated_at"] = now
            fields[clean_key] = prev
        else:
            fields[clean_key] = {
                "value": clean_val,
                "status": clean_status,
                "source": source,
                "updated_at": now,
                "candidate_value": "",
            }
        rec["fields"] = fields
        rec["updated_at"] = now
        people[person_id] = rec
        self._save_people(people)
        return fields[clean_key]

    def link_external_ref(self, person_id: str, system: str, external_id: str) -> dict[str, Any]:
        """Bind an external CRM or directory ID (e.g. hubspot, salesforce, google_contacts)."""
        people = self._load_people()
        if person_id not in people:
            raise KeyError(f"unknown person: {person_id}")
        rec = dict(people[person_id])
        idents = dict(_blank_identifiers())
        idents.update(rec.get("identifiers") or {})
        refs = [r for r in idents["external_refs"] if not (r.get("system") == system and r.get("external_id") == external_id)]
        entry = {"system": system.strip().lower(), "external_id": external_id.strip(), "synced_at": _utc_now()}
        refs.append(entry)
        idents["external_refs"] = refs
        rec["identifiers"] = idents
        rec["updated_at"] = _utc_now()
        people[person_id] = rec
        self._save_people(people)
        return entry

    def find_by_phone(self, phone: str) -> dict[str, Any] | None:
        target = _norm_phone(phone)
        if not target:
            return None
        for rec in self._load_people().values():
            phones = (rec.get("identifiers") or {}).get("phones") or []
            if any(_norm_phone(p) == target for p in phones):
                return rec
        return None

    def find_by_email(self, email: str) -> dict[str, Any] | None:
        target = _norm_email(email)
        if not target:
            return None
        for rec in self._load_people().values():
            emails = (rec.get("identifiers") or {}).get("emails") or []
            if any(_norm_email(e) == target for e in emails):
                return rec
        return None

    def add_edge(
        self,
        from_id: str,
        to_id: str,
        kind: str,
        *,
        strength: float = 0.5,
        source: str = "observation",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append one time-stamped relationship edge to `edges.jsonl`."""
        edge = {
            "edge_id": f"e-{secrets.token_hex(5)}",
            "from_id": from_id,
            "to_id": to_id,
            "kind": kind.strip().lower(),
            "strength": round(max(0.0, min(1.0, float(strength))), 3),
            "source": source,
            "metadata": metadata or {},
            "at": _utc_now(),
        }
        self.edges_path.parent.mkdir(parents=True, exist_ok=True)
        with self.edges_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(edge, separators=(",", ":")) + "\n")
        return edge

    def list_edges(self) -> list[dict[str, Any]]:
        if not self.edges_path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for line in self.edges_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def neighbors(self, person_id: str, *, kind: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for edge in self.list_edges():
            if kind and edge.get("kind") != kind.strip().lower():
                continue
            if edge.get("from_id") == person_id or edge.get("to_id") == person_id:
                out.append(edge)
        return out

    def relative_to_owner(self, person_id: str, *, owner_id: str = OWNER_PERSON_ID) -> list[dict[str, Any]]:
        """Shortest path of edges connecting `owner_id` to `person_id`."""
        if person_id == owner_id:
            return []
        adj: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for edge in self.list_edges():
            a = str(edge.get("from_id") or "")
            b = str(edge.get("to_id") or "")
            if a and b:
                adj.setdefault(a, []).append((b, edge))
                adj.setdefault(b, []).append((a, edge))
        queue: deque[tuple[str, list[dict[str, Any]]]] = deque([(owner_id, [])])
        visited = {owner_id}
        while queue:
            node, path = queue.popleft()
            for nxt, edge in adj.get(node, []):
                if nxt in visited:
                    continue
                new_path = path + [edge]
                if nxt == person_id:
                    return new_path
                visited.add(nxt)
                queue.append((nxt, new_path))
        return []
