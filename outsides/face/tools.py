"""Clean-room custody-aware personal assistant tool suite for ZAUM Face."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import html
import json
from pathlib import Path
import re
import secrets
from typing import Any, Awaitable, Callable, Mapping, Sequence
from urllib.parse import quote_plus, urlparse

import httpx

from history.graph import PassiveMemoryGraph

DEFAULT_SEARCH_URL_TEMPLATE = "https://api.duckduckgo.com/?q={query}&format=json&no_html=1&skip_redirect=1"
_ALLOWED_WEB_SCHEMES = frozenset({"http", "https"})
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def build_onboarding_invite_url(token: str, *, domain: str | None = None) -> str:
    """Build a canonical `/join/<token>` URL using `ZAUM_DOMAIN` (separate from `/#connect-`)."""
    import os

    raw_token = str(token or "").strip()
    if not raw_token:
        raise ValueError("invite token is required")
    resolved = (domain if domain is not None else (os.environ.get("ZAUM_DOMAIN") or "")).strip().rstrip("/")
    if not resolved:
        raise ValueError("ZAUM_DOMAIN is required to build an onboarding invite URL")
    base_url = resolved if resolved.startswith(("https://", "http://")) else f"https://{resolved}"
    return f"{base_url}/join/{raw_token}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        cleaned = value.strip()
        return [cleaned] if cleaned else []
    if isinstance(value, Sequence):
        out: list[str] = []
        for item in value:
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    return []


def _dedupe_append(target: list[str], additions: Sequence[str]) -> list[str]:
    existing = {item.lower() for item in target}
    added: list[str] = []
    for item in additions:
        cleaned = item.strip()
        if not cleaned or cleaned.lower() in existing:
            continue
        existing.add(cleaned.lower())
        target.append(cleaned)
        added.append(cleaned)
    return added


def hash_passphrase(passphrase: str, *, salt: str | None = None) -> dict[str, str]:
    """Compute a salted SHA-256 record for owner step-up auth without storing plaintext."""
    if not isinstance(passphrase, str) or not passphrase:
        raise ValueError("passphrase must be a non-empty string")
    resolved_salt = salt if salt is not None else secrets.token_hex(16)
    if not isinstance(resolved_salt, str) or not resolved_salt:
        raise ValueError("salt must be a non-empty string")
    digest = hashlib.sha256(f"{resolved_salt}:{passphrase}".encode("utf-8")).hexdigest()
    return {
        "algorithm": "sha256",
        "salt": resolved_salt,
        "digest": digest,
    }


def verify_passphrase_hash(passphrase: str, *, salt: str, expected_digest: str) -> bool:
    """Constant-time verification of a passphrase against a salted SHA-256 digest."""
    if not isinstance(passphrase, str) or not salt or not expected_digest:
        return False
    candidate = hashlib.sha256(f"{salt}:{passphrase}".encode("utf-8")).hexdigest()
    return hmac.compare_digest(candidate, expected_digest)


def _strip_html(raw: str) -> str:
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def default_bio_state() -> dict[str, Any]:
    return {
        "owner_profile": {},
        "preferences": [],
        "active_projects": [],
        "communication_style": "",
        "notes": [],
        "updated_at": "",
    }


@dataclass(frozen=True)
class ToolResult:
    """Structured result returned by every FaceToolRegistry tool invocation."""

    ok: bool
    tool: str
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    requires_owner_approval: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tool": self.tool,
            "summary": self.summary,
            "data": dict(self.data),
            "requires_owner_approval": self.requires_owner_approval,
            "error": self.error,
        }


ToolHandler = Callable[[Mapping[str, Any]], Awaitable[ToolResult] | ToolResult]


@dataclass(frozen=True)
class ToolSpec:
    """Metadata and custody policy for a registered Face tool."""

    name: str
    description: str
    requires_owner_approval: bool
    handler: ToolHandler = field(repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "requires_owner_approval": self.requires_owner_approval,
        }


class FaceToolRegistry:
    """Custody-aware tool registry for ZAUM Face with durable local state."""

    def __init__(
        self,
        *,
        memory_dir: str | Path | None = None,
        graph: PassiveMemoryGraph | None = None,
        searcher_id: str = "face",
        turns_provider: Callable[[], Sequence[Any]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        web_timeout_s: float = 10.0,
        search_url_template: str = DEFAULT_SEARCH_URL_TEMPLATE,
        passphrase_record: Mapping[str, str] | None = None,
    ) -> None:
        self.memory_dir: Path | None = Path(memory_dir) if memory_dir is not None else None
        self._graph = graph
        self._searcher_id = searcher_id
        self._turns_provider = turns_provider
        self._transport = transport
        self._web_timeout_s = float(web_timeout_s)
        self._search_url_template = search_url_template

        self._bio_path: Path | None = self.memory_dir / "bio.json" if self.memory_dir else None
        self._contacts_path: Path | None = self.memory_dir / "contacts.json" if self.memory_dir else None
        self._schedule_path: Path | None = self.memory_dir / "schedule.json" if self.memory_dir else None
        self._turns_path: Path | None = self.memory_dir / "turns.jsonl" if self.memory_dir else None
        self._passphrase_path: Path | None = self.memory_dir / "passphrase.json" if self.memory_dir else None

        self.bio: dict[str, Any] = default_bio_state()
        self.contacts: list[dict[str, Any]] = []
        self.schedule: list[dict[str, Any]] = []
        self._passphrase_record: dict[str, str] | None = None
        self._tools: dict[str, ToolSpec] = {}

        self._load_persisted_state()
        if passphrase_record is not None:
            self._set_passphrase_record(passphrase_record, persist=True)
        self._register_builtin_tools()

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    def _ensure_memory_dir(self) -> None:
        if self.memory_dir is not None:
            self.memory_dir.mkdir(parents=True, exist_ok=True)

    def _write_json(self, path: Path | None, payload: Any) -> None:
        if path is None:
            return
        self._ensure_memory_dir()
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _load_persisted_state(self) -> None:
        if self.memory_dir is None:
            return
        self._ensure_memory_dir()

        if self._bio_path and self._bio_path.is_file():
            try:
                raw = json.loads(self._bio_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    loaded = default_bio_state()
                    if isinstance(raw.get("owner_profile"), dict):
                        loaded["owner_profile"] = {
                            str(k): str(v) for k, v in raw["owner_profile"].items() if str(v).strip()
                        }
                    loaded["preferences"] = _normalize_string_list(raw.get("preferences"))
                    loaded["active_projects"] = _normalize_string_list(raw.get("active_projects"))
                    loaded["communication_style"] = str(raw.get("communication_style") or "").strip()
                    loaded["notes"] = _normalize_string_list(raw.get("notes"))
                    loaded["updated_at"] = str(raw.get("updated_at") or "")
                    self.bio = loaded
            except (json.JSONDecodeError, OSError):
                self.bio = default_bio_state()

        if self._contacts_path and self._contacts_path.is_file():
            try:
                raw = json.loads(self._contacts_path.read_text(encoding="utf-8"))
                items = raw.get("contacts") if isinstance(raw, dict) else raw
                if isinstance(items, list):
                    self.contacts = [c for c in items if isinstance(c, dict)]
            except (json.JSONDecodeError, OSError):
                self.contacts = []

        if self._schedule_path and self._schedule_path.is_file():
            try:
                raw = json.loads(self._schedule_path.read_text(encoding="utf-8"))
                items = raw.get("items") if isinstance(raw, dict) else raw
                if isinstance(items, list):
                    self.schedule = [s for s in items if isinstance(s, dict)]
            except (json.JSONDecodeError, OSError):
                self.schedule = []

        if self._passphrase_path and self._passphrase_path.is_file():
            try:
                raw = json.loads(self._passphrase_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("salt") and raw.get("digest"):
                    self._passphrase_record = {
                        "algorithm": str(raw.get("algorithm") or "sha256"),
                        "salt": str(raw["salt"]),
                        "digest": str(raw["digest"]),
                    }
            except (json.JSONDecodeError, OSError):
                self._passphrase_record = None

    def _set_passphrase_record(self, record: Mapping[str, str], *, persist: bool = True) -> None:
        salt = str(record.get("salt") or "")
        digest = str(record.get("digest") or "")
        if not salt or not digest:
            raise ValueError("passphrase_record must include non-empty 'salt' and 'digest'")
        self._passphrase_record = {
            "algorithm": str(record.get("algorithm") or "sha256"),
            "salt": salt,
            "digest": digest,
        }
        if persist:
            self._write_json(self._passphrase_path, self._passphrase_record)

    def set_owner_passphrase(self, passphrase: str, *, salt: str | None = None) -> dict[str, str]:
        """Configure owner step-up passphrase by persisting only its salted SHA-256 digest."""
        record = hash_passphrase(passphrase, salt=salt)
        self._set_passphrase_record(record, persist=True)
        return dict(record)

    # ------------------------------------------------------------------
    # Registry management
    # ------------------------------------------------------------------

    def register(
        self,
        name: str,
        handler: ToolHandler,
        *,
        description: str,
        requires_owner_approval: bool = False,
    ) -> None:
        """Register a tool with an explicit custody approval requirement."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Tool name must be a non-empty string")
        key = name.strip()
        self._tools[key] = ToolSpec(
            name=key,
            description=description,
            requires_owner_approval=bool(requires_owner_approval),
            handler=handler,
        )

    def get_tool(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def list_tools(self) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in self._tools.values()]

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any] | None = None,
        *,
        owner_approved: bool = False,
    ) -> ToolResult:
        """Execute a registered tool, enforcing requires_owner_approval before running."""
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult(
                ok=False,
                tool=name,
                summary=f"Unknown tool: {name}",
                error=f"Unknown tool: {name}",
            )
        if spec.requires_owner_approval and not owner_approved:
            return ToolResult(
                ok=False,
                tool=spec.name,
                summary=f"Tool '{spec.name}' requires explicit owner custody approval before execution.",
                data={"approval_required": True, "tool": spec.name},
                requires_owner_approval=True,
                error="owner_approval_required",
            )
        result = spec.handler(args or {})
        if hasattr(result, "__await__"):
            result = await result  # type: ignore[misc]
        assert isinstance(result, ToolResult)
        return result

    def _register_builtin_tools(self) -> None:
        self.register(
            "update_bio",
            self._tool_update_bio,
            description="Read or update the agent's persistent bio/understanding of the user (bio.json).",
            requires_owner_approval=False,
        )
        self.register(
            "recall_memory",
            self._tool_recall_memory,
            description="Search PassiveMemoryGraph and durable turns for relevant past context with edge paths.",
            requires_owner_approval=False,
        )
        self.register(
            "search_transcript",
            self._tool_search_transcript,
            description="Keyword and date search across persisted conversation turns (turns.jsonl).",
            requires_owner_approval=False,
        )
        self.register(
            "manage_contacts",
            self._tool_manage_contacts,
            description="Add, list, lookup, or remove personal contacts persisted in contacts.json.",
            requires_owner_approval=False,
        )
        self.register(
            "manage_schedule",
            self._tool_manage_schedule,
            description="Add, list, or complete reminders and scheduled items persisted in schedule.json.",
            requires_owner_approval=False,
        )
        self.register(
            "web_research",
            self._tool_web_research,
            description="Read-only, timeout-bounded web search or URL text summary.",
            requires_owner_approval=False,
        )
        self.register(
            "verify_passphrase",
            self._tool_verify_passphrase,
            description="Verify owner voice step-up passphrase against a salted SHA-256 digest.",
            requires_owner_approval=False,
        )
        self.register(
            "send_connect_link",
            self._tool_send_connect_link,
            description="Send a real 1-tap connector authorization link via SMS (or return explicit error if unconfigured).",
            requires_owner_approval=False,
        )
        self.register(
            "set_connector_preference",
            self._tool_set_connector_preference,
            description="Record that a user declined ('declined') or wants ('available') a connector so ZAUM respects their choice.",
            requires_owner_approval=False,
        )

    # ------------------------------------------------------------------
    # Bio formatting helper
    # ------------------------------------------------------------------

    def render_bio_summary(self) -> str:
        """Render a compact natural-language summary of bio.json for prompts or Rung 0 replies."""
        parts: list[str] = []
        profile = self.bio.get("owner_profile") or {}
        if profile:
            profile_bits = [f"{k}: {v}" for k, v in profile.items() if v]
            if profile_bits:
                parts.append("Profile: " + ", ".join(profile_bits))
        projects = self.bio.get("active_projects") or []
        if projects:
            parts.append("Active projects: " + "; ".join(projects))
        prefs = self.bio.get("preferences") or []
        if prefs:
            parts.append("Preferences: " + "; ".join(prefs))
        style = str(self.bio.get("communication_style") or "").strip()
        if style:
            parts.append(f"Communication style: {style}")
        notes = self.bio.get("notes") or []
        if notes:
            parts.append("Notes: " + "; ".join(notes[-8:]))
        return " | ".join(parts)

    # ------------------------------------------------------------------
    # Built-in tools
    # ------------------------------------------------------------------

    def _tool_update_bio(self, args: Mapping[str, Any]) -> ToolResult:
        action = str(args.get("action") or "update").strip().lower()
        if action == "get":
            summary = self.render_bio_summary() or "No bio details recorded yet."
            return ToolResult(
                ok=True,
                tool="update_bio",
                summary=summary,
                data={"bio": json.loads(json.dumps(self.bio))},
            )

        changed = False
        profile: dict[str, str] = self.bio.setdefault("owner_profile", {})
        if isinstance(args.get("owner_profile"), Mapping):
            for key, val in args["owner_profile"].items():
                cleaned_val = str(val).strip()
                if cleaned_val and profile.get(str(key)) != cleaned_val:
                    profile[str(key)] = cleaned_val
                    changed = True

        for field_name in ("name", "location", "role", "timezone"):
            if field_name in args and args[field_name] is not None:
                cleaned_val = str(args[field_name]).strip()
                if cleaned_val and profile.get(field_name) != cleaned_val:
                    profile[field_name] = cleaned_val
                    changed = True

        if "preferences" in args:
            if _dedupe_append(self.bio.setdefault("preferences", []), _normalize_string_list(args["preferences"])):
                changed = True
        if "preference" in args:
            if _dedupe_append(self.bio.setdefault("preferences", []), _normalize_string_list(args["preference"])):
                changed = True

        if "active_projects" in args:
            if _dedupe_append(self.bio.setdefault("active_projects", []), _normalize_string_list(args["active_projects"])):
                changed = True
        if "project" in args:
            if _dedupe_append(self.bio.setdefault("active_projects", []), _normalize_string_list(args["project"])):
                changed = True

        if "communication_style" in args and args["communication_style"] is not None:
            style = str(args["communication_style"]).strip()
            if style and self.bio.get("communication_style") != style:
                self.bio["communication_style"] = style
                changed = True

        if "notes" in args:
            if _dedupe_append(self.bio.setdefault("notes", []), _normalize_string_list(args["notes"])):
                changed = True
        if "note" in args:
            if _dedupe_append(self.bio.setdefault("notes", []), _normalize_string_list(args["note"])):
                changed = True

        if changed:
            self.bio["updated_at"] = _utc_now_iso()
            self._write_json(self._bio_path, self.bio)

        summary = self.render_bio_summary() or "Bio is empty."
        return ToolResult(
            ok=True,
            tool="update_bio",
            summary=summary,
            data={"changed": changed, "bio": json.loads(json.dumps(self.bio))},
        )

    def _load_turns(self) -> list[dict[str, Any]]:
        if self._turns_provider is not None:
            out: list[dict[str, Any]] = []
            for turn in self._turns_provider():
                if hasattr(turn, "to_dict"):
                    out.append(turn.to_dict())
                elif isinstance(turn, Mapping):
                    out.append(dict(turn))
            return out
        if self._turns_path is None or not self._turns_path.is_file():
            return []
        turns: list[dict[str, Any]] = []
        for line in self._turns_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    turns.append(item)
            except json.JSONDecodeError:
                continue
        return turns

    def _tool_recall_memory(self, args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, int(args.get("limit", 5)))
        hops = max(1, int(args.get("hops", 2)))
        query_tokens = set(_TOKEN_RE.findall(query.lower()))

        turns = self._load_turns()
        scored_seeds: list[tuple[int, str, dict[str, Any]]] = []
        for turn in turns:
            text = str(turn.get("text") or "")
            tid = str(turn.get("turn_id") or "")
            if not tid or not text:
                continue
            if not query_tokens:
                scored_seeds.append((1, tid, turn))
                continue
            turn_tokens = set(_TOKEN_RE.findall(text.lower()))
            overlap = len(query_tokens & turn_tokens)
            if overlap > 0 or (query and query.lower() in text.lower()):
                scored_seeds.append((overlap + (2 if query.lower() in text.lower() else 0), tid, turn))

        scored_seeds.sort(key=lambda item: (-item[0], item[1]))
        seed_ids = [tid for _, tid, _ in scored_seeds[:3]]

        hits: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        # Include direct seed matches first (hop 0)
        for score_val, tid, turn in scored_seeds[:limit]:
            seen_ids.add(tid)
            hits.append({
                "chunk_id": tid,
                "role": turn.get("role", "turn"),
                "text": turn.get("text", ""),
                "timestamp": turn.get("timestamp", ""),
                "score": float(score_val),
                "hop": 0,
                "path": [],
                "path_tokens": [tid],
            })

        # Walk PassiveMemoryGraph from matched seeds to gather connected context with explicit paths
        if self._graph is not None and seed_ids:
            try:
                walk = self._graph.walk(
                    self._searcher_id,
                    seed_ids,
                    tier="private",
                    hops=hops,
                    edges_per_chunk=6,
                    edge_kinds=("similar", "reply_to"),
                )
                for hit in walk.results:
                    if hit.chunk_id in seen_ids:
                        continue
                    seen_ids.add(hit.chunk_id)
                    hits.append({
                        "chunk_id": hit.chunk_id,
                        "role": hit.chunk.sender or "turn",
                        "text": hit.chunk.text,
                        "timestamp": hit.chunk.sent_at or "",
                        "score": round(hit.score, 6),
                        "hop": hit.hop,
                        "path": [edge.to_dict() for edge in hit.path],
                        "path_tokens": list(hit.path_tokens),
                    })
                    if len(hits) >= limit:
                        break
            except (PermissionError, ValueError):
                pass

        hits = hits[:limit]
        if not hits:
            summary = f"No memory matches found for '{query}'." if query else "No memory turns indexed yet."
        else:
            snippets = [f"[{h['role']}] {h['text']}" for h in hits[:3]]
            summary = f"Recalled {len(hits)} memory item(s): " + " ; ".join(snippets)

        return ToolResult(
            ok=True,
            tool="recall_memory",
            summary=summary,
            data={"query": query, "count": len(hits), "hits": hits},
        )

    def _tool_search_transcript(self, args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        date_prefix = str(args.get("date") or "").strip()
        since = str(args.get("since") or "").strip()
        until = str(args.get("until") or "").strip()
        role_filter = str(args.get("role") or "").strip().lower()
        limit = max(1, int(args.get("limit", 20)))

        turns = self._load_turns()
        matches: list[dict[str, Any]] = []
        q_lower = query.lower()

        for turn in turns:
            text = str(turn.get("text") or "")
            ts = str(turn.get("timestamp") or "")
            role = str(turn.get("role") or "")
            if role_filter and role.lower() != role_filter:
                continue
            if date_prefix and not ts.startswith(date_prefix):
                continue
            if since and ts and ts < since:
                continue
            if until and ts and ts > until:
                continue
            if q_lower and q_lower not in text.lower():
                continue
            matches.append({
                "turn_id": turn.get("turn_id"),
                "role": role,
                "text": text,
                "timestamp": ts,
            })

        matches = matches[-limit:]
        if not matches:
            summary = "No transcript turns matched your search."
        else:
            preview = "; ".join(f"[{m['role']}] {m['text']}" for m in matches[:3])
            summary = f"Found {len(matches)} transcript turn(s): {preview}"

        return ToolResult(
            ok=True,
            tool="search_transcript",
            summary=summary,
            data={
                "query": query,
                "date": date_prefix or None,
                "count": len(matches),
                "matches": matches,
            },
        )

    def _tool_manage_contacts(self, args: Mapping[str, Any]) -> ToolResult:
        action = str(args.get("action") or "list").strip().lower()

        if action == "add":
            name = str(args.get("name") or "").strip()
            if not name:
                return ToolResult(
                    ok=False,
                    tool="manage_contacts",
                    summary="Contact name is required.",
                    error="missing_name",
                )
            now = _utc_now_iso()
            existing = next((c for c in self.contacts if c.get("name", "").lower() == name.lower()), None)
            if existing is not None:
                for key in ("email", "phone", "relationship", "notes"):
                    if key in args and args[key] is not None and str(args[key]).strip():
                        existing[key] = str(args[key]).strip()
                existing["updated_at"] = now
                record = dict(existing)
                verb = "Updated"
            else:
                record = {
                    "name": name,
                    "email": str(args.get("email") or "").strip(),
                    "phone": str(args.get("phone") or "").strip(),
                    "relationship": str(args.get("relationship") or "").strip(),
                    "notes": str(args.get("notes") or "").strip(),
                    "created_at": now,
                    "updated_at": now,
                }
                self.contacts.append(record)
                verb = "Added"
            self._write_json(self._contacts_path, {"contacts": self.contacts})
            return ToolResult(
                ok=True,
                tool="manage_contacts",
                summary=f"{verb} contact {record['name']}.",
                data={"contact": record, "count": len(self.contacts)},
            )

        if action == "lookup":
            query = str(args.get("query") or args.get("name") or "").strip().lower()
            if not query:
                return ToolResult(
                    ok=False,
                    tool="manage_contacts",
                    summary="A contact name or query is required for lookup.",
                    error="missing_query",
                )
            found = [
                dict(c)
                for c in self.contacts
                if any(
                    query in str(c.get(k) or "").lower()
                    for k in ("name", "email", "phone", "relationship", "notes")
                )
            ]
            if not found:
                return ToolResult(
                    ok=True,
                    tool="manage_contacts",
                    summary=f"No contact found matching '{query}'.",
                    data={"contacts": [], "count": 0},
                )
            bits = []
            for c in found:
                details = [v for v in (c.get("email"), c.get("phone"), c.get("relationship")) if v]
                bits.append(f"{c['name']} ({', '.join(details)})" if details else c["name"])
            return ToolResult(
                ok=True,
                tool="manage_contacts",
                summary="Found contact(s): " + "; ".join(bits),
                data={"contacts": found, "count": len(found)},
            )

        if action in ("remove", "delete"):
            name = str(args.get("name") or "").strip().lower()
            before = len(self.contacts)
            self.contacts = [c for c in self.contacts if c.get("name", "").lower() != name]
            removed = before - len(self.contacts)
            if removed:
                self._write_json(self._contacts_path, {"contacts": self.contacts})
            return ToolResult(
                ok=True,
                tool="manage_contacts",
                summary=f"Removed {removed} contact(s)." if removed else f"No contact named '{name}' found.",
                data={"removed": removed, "count": len(self.contacts)},
            )

        # Default: list
        if not self.contacts:
            summary = "You have no saved contacts yet."
        else:
            names = [c.get("name", "unnamed") for c in self.contacts]
            summary = f"You have {len(self.contacts)} contact(s): " + ", ".join(names) + "."
        return ToolResult(
            ok=True,
            tool="manage_contacts",
            summary=summary,
            data={"contacts": [dict(c) for c in self.contacts], "count": len(self.contacts)},
        )

    def _tool_manage_schedule(self, args: Mapping[str, Any]) -> ToolResult:
        action = str(args.get("action") or "list").strip().lower()

        if action == "add":
            title = str(args.get("title") or args.get("text") or "").strip()
            if not title:
                return ToolResult(
                    ok=False,
                    tool="manage_schedule",
                    summary="A reminder title is required.",
                    error="missing_title",
                )
            now = _utc_now_iso()
            item_id = f"sched-{len(self.schedule) + 1:04d}"
            item = {
                "id": item_id,
                "title": title,
                "due_at": str(args.get("due_at") or "").strip(),
                "notes": str(args.get("notes") or "").strip(),
                "status": "pending",
                "created_at": now,
                "completed_at": None,
            }
            self.schedule.append(item)
            self._write_json(self._schedule_path, {"items": self.schedule})
            due_suffix = f" (due {item['due_at']})" if item["due_at"] else ""
            return ToolResult(
                ok=True,
                tool="manage_schedule",
                summary=f"Added reminder '{title}'{due_suffix}.",
                data={"item": dict(item), "count": len(self.schedule)},
            )

        if action == "complete":
            item_id = str(args.get("id") or args.get("item_id") or "").strip().lower()
            title_query = str(args.get("title") or args.get("query") or "").strip().lower()
            target = None
            for item in self.schedule:
                if item_id and str(item.get("id", "")).lower() == item_id:
                    target = item
                    break
                if title_query and title_query in str(item.get("title", "")).lower() and item.get("status") != "completed":
                    target = item
                    break
            if target is None:
                return ToolResult(
                    ok=False,
                    tool="manage_schedule",
                    summary="Could not find a matching pending reminder to complete.",
                    error="not_found",
                )
            target["status"] = "completed"
            target["completed_at"] = _utc_now_iso()
            self._write_json(self._schedule_path, {"items": self.schedule})
            return ToolResult(
                ok=True,
                tool="manage_schedule",
                summary=f"Marked reminder '{target['title']}' as completed.",
                data={"item": dict(target)},
            )

        # Default: list
        status_filter = str(args.get("status") or "all").strip().lower()
        items = [
            dict(item)
            for item in self.schedule
            if status_filter == "all" or str(item.get("status", "")).lower() == status_filter
        ]
        pending = [i for i in self.schedule if i.get("status") == "pending"]
        if not items:
            summary = "Your schedule is clear with no reminders."
        else:
            bits = []
            for it in items:
                marker = "done" if it.get("status") == "completed" else "pending"
                due = f" @ {it['due_at']}" if it.get("due_at") else ""
                bits.append(f"[{marker}] {it['title']}{due}")
            summary = f"Schedule ({len(pending)} pending): " + "; ".join(bits)
        return ToolResult(
            ok=True,
            tool="manage_schedule",
            summary=summary,
            data={"items": items, "count": len(items), "pending_count": len(pending)},
        )

    async def _tool_web_research(self, args: Mapping[str, Any]) -> ToolResult:
        url = str(args.get("url") or "").strip()
        query = str(args.get("query") or "").strip()
        max_chars = max(100, min(8000, int(args.get("max_chars", 1200))))

        if not url and not query:
            return ToolResult(
                ok=False,
                tool="web_research",
                summary="Provide a 'url' or 'query' for web research.",
                error="missing_query_or_url",
            )

        target_url = url if url else self._search_url_template.format(query=quote_plus(query))
        parsed = urlparse(target_url)
        if parsed.scheme.lower() not in _ALLOWED_WEB_SCHEMES or not parsed.netloc:
            return ToolResult(
                ok=False,
                tool="web_research",
                summary=f"Blocked unsupported URL scheme: {parsed.scheme or 'none'}",
                error="unsupported_scheme",
            )

        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=self._web_timeout_s,
                follow_redirects=True,
            ) as http:
                resp = await http.get(target_url, headers={"User-Agent": "ZAUM-Face-Research/1.0"})
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "").lower()
                raw_text = resp.text
        except httpx.HTTPError as exc:
            return ToolResult(
                ok=False,
                tool="web_research",
                summary=f"Web research request failed: {exc}",
                data={"url": target_url},
                error="http_error",
            )

        summary_text = ""
        results_list: list[str] = []
        if "json" in content_type or raw_text.lstrip().startswith("{"):
            try:
                payload = json.loads(raw_text)
                if isinstance(payload, dict):
                    heading = str(payload.get("Heading") or payload.get("title") or "").strip()
                    abstract = str(payload.get("AbstractText") or payload.get("summary") or "").strip()
                    if heading:
                        results_list.append(heading)
                    if abstract:
                        results_list.append(abstract)
                    for topic in payload.get("RelatedTopics") or []:
                        if isinstance(topic, dict) and topic.get("Text"):
                            results_list.append(str(topic["Text"]).strip())
                    for item in payload.get("results") or []:
                        if isinstance(item, dict):
                            title = str(item.get("title") or "").strip()
                            snippet = str(item.get("snippet") or item.get("text") or "").strip()
                            combined = f"{title}: {snippet}" if title and snippet else (title or snippet)
                            if combined:
                                results_list.append(combined)
                    summary_text = " ".join(results_list).strip()
            except json.JSONDecodeError:
                summary_text = ""

        if not summary_text:
            summary_text = _strip_html(raw_text)

        excerpt = summary_text[:max_chars]
        return ToolResult(
            ok=True,
            tool="web_research",
            summary=excerpt or f"Fetched {target_url} (no readable text).",
            data={
                "url": target_url,
                "query": query or None,
                "excerpt": excerpt,
                "results": results_list[:10],
            },
        )

    def _tool_verify_passphrase(self, args: Mapping[str, Any]) -> ToolResult:
        passphrase = str(args.get("passphrase") or "")
        if not passphrase:
            return ToolResult(
                ok=False,
                tool="verify_passphrase",
                summary="Passphrase is required for verification.",
                data={"verified": False},
                error="missing_passphrase",
            )
        if self._passphrase_record is None:
            return ToolResult(
                ok=False,
                tool="verify_passphrase",
                summary="Owner passphrase is not configured.",
                data={"verified": False, "configured": False},
                error="not_configured",
            )
        verified = verify_passphrase_hash(
            passphrase,
            salt=self._passphrase_record["salt"],
            expected_digest=self._passphrase_record["digest"],
        )
        return ToolResult(
            ok=True,
            tool="verify_passphrase",
            summary="Owner passphrase verified." if verified else "Owner passphrase did not match.",
            data={"verified": verified, "algorithm": self._passphrase_record["algorithm"]},
        )

    def _connector_prefs_path(self) -> Path | None:
        return (self.memory_dir / "connector_prefs.json") if self.memory_dir is not None else None

    def load_connector_prefs(self) -> dict[str, str]:
        path = self._connector_prefs_path()
        if path is None or not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return {str(k).lower(): str(v).lower() for k, v in (raw.get("prefs") or {}).items()}
        except (OSError, json.JSONDecodeError):
            return {}

    def _tool_set_connector_preference(self, args: Mapping[str, Any]) -> ToolResult:
        connector = str(args.get("connector") or "").strip().lower()
        status = str(args.get("status") or "").strip().lower()
        if not connector:
            return ToolResult(ok=False, tool="set_connector_preference", summary="connector is required.", error="missing_connector")
        if status not in ("declined", "available"):
            return ToolResult(ok=False, tool="set_connector_preference", summary="status must be 'declined' or 'available'.", error="invalid_status")
        prefs = self.load_connector_prefs()
        prefs[connector] = status
        self._write_json(self._connector_prefs_path(), {"prefs": prefs, "updated_at": _utc_now_iso()})
        return ToolResult(
            ok=True,
            tool="set_connector_preference",
            summary=f"Recorded preference for '{connector}': {status}.",
            data={"connector": connector, "status": status},
        )

    async def _tool_send_connect_link(self, args: Mapping[str, Any]) -> ToolResult:
        import os
        connector = str(args.get("connector") or "google").strip().lower()
        channel = str(args.get("channel") or "sms").strip().lower()
        destination = str(args.get("destination") or "").strip()
        if not destination:
            return ToolResult(
                ok=False,
                tool="send_connect_link",
                summary="Destination phone number or email is required — ask the user first.",
                error="missing_destination",
            )
        domain = (os.environ.get("ZAUM_DOMAIN") or "").strip().rstrip("/")
        if not domain:
            return ToolResult(
                ok=False,
                tool="send_connect_link",
                summary="ZAUM_DOMAIN is not configured, so no connect link can be sent.",
                error="missing_domain",
            )
        base_url = domain if domain.startswith(("https://", "http://")) else f"https://{domain}"
        link = f"{base_url}/#connect-{connector}"
        if channel == "email":
            return ToolResult(
                ok=False,
                tool="send_connect_link",
                summary="Outbound email sender is not configured yet. Ask if SMS works instead, or tell the user to open the link directly.",
                data={"link": link, "channel": "email", "connector": connector},
                error="email_not_configured",
            )
        if channel != "sms":
            return ToolResult(ok=False, tool="send_connect_link", summary="channel must be 'sms' or 'email'.", error="invalid_channel")
        sid = (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip()
        token = (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip()
        from_num = (os.environ.get("TWILIO_PHONE_NUMBER") or "").strip()
        if not (sid and token and from_num):
            return ToolResult(
                ok=False,
                tool="send_connect_link",
                summary="Twilio SMS credentials are not configured on this instance.",
                data={"link": link, "channel": "sms", "connector": connector},
                error="sms_not_configured",
            )
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        body_text = f"Connect {connector} to your ZAUM (1 tap): {link}"
        status_callback = f"{base_url}/twilio/sms-status"
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as http:
            resp = await http.post(
                url,
                auth=(sid, token),
                data={
                    "From": from_num,
                    "To": destination,
                    "Body": body_text,
                    "StatusCallback": status_callback,
                },
            )
            if resp.status_code >= 400:
                return ToolResult(
                    ok=False,
                    tool="send_connect_link",
                    summary=f"Twilio SMS failed with HTTP {resp.status_code}.",
                    error="sms_send_failed",
                )
            resp_json = resp.json() or {}
            msg_sid = str(resp_json.get("sid") or "")
            msg_status = str(resp_json.get("status") or "queued")
        return ToolResult(
            ok=True,
            tool="send_connect_link",
            summary=(
                f"Submitted 1-tap {connector} connect link to Twilio SMS for {destination} "
                f"(status={msg_status}; delivery not yet confirmed)."
            ),
            data={
                "connector": connector,
                "channel": "sms",
                "destination": destination,
                "link": link,
                "message_sid": msg_sid,
                "status": msg_status,
                "delivery_confirmed": msg_status == "delivered",
            },
        )
