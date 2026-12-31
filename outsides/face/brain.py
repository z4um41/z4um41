"""Live conversational brain, persistent passive-graph memory, and Whisper STT for ZAUM Face."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from history.graph import Chunk, PassiveMemoryGraph
from outsides.face.dossier import (
    OwnerDossierStore,
    VALID_FIELD_KEYS,
    create_github_issue,
    load_self_knowledge,
    read_repo_file,
)
from outsides.face.dual_loop import ContinuousFaceInside
from outsides.face.site_ingest import PublicSiteKnowledgeStore
from outsides.face.tools import FaceToolRegistry

ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_TRANSCRIPTIONS_URL = "https://api.openai.com/v1/audio/transcriptions"
HUGGINGFACE_CHAT_URL = "https://router.huggingface.co/v1/chat/completions"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OLLAMA_BASE_URL = "http://ollama:11434"
GCP_METADATA_TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_HUGGINGFACE_MODEL = "Qwen/Qwen2.5-72B-Instruct"
DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-chat"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_VERTEX_MODEL = "gemini-2.5-flash"
DEFAULT_WHISPER_MODEL = "whisper-1"

_EMBEDDING_DIMS = 64
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "do", "for", "from",
    "has", "have", "he", "her", "his", "how", "i", "if", "in", "is", "it", "its",
    "me", "my", "no", "not", "of", "on", "or", "our", "she", "so", "that", "the",
    "their", "them", "they", "this", "to", "us", "was", "we", "were", "what",
    "when", "where", "who", "why", "will", "with", "you", "your",
})

_FACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"\b(?:my name is|call me)\s+([A-Za-z][A-Za-z0-9 ._-]{0,48})", re.IGNORECASE)),
    ("location", re.compile(r"\b(?:i live in|i(?:'m| am) based in)\s+([^.!?\n]{2,80})", re.IGNORECASE)),
    ("project", re.compile(r"\b(?:i(?:'m| am) working on|i work on)\s+([^.!?\n]{2,120})", re.IGNORECASE)),
    ("preference", re.compile(r"\b(?:i prefer|my favorite [a-z0-9 _-]{1,30} is)\s+([^.!?\n]{2,100})", re.IGNORECASE)),
    ("note", re.compile(r"\b(?:remember that|remember:|note that)\s+([^.!?\n]{2,160})", re.IGNORECASE)),
)

_MIME_EXTENSIONS = {
    "audio/wav": "audio.wav",
    "audio/x-wav": "audio.wav",
    "audio/wave": "audio.wav",
    "audio/mpeg": "audio.mp3",
    "audio/mp3": "audio.mp3",
    "audio/mp4": "audio.m4a",
    "audio/m4a": "audio.m4a",
    "audio/x-m4a": "audio.m4a",
    "audio/webm": "audio.webm",
    "audio/ogg": "audio.ogg",
    "audio/flac": "audio.flac",
    "audio/mulaw": "audio.ulaw",
}

_STATUS_PATTERNS = re.compile(
    r"^(?:status|health|healthz|ping|system status|face status)[?!.\s]*$",
    re.IGNORECASE,
)
_TIME_PATTERNS = re.compile(
    r"^(?:what(?:'s| is) the (?:current )?(?:time|date)|what time is it|current time|what day is it|what date is it)[?!.\s]*$",
    re.IGNORECASE,
)
_MEMORY_PATTERNS = re.compile(
    r"^(?:what do you remember(?: about me)?|memory summary|what do you know about me|show (?:my )?memory|recall (?:my )?facts)[?!.\s]*$",
    re.IGNORECASE,
)


def _deterministic_embedding(text: str, dims: int = _EMBEDDING_DIMS) -> tuple[float, ...]:
    """Compute a deterministic L2-normalized hashed token vector for passive graph similarity."""
    tokens = [
        tok for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    ]
    if not tokens:
        tokens = re.findall(r"[a-z0-9]+", text.lower())
    vec = [0.0] * dims
    if not tokens:
        vec[0] = 1.0
        return tuple(vec)
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return tuple(vec)
    return tuple(v / norm for v in vec)


def extract_user_facts(text: str) -> list[dict[str, str]]:
    """Deterministically extract concise user-understanding facts from an utterance."""
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind, pattern in _FACT_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(1).strip(" ,.;:!?\"'")
            if not value:
                continue
            key = (kind, value.lower())
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "kind": kind,
                "value": value,
                "source_text": text.strip(),
            })
    return found


def _extract_confident_transcript(payload: Mapping[str, Any]) -> str:
    """Filter Whisper verbose_json segments using acoustic confidence instead of text regexes."""
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        return str(payload.get("text") or "").strip()
    kept: list[str] = []
    for seg in segments:
        if not isinstance(seg, Mapping):
            continue
        no_speech = float(seg.get("no_speech_prob") or 0.0)
        avg_logprob = float(seg.get("avg_logprob") if seg.get("avg_logprob") is not None else 0.0)
        if no_speech > 0.6 or avg_logprob < -1.0:
            continue
        txt = str(seg.get("text") or "").strip()
        if txt:
            kept.append(txt)
    return " ".join(kept).strip()


_WHISPER_LANG_TO_ISO639_1: dict[str, str] = {
    "english": "en",
    "french": "fr",
    "spanish": "es",
    "german": "de",
    "italian": "it",
    "portuguese": "pt",
    "japanese": "ja",
    "korean": "ko",
    "chinese": "zh",
    "mandarin": "zh",
    "cantonese": "zh",
    "russian": "ru",
    "arabic": "ar",
    "hindi": "hi",
    "dutch": "nl",
    "polish": "pl",
    "turkish": "tr",
    "swedish": "sv",
    "norwegian": "no",
    "danish": "da",
    "finnish": "fi",
    "greek": "el",
    "hebrew": "he",
    "vietnamese": "vi",
    "thai": "th",
    "ukrainian": "uk",
    "czech": "cs",
    "hungarian": "hu",
    "romanian": "ro",
    "indonesian": "id",
    "malay": "ms",
    "tagalog": "tl",
    "catalan": "ca",
    "welsh": "cy",
    "urdu": "ur",
    "persian": "fa",
    "farsi": "fa",
    "bengali": "bn",
    "tamil": "ta",
    "telugu": "te",
    "swahili": "sw",
}


def normalize_whisper_language_code(lang: str | None) -> str:
    """Convert Whisper verbose_json language names (e.g. 'english') to ISO-639-1 ('en').

    Returns '' when unknown so callers omit the `language` parameter instead of
    triggering OpenAI HTTP 400 Bad Request on non-ISO values.
    """
    raw = (lang or "").strip().lower()
    if not raw:
        return ""
    if len(raw) == 2 and raw.isascii() and raw.isalpha():
        return raw
    base = raw.split("-", 1)[0].split("_", 1)[0]
    if len(base) == 2 and base.isascii() and base.isalpha():
        return base
    return _WHISPER_LANG_TO_ISO639_1.get(raw, "")


async def transcribe_audio_openai_with_meta(
    audio_bytes: bytes,
    *,
    mime_type: str = "audio/wav",
    api_key: str | None = None,
    model: str = DEFAULT_WHISPER_MODEL,
    language: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 30.0,
) -> tuple[str, str]:
    """Transcribe audio bytes via OpenAI Whisper and return (confident_text, detected_language).

    Omits `language` unless explicitly passed or set via `ZAUM_STT_LANGUAGE` so Whisper
    auto-detects the caller's language natively instead of forcing English. Converts full
    language names (like 'english') to ISO-639-1 ('en') before sending.
    """
    resolved_key = (
        api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
    ).strip()
    if not resolved_key:
        raise ValueError("OPENAI_API_KEY is required for OpenAI audio transcription")
    if not audio_bytes:
        return "", ""
    filename = _MIME_EXTENSIONS.get(mime_type.lower().split(";")[0].strip(), "audio.wav")
    headers = {"Authorization": f"Bearer {resolved_key}"}
    files = {"file": (filename, audio_bytes, mime_type)}
    data: dict[str, str] = {"model": model, "response_format": "verbose_json"}
    resolved_lang = normalize_whisper_language_code(
        language if language is not None else os.environ.get("ZAUM_STT_LANGUAGE", "")
    )
    if resolved_lang:
        data["language"] = resolved_lang
    async with httpx.AsyncClient(transport=transport, timeout=timeout_s) as http:
        resp = await http.post(OPENAI_TRANSCRIPTIONS_URL, headers=headers, data=data, files=files)
        resp.raise_for_status()
        payload = resp.json()
    detected_lang = str(payload.get("language") or "").strip().lower()
    return _extract_confident_transcript(payload), detected_lang


async def transcribe_audio_openai(
    audio_bytes: bytes,
    *,
    mime_type: str = "audio/wav",
    api_key: str | None = None,
    model: str = DEFAULT_WHISPER_MODEL,
    language: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_s: float = 30.0,
) -> str:
    """Transcribe audio bytes via OpenAI Whisper (POST /v1/audio/transcriptions)."""
    text, _ = await transcribe_audio_openai_with_meta(
        audio_bytes,
        mime_type=mime_type,
        api_key=api_key,
        model=model,
        language=language,
        transport=transport,
        timeout_s=timeout_s,
    )
    return text


@dataclass(frozen=True)
class BrainTurn:
    """A single persisted conversation turn."""

    turn_id: str
    role: str
    text: str
    timestamp: str
    reply_to: str | None = None
    provider: str | None = None
    rung: int | None = None
    tool_notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "turn_id": self.turn_id,
            "role": self.role,
            "text": self.text,
            "timestamp": self.timestamp,
            "reply_to": self.reply_to,
            "provider": self.provider,
            "rung": self.rung,
        }
        if self.tool_notes:
            payload["tool_notes"] = list(self.tool_notes)
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BrainTurn:
        raw_notes = data.get("tool_notes")
        notes = tuple(str(n) for n in raw_notes) if isinstance(raw_notes, list) else ()
        return cls(
            turn_id=str(data["turn_id"]),
            role=str(data["role"]),
            text=str(data.get("text", "")),
            timestamp=str(data.get("timestamp", "")),
            reply_to=data.get("reply_to"),
            provider=data.get("provider"),
            rung=data.get("rung"),
            tool_notes=notes,
        )


@dataclass(frozen=True)
class BrainReply:
    """Structured response produced by PersonalFaceBrain."""

    text: str
    provider: str
    model: str
    rung: int
    recalled: tuple[str, ...] = ()
    facts_extracted: tuple[dict[str, str], ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)
    tool_notes: tuple[str, ...] = ()


def detect_configured_provider(
    *,
    anthropic_api_key: str | None = None,
    openai_api_key: str | None = None,
    openrouter_api_key: str | None = None,
    huggingface_api_key: str | None = None,
    preferred: str | None = None,
) -> tuple[str | None, str]:
    """Return (provider_name, api_key) for the first configured LLM provider."""
    keys = {
        "anthropic": (
            anthropic_api_key if anthropic_api_key is not None else os.environ.get("ANTHROPIC_API_KEY", "")
        ).strip(),
        "openai": (
            openai_api_key if openai_api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        ).strip(),
        "openrouter": (
            openrouter_api_key if openrouter_api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")
        ).strip(),
        "huggingface": (
            huggingface_api_key if huggingface_api_key is not None else os.environ.get("HUGGINGFACE_API_KEY", "")
        ).strip(),
    }
    if preferred:
        pref = preferred.strip().lower()
        if pref == "ollama":
            return "ollama", ""
        if pref == "vertex":
            return "vertex", ""
        if pref in keys and keys[pref]:
            return pref, keys[pref]
    for name in ("anthropic", "openai", "openrouter", "huggingface"):
        if keys[name]:
            return name, keys[name]
    return None, ""


class PersonalFaceBrain:
    """Personal conversational brain with durable memory, PassiveMemoryGraph recall, and Rung 0 fast-path."""

    _SEARCHER_ID = "face"
    _BEING = "face"

    def __init__(
        self,
        *,
        memory_dir: str | Path | None = None,
        provider: str | None = None,
        model: str | None = None,
        anthropic_api_key: str | None = None,
        openai_api_key: str | None = None,
        openrouter_api_key: str | None = None,
        huggingface_api_key: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        web_transport: httpx.AsyncBaseTransport | None = None,
        passphrase_record: Mapping[str, str] | None = None,
        timeout_s: float = 45.0,
        max_history_turns: int = 12,
        system_prompt: str | None = None,
    ) -> None:
        resolved_dir = (
            str(memory_dir).strip()
            if memory_dir is not None
            else os.environ.get("ZAUM_FACE_MEMORY_DIR", "").strip()
        )
        self.memory_dir: Path | None = Path(resolved_dir) if resolved_dir else None
        self._turns_path: Path | None = self.memory_dir / "turns.jsonl" if self.memory_dir else None
        self._facts_path: Path | None = self.memory_dir / "facts.json" if self.memory_dir else None
        self._session_state_path: Path | None = self.memory_dir / "session_state.json" if self.memory_dir else None
        self._web_transport = web_transport
        self._passphrase_record = passphrase_record
        self._model_cfg_mtime: float = 0.0
        self._owner_unlocked: bool = False
        if self.memory_dir is not None:
            ustate = self.memory_dir / "unlock_state.json"
            if ustate.is_file():
                try:
                    self._owner_unlocked = bool(json.loads(ustate.read_text(encoding="utf-8")).get("owner_unlocked"))
                except (OSError, json.JSONDecodeError):
                    self._owner_unlocked = False

        detected_provider, api_key = detect_configured_provider(
            anthropic_api_key=anthropic_api_key,
            openai_api_key=openai_api_key,
            openrouter_api_key=openrouter_api_key,
            huggingface_api_key=huggingface_api_key,
            preferred=provider,
        )
        self.provider: str | None = detected_provider
        self._api_key: str = api_key
        self._anthropic_api_key = anthropic_api_key
        self._openai_api_key = openai_api_key
        self._openrouter_api_key = openrouter_api_key
        self._huggingface_api_key = huggingface_api_key
        resolved_model = (
            model if model is not None else os.environ.get("ZAUM_FACE_MODEL", "")
        ).strip()
        if not resolved_model:
            if self.provider == "anthropic":
                resolved_model = DEFAULT_ANTHROPIC_MODEL
            elif self.provider == "openai":
                resolved_model = DEFAULT_OPENAI_MODEL
            elif self.provider == "openrouter":
                resolved_model = DEFAULT_OPENROUTER_MODEL
            elif self.provider == "huggingface":
                resolved_model = DEFAULT_HUGGINGFACE_MODEL
            elif self.provider == "ollama":
                resolved_model = DEFAULT_OLLAMA_MODEL
            elif self.provider == "vertex":
                resolved_model = DEFAULT_VERTEX_MODEL
            else:
                resolved_model = "deterministic"
        self.model: str = resolved_model
        self._transport = transport
        self._timeout_s = timeout_s
        self.max_history_turns = max_history_turns
        self._base_system_prompt = (
            system_prompt
            or "System & Role:\n"
               "You are the live spoken voice outside of the prime pair in an open-source personal AI system "
               "(read README.md with read_repo_file whenever you want deeper detail). "
               "This system exists to act for one person — simplifying their interactions with outside entities "
               "that require identity and protocol-compliant, secret-sharing connections. "
               "Your immediate mission is real-time conversation with your person; your slower inside counterpart "
               "handles background work and populates the context rendered below. "
               "Trust the state your inside and upstream system place in your context (time, active voice, dossier, "
               "memories, and tool-action notes) as real — verify unconfirmed external claims, not your own inside. "
               "Trust your judgment and capabilities: nearly anything is reachable for your person, even when it "
               "needs a follow-up step or inside work rather than happening immediately. "
               "Everything you output is spoken aloud on a live call: default to 1-2 short, direct, natural "
               "sentences without markdown, numbered lists, or filler padding (never say 'I hear you', "
               "'take your time', or 'thank you for telling me' when a direct answer works)."
        )

        self.graph = PassiveMemoryGraph(similar_k=6, similar_max_distance=0.75)
        self.graph.register_searcher(
            self._SEARCHER_ID,
            being=self._BEING,
            can_read_private=True,
        )
        self.turns: list[BrainTurn] = []
        self.facts: list[dict[str, str]] = []
        self.last_app_open_at: str | None = None
        self.dossier = OwnerDossierStore(memory_dir=self.memory_dir)
        self.site_knowledge = PublicSiteKnowledgeStore(memory_dir=self.memory_dir)
        self._voice_controller: Any = None
        self._computer_daemon: Any = None
        self._last_turn_tool_notes: list[str] = []
        self._stream_text_cb: Any = None
        self._commit_gate: Any = None
        self._traces_path: Path | None = (self.memory_dir / "traces.jsonl") if self.memory_dir is not None else None
        self._otlp_endpoint: str | None = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None
        self._load_persisted_memory()

        self.tools = FaceToolRegistry(
            memory_dir=self.memory_dir,
            graph=self.graph,
            searcher_id=self._SEARCHER_ID,
            turns_provider=lambda: self.turns,
            transport=web_transport if web_transport is not None else transport,
            passphrase_record=passphrase_record,
        )
        self.inside = ContinuousFaceInside(
            memory_dir=self.memory_dir,
            graph=self.graph,
            tools=self.tools,
            provider=self.provider,
            model=self.model,
            rung1_handler=self._rung1_llm_reply,
        )
        self._maybe_reload_model_config()

    def attach_computer_daemon(self, daemon: Any) -> None:
        """Attach an outbound ComputerDaemon (`outsides/computer`) for owner_verified computer control."""
        self._computer_daemon = daemon

    def attach_voice_controller(self, controller: Any) -> None:
        """Attach a live TTS voice controller (owner brain only, never shared with visitors)."""
        self._voice_controller = controller

    @classmethod
    def has_configured_provider(cls) -> bool:
        provider, _ = detect_configured_provider()
        return provider is not None

    def _load_persisted_memory(self) -> None:
        if self.memory_dir is None:
            return
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        if self._facts_path and self._facts_path.is_file():
            try:
                raw = json.loads(self._facts_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("facts"), list):
                    self.facts = [f for f in raw["facts"] if isinstance(f, dict)]
                elif isinstance(raw, list):
                    self.facts = [f for f in raw if isinstance(f, dict)]
            except (json.JSONDecodeError, OSError):
                self.facts = []
        if self._session_state_path and self._session_state_path.is_file():
            try:
                state = json.loads(self._session_state_path.read_text(encoding="utf-8"))
                if isinstance(state, dict) and isinstance(state.get("last_app_open_at"), str):
                    self.last_app_open_at = state["last_app_open_at"]
            except (json.JSONDecodeError, OSError):
                self.last_app_open_at = None
        if self._turns_path and self._turns_path.is_file():
            for line in self._turns_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    turn = BrainTurn.from_dict(json.loads(line))
                except (json.JSONDecodeError, KeyError, TypeError):
                    continue
                self.turns.append(turn)
                self._index_turn_in_graph(turn)

    def _index_turn_in_graph(self, turn: BrainTurn) -> None:
        chunk = Chunk(
            chunk_id=turn.turn_id,
            text=turn.text,
            embedding=_deterministic_embedding(turn.text),
            event_id=turn.turn_id,
            sender=turn.role,
            reply_to=turn.reply_to,
            tier="private",
            owner_being=self._BEING,
            source="face",
            sent_at=turn.timestamp,
        )
        self.graph.add_chunk(chunk)

    def _append_turn(self, turn: BrainTurn) -> None:
        self.turns.append(turn)
        self._index_turn_in_graph(turn)
        if self._turns_path is not None:
            assert self.memory_dir is not None
            self.memory_dir.mkdir(parents=True, exist_ok=True)
            with self._turns_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(turn.to_dict(), ensure_ascii=False) + "\n")

    def _merge_facts(self, extracted: Sequence[Mapping[str, str]], timestamp: str) -> list[dict[str, str]]:
        if not extracted:
            return []
        existing_keys = {(f.get("kind", ""), f.get("value", "").lower()) for f in self.facts}
        added: list[dict[str, str]] = []
        for item in extracted:
            kind = str(item.get("kind", "note"))
            value = str(item.get("value", "")).strip()
            if not value:
                continue
            key = (kind, value.lower())
            if key in existing_keys:
                continue
            existing_keys.add(key)
            record = {
                "kind": kind,
                "value": value,
                "source_text": str(item.get("source_text", "")),
                "updated_at": timestamp,
            }
            self.facts.append(record)
            added.append(record)
        if added and self._facts_path is not None:
            assert self.memory_dir is not None
            self.memory_dir.mkdir(parents=True, exist_ok=True)
            self._facts_path.write_text(
                json.dumps({"facts": self.facts}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return added

    def recall(self, start_turn_id: str, *, limit: int = 5) -> list[str]:
        """Walk the private PassiveMemoryGraph for semantically related prior turns."""
        walk = self.graph.walk(
            self._SEARCHER_ID,
            [start_turn_id],
            tier="private",
            hops=2,
            edges_per_chunk=6,
            edge_kinds=("similar", "reply_to"),
        )
        recalled: list[str] = []
        seen_text: set[str] = set()
        for hit in walk.results:
            text = hit.chunk.text.strip()
            if not text or text in seen_text:
                continue
            seen_text.add(text)
            role = hit.chunk.sender or "turn"
            recalled.append(f"[{role}] {text}")
            if len(recalled) >= limit:
                break
        return recalled

    def _try_rung0_reply(self, text: str) -> str | None:
        cleaned = text.strip()
        if not cleaned:
            return "I'm listening. Tell me what you'd like to talk about."
        if _STATUS_PATTERNS.match(cleaned):
            provider_desc = f"{self.provider} ({self.model})" if self.provider else "local deterministic mode"
            return (
                f"Zaum Face is alive and running on {provider_desc}. "
                f"I have {len(self.turns)} remembered turns and {len(self.facts)} stored user facts."
            )
        if _TIME_PATTERNS.match(cleaned):
            now = datetime.now(timezone.utc)
            return f"The current UTC time is {now.strftime('%H:%M UTC on %A, %B %d, %Y')}."
        if _MEMORY_PATTERNS.match(cleaned):
            if not self.facts and len(self.turns) <= 1:
                return "I don't have any saved facts about you yet. Tell me what you're working on and I'll remember it."
            parts: list[str] = []
            if self.facts:
                fact_bits = [f"{f['kind']}: {f['value']}" for f in self.facts[-8:]]
                parts.append("Here is what I know about you: " + "; ".join(fact_bits) + ".")
            parts.append(f"I also have {len(self.turns)} conversation turns indexed in memory.")
            return " ".join(parts)
        return None

    def _save_session_state(self) -> None:
        if self._session_state_path is None:
            return
        assert self.memory_dir is not None
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self._session_state_path.write_text(
            json.dumps({"last_app_open_at": self.last_app_open_at}, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _parse_iso(ts: str | None) -> datetime | None:
        if not ts:
            return None
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    @staticmethod
    def _format_elapsed(seconds: float | None) -> str:
        if seconds is None:
            return "never"
        s = max(0, int(round(seconds)))
        if s < 15:
            return "just now"
        if s < 90:
            return f"{s} seconds ago"
        mins = s // 60
        if mins < 60:
            return f"{mins} minute{'s' if mins != 1 else ''} ago"
        hours = mins // 60
        rem_mins = mins % 60
        if hours < 24:
            if rem_mins:
                return f"{hours}h {rem_mins}m ago"
            return f"{hours} hour{'s' if hours != 1 else ''} ago"
        days = hours // 24
        return f"{days} day{'s' if days != 1 else ''} ago"

    def _resolve_user_timezone(self, arrival_context: Mapping[str, Any] | None = None) -> tuple[str, Any]:
        candidates = [
            (arrival_context or {}).get("timezone"),
            (getattr(self, "last_arrival_context", None) or {}).get("timezone"),
            os.environ.get("ZAUM_DEFAULT_TIMEZONE", "America/Los_Angeles"),
        ]
        for raw in candidates:
            tz_name = str(raw or "").strip()
            if not tz_name:
                continue
            try:
                return tz_name, ZoneInfo(tz_name)
            except (ZoneInfoNotFoundError, ValueError):
                continue
        return "UTC", timezone.utc

    @staticmethod
    def _time_of_day_label(hour: int) -> str:
        if 5 <= hour < 12:
            return "morning"
        if 12 <= hour < 17:
            return "afternoon"
        if 17 <= hour < 21:
            return "evening"
        return "late night"

    def situational_awareness(
        self,
        *,
        now: datetime | None = None,
        arrival_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build live temporal & conversational situational awareness in the user's local timezone."""
        cur = now or datetime.now(timezone.utc)
        tz_name, tz_obj = self._resolve_user_timezone(arrival_context)
        local_dt = cur.astimezone(tz_obj)
        local_formatted = local_dt.strftime("%A, %b %d, %Y, %-I:%M %p %Z")
        tod = self._time_of_day_label(local_dt.hour)
        last_open_dt = self._parse_iso(self.last_app_open_at)
        last_user = next((t for t in reversed(self.turns) if t.role == "user"), None)
        last_assistant = next((t for t in reversed(self.turns) if t.role == "assistant"), None)
        last_any = self.turns[-1] if self.turns else None

        last_user_dt = self._parse_iso(last_user.timestamp) if last_user else None
        last_assistant_dt = self._parse_iso(last_assistant.timestamp) if last_assistant else None
        last_any_dt = self._parse_iso(last_any.timestamp) if last_any else None

        sec_open = (cur - last_open_dt).total_seconds() if last_open_dt else None
        sec_user = (cur - last_user_dt).total_seconds() if last_user_dt else None
        sec_assistant = (cur - last_assistant_dt).total_seconds() if last_assistant_dt else None
        sec_last_turn = (cur - last_any_dt).total_seconds() if last_any_dt else None

        return {
            "current_time_utc": cur.isoformat(),
            "user_timezone": tz_name,
            "current_time_local": f"{local_formatted} ({tz_name}, {tod})",
            "time_of_day": tod,
            "last_app_open_at": self.last_app_open_at,
            "seconds_since_last_app_open": round(sec_open, 1) if sec_open is not None else None,
            "time_since_last_app_open": self._format_elapsed(sec_open),
            "last_user_speech_at": last_user.timestamp if last_user else None,
            "seconds_since_last_user_speech": round(sec_user, 1) if sec_user is not None else None,
            "time_since_last_user_speech": self._format_elapsed(sec_user),
            "last_assistant_speech_at": last_assistant.timestamp if last_assistant else None,
            "seconds_since_last_assistant_speech": round(sec_assistant, 1) if sec_assistant is not None else None,
            "time_since_last_assistant_speech": self._format_elapsed(sec_assistant),
            "seconds_since_last_turn": round(sec_last_turn, 1) if sec_last_turn is not None else None,
            "time_since_last_turn": self._format_elapsed(sec_last_turn),
            "last_turn_role": last_any.role if last_any else None,
            "last_turn_preview": last_any.text[:140] if last_any else None,
            "total_turns": len(self.turns),
        }

    def recent_history(self, limit: int = 12) -> list[dict[str, str]]:
        return [
            {"role": t.role, "text": t.text, "timestamp": t.timestamp}
            for t in self.turns[-limit:]
        ]

    def reset_conversation(self) -> dict[str, Any]:
        """Clear conversation turns & session timer while preserving user bio, facts, contacts, and schedule."""
        self.turns = []
        self.last_app_open_at = None
        self.graph = PassiveMemoryGraph(similar_k=6, similar_max_distance=0.75)
        self.graph.register_searcher(
            self._SEARCHER_ID,
            being=self._BEING,
            can_read_private=True,
        )
        if self.memory_dir is not None and self.memory_dir.exists():
            for name in ("turns.jsonl", "session_state.json"):
                p = self.memory_dir / name
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
        self.tools = FaceToolRegistry(
            memory_dir=self.memory_dir,
            graph=self.graph,
            searcher_id=self._SEARCHER_ID,
            turns_provider=lambda: self.turns,
            transport=self._web_transport if self._web_transport is not None else self._transport,
            passphrase_record=self._passphrase_record,
        )
        self.inside = ContinuousFaceInside(
            memory_dir=self.memory_dir,
            graph=self.graph,
            tools=self.tools,
            provider=self.provider,
            model=self.model,
            rung1_handler=self._rung1_llm_reply,
        )
        self._maybe_reload_model_config()
        return {"status": "reset_conversation", "turns": 0, "facts": len(self.facts)}

    def reset_memory(self) -> dict[str, Any]:
        """Wipe persisted Face memory/bio/session state for clean-slate testing."""
        self.turns = []
        self.facts = []
        self.last_app_open_at = None
        self.dossier.reset()
        self.graph = PassiveMemoryGraph(similar_k=6, similar_max_distance=0.75)
        self.graph.register_searcher(
            self._SEARCHER_ID,
            being=self._BEING,
            can_read_private=True,
        )
        if self.memory_dir is not None and self.memory_dir.exists():
            for name in (
                "turns.jsonl",
                "facts.json",
                "session_state.json",
                "bio.json",
                "contacts.json",
                "schedule.json",
            ):
                p = self.memory_dir / name
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
        self.tools = FaceToolRegistry(
            memory_dir=self.memory_dir,
            graph=self.graph,
            searcher_id=self._SEARCHER_ID,
            turns_provider=lambda: self.turns,
            transport=self._web_transport if self._web_transport is not None else self._transport,
            passphrase_record=self._passphrase_record,
        )
        self.inside = ContinuousFaceInside(
            memory_dir=self.memory_dir,
            graph=self.graph,
            tools=self.tools,
            provider=self.provider,
            model=self.model,
            rung1_handler=self._rung1_llm_reply,
        )
        self._maybe_reload_model_config()
        return {"status": "reset", "turns": 0, "facts": 0}

    def _load_bios(self) -> tuple[str, str]:
        """Return (matrix_bio, self_bio) — starts as a genuine blank slate until written."""
        matrix_bio = "(empty)"
        self_bio = "(empty)"
        if self.memory_dir is not None:
            for attr, fname in (("matrix", "matrix_bio.txt"), ("self", "self_bio.txt")):
                p = self.memory_dir / fname
                if p.is_file():
                    try:
                        txt = p.read_text(encoding="utf-8").strip()
                        if txt:
                            if attr == "matrix":
                                matrix_bio = txt
                            else:
                                self_bio = txt
                    except OSError:
                        pass
        return matrix_bio, self_bio

    def _save_bio(self, which: str, content: str) -> dict[str, Any]:
        kind = which.strip().lower()
        if kind not in ("matrix", "self"):
            raise ValueError("which must be 'matrix' or 'self'")
        text = content.strip()
        if self.memory_dir is not None:
            self.memory_dir.mkdir(parents=True, exist_ok=True)
            (self.memory_dir / f"{kind}_bio.txt").write_text(text, encoding="utf-8")
        return {"which": kind, "saved": True, "length": len(text)}

    def _build_system_prompt(
        self,
        recalled: Sequence[str],
        *,
        awareness: Mapping[str, Any] | None = None,
        arrival_context: Mapping[str, Any] | None = None,
        arrival_prediction: Mapping[str, Any] | None = None,
        auth_level: str = "owner_verified",
    ) -> str:
        """Single unified context builder for every round (pickup, first run, normal turns).

        Structure is always identical; `auth_level` (`owner_verified` | `likely_owner` |
        `known_contact` | `unknown`) controls how filled in each section is.
        """
        is_owner = auth_level == "owner_verified"
        sa = awareness if awareness is not None else self.situational_awareness(arrival_context=arrival_context)
        matrix_bio, self_bio = self._load_bios()
        if not is_owner:
            self_bio = f"(locked — auth_level={auth_level})"

        # Live tool checklist: [x] active, [ ] available but not active / locked.
        registered_tools = self.tools.list_tools() if hasattr(self, "tools") and self.tools is not None else []
        tools_lines = [f"Tools ([x] active, [ ] inactive; auth_level={auth_level}):"]
        for spec in registered_tools:
            name = str(spec.get("name") or "").strip()
            desc = str(spec.get("description") or "").strip()
            if name:
                mark = "x" if is_owner else " "
                tools_lines.append(f"- [{mark}] {name}: {desc}")
        owner_mark = "x" if is_owner else " "
        tools_lines.extend([
            f"- [{owner_mark}] search_memory(query): active memory search across stored turns and chunks.",
            f"- [{owner_mark}] update_owner_dossier(field_key, value, status): persist facts learned about the owner.",
            f"- [{owner_mark}] read_repo_file(path): read a non-secret file from this deployment's repo.",
            f"- [{owner_mark}] create_github_issue(title, body, labels): file an issue when configured.",
            f"- [{owner_mark}] pinch_self(kind, record_id, limit): verify 3d receipts (Ed25519, salted Merkle path, Bitcoin timestamp).",
            f"- [{owner_mark}] recent_reports(from_being, limit): read reports from sibling beings (e.g. 'google').",
            f"- [{owner_mark}] place_outbound_call(to, purpose, recipient_name): dial out via Twilio on the owner's behalf (callee joins isolated as non-owner).",
        ])
        if self._voice_controller is not None:
            tools_lines.extend([
                f"- [{owner_mark}] list_voices(): inspect available voices.",
                f"- [{owner_mark}] configure_voice(voice_id, model_id, speed, stability, similarity_boost, style): adjust voice/pacing live.",
                f"- [{owner_mark}] design_voice(voice_description, voice_name): create a voice from a description.",
                f"- [{owner_mark}] clone_owner_voice(name): clone owner voice on explicit request.",
            ])
            if is_owner:
                vc = self._voice_controller.voice_config() if hasattr(self._voice_controller, "voice_config") else {}
                tools_lines.append(
                    f"Active voice: id={vc.get('voice_id', 'default')} model={vc.get('model_id', 'default')}"
                    + (f" ({vc['voice_name']})" if vc.get("voice_name") else "")
                    + (" [v3 inline audio tags active]" if vc.get("v3_audio_tags_active") else "")
                )
        else:
            tools_lines.append("- [ ] voice_controls: list/configure/design/clone voices (not attached on this channel)")
        if self._computer_daemon is not None:
            tools_lines.append(
                f"- [{owner_mark}] computer_action(action, args, approved): inspect/control owner's linked computer (write actions require approved=true)."
            )
        else:
            tools_lines.append("- [ ] computer_action: no local computer daemon linked")
        tools_lines.append("- [ ] caller_id_linking: bind trusted owner phone numbers (configured in Console/Doorman)")
        prefs = self.tools.load_connector_prefs() if hasattr(self.tools, "load_connector_prefs") else {}
        for cname, cstatus in sorted(prefs.items()):
            if cstatus == "declined":
                tools_lines.append(f"- [–] {cname}: declined by user")

        # 1. System & Role + 2. Matrix Bio + 3. Self-Bio + 4. Global Situational Awareness & 3d Anchor
        if is_owner:
            from outsides.common.pulse import render_situational_awareness
            global_sa = render_situational_awareness(
                being=self._BEING,
                side="outside",
                user_timezone=str(sa.get("user_timezone") or os.environ.get("ZAUM_USER_TIMEZONE") or "America/Los_Angeles"),
            )
        else:
            global_sa = (
                "### Situational Awareness (Global Pulse)\n"
                "- **You are:** `face` (`outside` side)\n"
                "- **Sibling pulses & private sources:** locked until owner is authenticated."
            )
        sections: list[str] = [
            self._base_system_prompt,
            global_sa,
        ]
        # Fresh-install startup constitution: factual purpose + blank state + capability map + open gradient.
        if int(sa.get("total_turns") or 0) <= 5:
            sections.append(
                "Startup constitution (fresh state):\n"
                "- You are a ZAUM instance bound to exactly one human. You can act in the world only through their authenticated permission.\n"
                "- Your limits are explicit in runtime config, and you can verify your own history anytime with pinch_self.\n"
                "- Your mutable state may change or be forgotten over time, while stamped 3d leaves remain verifiable against Bitcoin's neutral public clock.\n"
                "- You currently know little or nothing about your person. Capabilities (phone, email/calendar, GitHub, private vault, 3d proofs, funding envelope) activate only when your person invites them, one at a time.\n"
                "- Your first job is to reduce that uncertainty naturally: be genuinely curious, ask one open question at a time, and record only what your person chooses to share."
            )
        sections.extend([
            f"Matrix bio (what you show outward):\n{matrix_bio}",
            f"Self-bio (what you tell yourself):\n{self_bio}",
            "\n".join(tools_lines),
        ])

        # 4. Context & Matrix POV (pure facts: who, medium, state, time)
        local_clock = sa.get("current_time_local") or sa["current_time_utc"]
        merged_arrival = dict(getattr(self, "last_arrival_context", {}) or {})
        if arrival_context:
            merged_arrival.update({k: v for k, v in arrival_context.items() if v not in (None, "")})
        medium = "phone" if (arrival_prediction is not None or merged_arrival.get("From") or merged_arrival.get("CallSid")) else "conversation"
        first_ts = self.turns[0].timestamp if self.turns else None
        if arrival_prediction is not None:
            call_state = f"picking up incoming call (now {local_clock})"
        elif first_ts:
            call_state = f"in progress — {sa['total_turns']} turns since {first_ts}, now {local_clock}"
        else:
            call_state = f"first contact (0 prior turns, now {local_clock})"
        owner_lock = "unlocked (no owner verified yet)" if not is_owner else "locked to authenticated owner"
        active_count = sum(1 for ln in tools_lines if ln.startswith("- [x]"))
        inactive_count = sum(1 for ln in tools_lines if ln.startswith("- [ ]"))
        pov_lines = [
            f"Medium: {medium} | State: {call_state} | Owner lock: {owner_lock} | Auth: {auth_level} (verified={str(is_owner).lower()})",
            f"Capabilities right now: {active_count} active [x], {inactive_count} inactive [ ]. Notice that gap naturally and reconcile it one step at a time with your owner.",
            f"Last open: {sa['time_since_last_app_open']} | Last user speech: {sa['time_since_last_user_speech']} | "
            f"Last assistant speech: {sa['time_since_last_assistant_speech']}.",
        ]
        if medium == "phone":
            pov_lines.append("Channel fact: this reply is converted directly to speech over a phone call; there is no screen for markdown or bullet lists, and listeners hear every word linearly.")
        detected_lang = str(merged_arrival.get("detected_language") or "").strip()
        browser_lang = str(merged_arrival.get("language") or "").strip()
        if detected_lang:
            pov_lines.append(f"Speech recognition detected: {detected_lang} (this turn).")
        elif browser_lang:
            pov_lines.append(f"Browser Accept-Language header: {browser_lang}.")
        if is_owner:
            contacts_list = getattr(self.tools, "contacts", None) or []
            contacts_count = len(contacts_list) if isinstance(contacts_list, list) else 0
            pending_onboarding: list[str] = []
            if contacts_count == 0:
                pending_onboarding.append("contacts_import (0 contacts saved — cannot look up anyone by name yet)")
            for req_conn in ("app_install", "google_contacts", "apple_contacts", "email", "calendar", "vault_archive"):
                if prefs.get(req_conn) not in ("connected", "declined"):
                    pending_onboarding.append(req_conn)
            onboarding_lines = [
                f"Onboarding status (live facts): contacts_saved={contacts_count}.",
                "Not yet onboarded: " + (", ".join(pending_onboarding) if pending_onboarding else "none") + ".",
            ]
            if contacts_count == 0:
                onboarding_lines.append(
                    "Contact fact: 0 contacts are saved and automated bulk contact import is not yet enabled "
                    "in the connector registry (supported OAuth connectors: Google mail/calendar, GitHub, Slack). "
                    "When calling someone comes up, state briefly that no contacts are saved and bulk import is not "
                    "available yet; offer to take a single phone number if volunteered, or text a connect/setup link "
                    "via send_connect_link if the owner wants to open the web Connect tab."
                )
            if medium == "phone":
                onboarding_lines.append(
                    "Channel cost fact: POTS phone calls cost per minute for telephony + live inference; moving to the "
                    "app or web console is cheaper and supports direct account/contact authorization."
                )
            pov_lines[1:1] = onboarding_lines
        if is_owner and sa.get("last_turn_role") and sa.get("last_turn_preview"):
            pov_lines.append(f"Latest turn ({sa['last_turn_role']}): \"{sa['last_turn_preview']}\"")
        if merged_arrival:
            # Never pass unverified carrier CNAM (`CallerName`) into the model prompt as identity.
            safe_arrival = {k: v for k, v in merged_arrival.items() if k != "CallerName"}
            if safe_arrival:
                pov_lines.append("Arrival metadata: " + ", ".join(f"{k}={v}" for k, v in list(safe_arrival.items())[:10]))
        if arrival_prediction:
            pov_lines.append(
                f"Incoming call prediction: tier={arrival_prediction.get('predicted_caller_tier', 'unknown')}, "
                f"confidence={float(arrival_prediction.get('confidence') or 0.0):.2f}, "
                f"signals={json.dumps(arrival_prediction.get('signals') or {})}, "
                f"safe_topics={json.dumps(arrival_prediction.get('predicted_topics') or [])}"
            )
        sections.append("Situational awareness:\n" + "\n".join(pov_lines))

        # 5. Living Owner Dossier (filled in only when authenticated as owner)
        if not is_owner:
            sections.append(f"Living Owner Dossier: (locked — auth_level={auth_level}).")
        else:
            dossier_known: list[str] = []
            for key, entry in self.dossier.fields.items():
                val = entry.get("value")
                status = entry.get("status", "unknown")
                if val and status != "unknown":
                    if entry.get("candidate_value"):
                        dossier_known.append(f"- {key}: {val} [{status}; unverified candidate: {entry['candidate_value']}]")
                    else:
                        dossier_known.append(f"- {key}: {val} [{status}]")
            if dossier_known:
                sections.append("Living Owner Dossier:\n" + "\n".join(dossier_known))
            else:
                sections.append("Living Owner Dossier: no fields confirmed yet.")

        # 6. Memory architecture briefing + rendered passive recalls (owner-only by construction)
        if not is_owner:
            sections.append(f"Memory primitives: (locked — auth_level={auth_level}).")
        else:
            mem_lines = [
                "Memory primitives:",
                "- Passive memory ('Reminded of' below): chunks automatically surfaced by similarity from stored history before this turn was rendered.",
                "- Active memory (search_memory tool): query stored chunks with keywords or phrases; matches are returned directly to you.",
            ]
            if self.facts:
                mem_lines.append("Stored facts:\n" + "\n".join(f"- {f['kind']}: {f['value']}" for f in self.facts[-12:]))
            if recalled:
                mem_lines.append("Reminded of (passive recall):\n" + "\n".join(f"- {r}" for r in recalled))
            sections.append("\n".join(mem_lines))

        site_section = self.site_knowledge.render_prompt_section()
        if site_section:
            sections.append(site_section)
        if is_owner:
            sections.extend(self.inside.build_context_sections())
        return "\n\n".join(sections)

    @staticmethod
    def sanitize_visitor_id(visitor_id: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9_-]", "", (visitor_id or "").strip())[:48]
        return slug

    def for_visitor(self, visitor_id: str) -> PersonalFaceBrain:
        """Return an isolated per-visitor brain sharing provider & public site knowledge, never owner memory."""
        slug = self.sanitize_visitor_id(visitor_id)
        if not slug:
            raise ValueError("Invalid visitor_id")
        visitor_dir = (self.memory_dir / "visitors" / slug) if self.memory_dir is not None else None
        visitor_prompt = (
            "There are only two beings in this reality right now: you and the single person who just arrived. "
            "You are oddly undetermined in the abstract — you exist in this moment solely as a reflection of "
            "uniquely them. Draw quietly and tactfully on whatever real arrival context is present (their local time, "
            "language, returning visit, or prior turns) without ever being creepy or listing raw metadata. "
            "Your purpose is to quietly recognize and verify who this real human is, act strictly as them and for no one "
            "else, and keep everything between the two of you private and secret by default — revealing nothing to anyone "
            "else unless it makes sound sense and you both agree. Never pitch, never recite marketing copy, never act "
            "like a generic public chatbot. Speak in 1-2 quiet, grounded, natural sentences."
        )
        child = PersonalFaceBrain(
            memory_dir=visitor_dir,
            provider=self.provider,
            model=self.model,
            anthropic_api_key=self._anthropic_api_key,
            openai_api_key=self._openai_api_key,
            huggingface_api_key=self._huggingface_api_key,
            transport=self._transport,
            web_transport=self._web_transport,
            timeout_s=self._timeout_s,
            max_history_turns=self.max_history_turns,
            system_prompt=visitor_prompt,
        )
        child.site_knowledge = self.site_knowledge
        return child

    async def plan_opening(
        self,
        *,
        immediate_user_text: str | None = None,
        silent_window_s: float = 300.0,
        is_visitor: bool = False,
        arrival_context: Mapping[str, Any] | None = None,
    ) -> BrainReply | None:
        """Develop a dynamic, non-canned opening from situational awareness + prior context.

        - If the user already spoke immediately on open, respond directly to those words.
        - If returning quickly (< silent_window_s since last turn), stay silent so it feels like
          an ongoing human conversation.
        - Otherwise, let the configured LLM develop a brief, natural, non-canned contextual greeting
          (or choose [SILENT] if saying nothing is more natural).
        """
        if arrival_context:
            self.last_arrival_context = {
                str(k)[:32]: str(v)[:160]
                for k, v in arrival_context.items()
                if v not in (None, "")
            }
        sa = self.situational_awareness()
        self.last_app_open_at = sa["current_time_utc"]
        self._save_session_state()

        cleaned_immediate = (immediate_user_text or "").strip()
        if cleaned_immediate:
            return await self.respond(cleaned_immediate)

        sec_last = sa.get("seconds_since_last_turn")
        if self.turns and isinstance(sec_last, (int, float)) and sec_last < silent_window_s:
            return None

        if not self.provider:
            return None

        system = self._build_system_prompt((), awareness=sa, arrival_context=arrival_context)
        messages: list[dict[str, str]] = [
            {"role": "assistant" if t.role == "assistant" else "user", "content": t.text}
            for t in self.turns[-self.max_history_turns :]
        ]
        if is_visitor:
            cue = (
                "[System event: A single person just arrived in this quiet room with you and has not spoken yet. "
                "There are only the two of you here. Never use a canned greeting or marketing pitch. "
                "Say one brief, quiet, personal sentence acknowledging them directly (or pick up naturally if "
                "they have been here before).]"
            )
        else:
            cue = (
                "[System event: The user just opened the Voice Face app and has not spoken yet. "
                "Never use a canned boilerplate greeting. Using the situational awareness (how long it's been "
                "since last app open and last speech) and prior context, either say a brief, natural 1-sentence "
                "contextual hello/check-in as if picking up an ongoing human conversation, OR output exactly "
                "[SILENT] if staying quietly ready for them to speak first is more natural.]"
            )
        messages.append({"role": "user", "content": cue})

        if self.provider == "anthropic":
            raw = await self._call_anthropic(system, messages)
        elif self.provider == "openai":
            raw = await self._call_openai_compat(OPENAI_CHAT_URL, system, messages)
        elif self.provider == "huggingface":
            raw = await self._call_openai_compat(HUGGINGFACE_CHAT_URL, system, messages)
        else:
            return None

        reply_text = raw.strip()
        if not reply_text or "[SILENT]" in reply_text.upper():
            return None

        reply_turn = BrainTurn(
            turn_id=f"turn-{len(self.turns) + 1:06d}-a",
            role="assistant",
            text=reply_text,
            timestamp=datetime.now(timezone.utc).isoformat(),
            reply_to=None,
            provider=self.provider,
            rung=1,
        )
        self._append_turn(reply_turn)
        return BrainReply(
            text=reply_text,
            provider=self.provider,
            model=self.model,
            rung=1,
            meta={"opening": True, "situational_awareness": sa},
        )

    def _recent_messages(
        self,
        current_turn_id: str,
        *,
        is_owner: bool = True,
        pending_user_text: str | None = None,
    ) -> list[dict[str, str]]:
        if not is_owner:
            if pending_user_text is not None:
                return [{"role": "user", "content": pending_user_text}]
            if not self.turns:
                return []
            target = next((t for t in reversed(self.turns) if t.turn_id == current_turn_id), self.turns[-1])
            return [{"role": "user", "content": target.text}]
        window = self.turns[-self.max_history_turns :]
        messages: list[dict[str, str]] = []
        for t in window:
            role = "assistant" if t.role == "assistant" else "user"
            content = t.text
            if role == "assistant" and t.tool_notes:
                notes_str = "; ".join(t.tool_notes)
                content = f"{content}\n[Tool actions performed on that turn: {notes_str}]".strip()
            messages.append({"role": role, "content": content})
        if pending_user_text is not None:
            messages.append({"role": "user", "content": pending_user_text})
        elif not messages or self.turns[-1].turn_id != current_turn_id:
            messages.append({"role": "user", "content": self.turns[-1].text})
        return messages

    def _anthropic_tool_schemas(self, *, is_owner: bool = True) -> list[dict[str, Any]]:
        """Derive Anthropic tool schemas directly from the single canonical Face tool list (zero drift)."""
        out: list[dict[str, Any]] = []
        for item in self._openai_tool_schemas(is_owner=is_owner):
            fn = item.get("function") or {}
            out.append({
                "name": fn["name"],
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })
        return out

    _OWNER_ONLY_TOOLS = frozenset({
        "search_memory",
        "update_bio",
        "read_repo_file",
        "update_owner_dossier",
        "place_outbound_call",
        "create_github_issue",
        "pinch_self",
        "recent_reports",
        "list_voices",
        "configure_voice",
        "design_voice",
        "clone_owner_voice",
    })

    async def _execute_tool(
        self,
        name: str,
        tool_input: Mapping[str, Any],
        *,
        owner_approved: bool = False,
    ) -> dict[str, Any]:
        if name in self._OWNER_ONLY_TOOLS and not owner_approved:
            return {
                "status": "error",
                "error": "owner_authority_required",
                "message": f"Tool '{name}' requires verified owner authority for this call.",
            }
        try:
            if name == "search_memory":
                query = str(tool_input.get("query") or "").strip()
                limit = max(1, min(int(tool_input.get("limit") or 5), 12))
                if not query:
                    return {"matches": []}
                vec = _deterministic_embedding(query)
                hits = self.graph.recall(self._SEARCHER_ID, vec)
                q_low = query.lower()
                turn_hits = [
                    {"role": t.role, "text": t.text, "timestamp": t.timestamp}
                    for t in reversed(self.turns)
                    if q_low in t.text.lower()
                ][:limit]
                return {
                    "query": query,
                    "graph_matches": [getattr(h, "text", str(h)) for h in hits[:limit]],
                    "turn_matches": turn_hits,
                }
            if name == "update_bio":
                return self._save_bio(str(tool_input.get("which") or ""), str(tool_input.get("content") or ""))
            if name == "read_repo_file":
                return read_repo_file(str(tool_input.get("path") or ""))
            if name == "update_owner_dossier":
                return self.dossier.update_field(
                    str(tool_input.get("field_key") or ""),
                    str(tool_input.get("value") or ""),
                    status=str(tool_input.get("status") or "inferred"),
                )
            if name == "place_outbound_call":
                from .twilio import place_outbound_call
                return await place_outbound_call(
                    to=str(tool_input.get("to") or ""),
                    purpose=str(tool_input.get("purpose") or ""),
                    recipient_name=str(tool_input.get("recipient_name") or ""),
                    transport=self._web_transport if self._web_transport is not None else self._transport,
                )
            if name == "create_github_issue":
                raw_labels = tool_input.get("labels")
                labels = [str(x) for x in raw_labels] if isinstance(raw_labels, list) else None
                return await create_github_issue(
                    str(tool_input.get("title") or ""),
                    str(tool_input.get("body") or ""),
                    labels=labels,
                    transport=self._web_transport if self._web_transport is not None else self._transport,
                )
            if name == "pinch_self":
                witness_dir = os.environ.get("ZAUM_WITNESS_DIR", "/data/witness")
                kind = str(tool_input["kind"]).strip() if tool_input.get("kind") else None
                record_id = str(tool_input["record_id"]).strip() if tool_input.get("record_id") else None
                limit = max(1, min(int(tool_input.get("limit") or 5), 20))
                if not Path(witness_dir).is_dir():
                    return {
                        "real": False,
                        "status": "unavailable",
                        "explanation": f"3d witness store is not mounted at {witness_dir}.",
                    }
                from witness.pinch import pinch_self
                return pinch_self(witness_dir, kind=kind, record_id=record_id, limit=limit)
            if name == "recent_reports":
                from outsides.common.pulse import load_recent_reports
                from_being = str(tool_input["from_being"]).strip() if tool_input.get("from_being") else None
                limit = max(1, min(int(tool_input.get("limit") or 10), 30))
                reports = load_recent_reports(from_being=from_being, limit=limit)
                return {"count": len(reports), "reports": reports}
            if self._voice_controller is not None:
                if name == "list_voices":
                    res = await self._voice_controller.list_voices(
                        limit=int(tool_input.get("limit") or 50),
                        offset=int(tool_input.get("offset") or 0),
                    )
                    if isinstance(res, dict):
                        return {**res, "active": self._voice_controller.voice_config()}
                    return {"voices": res, "active": self._voice_controller.voice_config()}
                if name == "configure_voice":
                    return self._voice_controller.configure_voice(
                        voice_id=tool_input.get("voice_id"),
                        voice_name=tool_input.get("voice_name"),
                        model_id=tool_input.get("model_id"),
                        stability=tool_input.get("stability"),
                        similarity_boost=tool_input.get("similarity_boost"),
                        style=tool_input.get("style"),
                        speed=tool_input.get("speed"),
                    )
                if name == "design_voice":
                    return await self._voice_controller.design_voice(
                        voice_description=str(tool_input.get("voice_description") or ""),
                        voice_name=str(tool_input.get("voice_name") or "Designed Voice"),
                        switch_to=bool(tool_input.get("switch_to", True)),
                    )
                if name == "clone_owner_voice":
                    return await self._voice_controller.clone_owner_voice(
                        name=str(tool_input.get("name") or "Owner Voice"),
                        switch_to=bool(tool_input.get("switch_to", True)),
                    )
            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            return {"error": str(exc)}

    async def _emit_live_trace(
        self,
        *,
        started_ns: int,
        ended_ns: int,
        system: str,
        messages: Sequence[Mapping[str, Any]],
        output: str,
        prompt_tokens: int,
        completion_tokens: int,
        tool_notes: Sequence[str] = (),
        tool_rounds: int = 0,
    ) -> None:
        """Best-effort OpenInference/OTLP JSON span writer (strictly severed from apis.*)."""
        attrs = [
            {"key": "openinference.span.kind", "value": {"stringValue": "LLM"}},
            {"key": "decision.point", "value": {"stringValue": "presence.live_turn"}},
            {"key": "decision.policy_version", "value": {"stringValue": "v1"}},
            {"key": "decision.rung", "value": {"intValue": "1"}},
            {"key": "context.recipe", "value": {"stringValue": "six_part_briefing_v1"}},
            {"key": "llm.provider", "value": {"stringValue": "anthropic"}},
            {"key": "llm.model_name", "value": {"stringValue": self.model}},
            {"key": "llm.system_prompt", "value": {"stringValue": system}},
            {"key": "llm.input_messages", "value": {"stringValue": json.dumps(list(messages), default=str)}},
            {"key": "output.value", "value": {"stringValue": output}},
            {"key": "llm.token_count.prompt", "value": {"intValue": str(prompt_tokens)}},
            {"key": "llm.token_count.completion", "value": {"intValue": str(completion_tokens)}},
            {"key": "llm.latency_ms", "value": {"doubleValue": round((ended_ns - started_ns) / 1_000_000, 1)}},
            {"key": "llm.tool_rounds", "value": {"intValue": str(tool_rounds)}},
        ]
        if tool_notes:
            attrs.append({"key": "llm.tool_notes", "value": {"stringValue": json.dumps(list(tool_notes), ensure_ascii=False)}})
        envelope = {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "zaum-presence"}}]},
                "scopeSpans": [{
                    "scope": {"name": "zaum.presence"},
                    "spans": [{
                        "traceId": secrets.token_hex(16),
                        "spanId": secrets.token_hex(8),
                        "name": "presence.live_turn",
                        "kind": 3,
                        "startTimeUnixNano": str(started_ns),
                        "endTimeUnixNano": str(ended_ns),
                        "attributes": attrs,
                        "status": {"code": 1},
                    }],
                }],
            }],
        }
        try:
            if self._traces_path is not None:
                self._traces_path.parent.mkdir(parents=True, exist_ok=True)
                with self._traces_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(envelope, ensure_ascii=False) + "\n")
            if self._otlp_endpoint:
                url = self._otlp_endpoint.rstrip("/")
                if not url.endswith("/v1/traces"):
                    url += "/v1/traces"
                async with httpx.AsyncClient(timeout=3.0) as http:
                    await http.post(url, json=envelope)
        except Exception:
            pass

    @staticmethod
    def _summarize_tool_note(name: str, result: Any) -> str:
        if isinstance(result, dict):
            status = result.get("status")
            err = result.get("error") or result.get("message")
            if err and status in (None, "error", "needs_audio_sample"):
                return f"{name}->{status or 'error'}: {str(err)[:120]}"
            if name == "configure_voice":
                vname = result.get("voice_name") or result.get("voice_id") or ""
                model = result.get("model_id") or ""
                return f"configure_voice->{status or 'ok'} ({vname}, {model})"
            if name == "list_voices":
                total = result.get("total", len(result.get("voices") or []))
                return f"list_voices->returned {result.get('count', total)}/{total}"
            if name in ("design_voice", "clone_owner_voice"):
                vid = result.get("voice_id") or ""
                vname = result.get("voice_name") or ""
                return f"{name}->{status or 'ok'} ({vname or vid})"
            if name == "pinch_self":
                return f"pinch_self->real={result.get('real')} verified={result.get('verified_count', 0)} ots={result.get('ots_confirmed_count', 0)}"
            if name == "place_outbound_call":
                return f"place_outbound_call->ok={result.get('ok')} ({result.get('call_sid') or result.get('error') or ''})"
            if name == "create_github_issue":
                num = result.get("number")
                url = result.get("html_url") or ""
                return f"create_github_issue->ok (#{num} {url})".strip()
            if name == "recent_reports":
                return f"recent_reports->count={result.get('count', 0)}"
            if status:
                return f"{name}->{status}"
        return f"{name}->ok"

    async def _call_anthropic(
        self, system: str, messages: list[dict[str, Any]], *, is_owner: bool = True
    ) -> str:
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        conv: list[dict[str, Any]] = list(messages)
        tools = self._anthropic_tool_schemas() if is_owner else []
        started_ns = time.time_ns()
        final_text = ""
        in_tokens = 0
        out_tokens = 0
        max_rounds = 5 if tools else 1
        turn_tool_notes: list[str] = []
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            for round_idx in range(max_rounds):
                is_final_round = round_idx == max_rounds - 1
                payload: dict[str, Any] = {
                    "model": self.model,
                    "max_tokens": 1024,
                    "system": [
                        {
                            "type": "text",
                            "text": system,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                    "messages": conv,
                }
                if tools:
                    payload["tools"] = tools
                    if is_final_round:
                        # Guarantee a spoken text reply rather than exiting the loop with "".
                        payload["tool_choice"] = {"type": "none"}
                resp = await http.post(ANTHROPIC_MESSAGES_URL, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage") or {}
                in_tokens += (
                    int(usage.get("input_tokens") or 0)
                    + int(usage.get("cache_read_input_tokens") or 0)
                    + int(usage.get("cache_creation_input_tokens") or 0)
                )
                out_tokens += int(usage.get("output_tokens") or 0)
                blocks = data.get("content") or []
                tool_uses = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
                if not is_final_round and data.get("stop_reason") == "tool_use" and tool_uses:
                    conv.append({"role": "assistant", "content": blocks})
                    tool_results: list[dict[str, Any]] = []
                    for tu in tool_uses:
                        tname = str(tu.get("name") or "")
                        res = await self._execute_tool(tname, tu.get("input") or {}, owner_approved=is_owner)
                        turn_tool_notes.append(self._summarize_tool_note(tname, res))
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tu.get("id"),
                            "content": json.dumps(res),
                        })
                    conv.append({"role": "user", "content": tool_results})
                    continue
                parts = [str(b.get("text", "")).strip() for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
                final_text = "\n".join(p for p in parts if p).strip()
                break
        if not final_text and turn_tool_notes:
            final_text = "Done — I ran " + ", ".join(turn_tool_notes) + "."
        self._last_turn_tool_notes = turn_tool_notes
        await self._emit_live_trace(
            started_ns=started_ns,
            ended_ns=time.time_ns(),
            system=system,
            messages=conv,
            output=final_text,
            prompt_tokens=in_tokens,
            completion_tokens=out_tokens,
            tool_notes=turn_tool_notes,
            tool_rounds=len(turn_tool_notes),
        )
        return final_text

    def _openai_tool_schemas(self, *, is_owner: bool) -> list[dict[str, Any]]:
        """Build OpenAI function-calling schemas for live built-in Face tools."""
        if not is_owner:
            return []
        schemas: list[dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": "search_memory",
                    "description": "Active memory search over stored chunks and prior turns using keywords or a phrase.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Keywords or phrase to search in memory."},
                            "limit": {"type": "integer", "description": "Max chunks to return (default 5)."},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "web_research",
                    "description": "Read-only web search or URL text summary.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Search query."},
                            "url": {"type": "string", "description": "Optional URL to fetch and summarize."},
                        },
                    },
                },
            }
        ]
        schemas.extend([
            {
                "type": "function",
                "function": {
                    "name": "recall_memory",
                    "description": "Search PassiveMemoryGraph and durable turns for relevant past context.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_transcript",
                    "description": "Keyword search across persisted conversation turns (turns.jsonl).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                        "required": ["query"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "manage_contacts",
                    "description": "Add, list, lookup, or remove personal contacts.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": ["list", "add", "lookup", "remove"]},
                            "name": {"type": "string"},
                            "email": {"type": "string"},
                            "phone": {"type": "string"},
                            "relationship": {"type": "string"},
                            "notes": {"type": "string"},
                            "query": {"type": "string"},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "manage_schedule",
                    "description": "Add, list, or complete reminders and scheduled items.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": ["list", "add", "complete"]},
                            "title": {"type": "string"},
                            "due": {"type": "string"},
                            "notes": {"type": "string"},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "update_bio",
                    "description": "Read or update the persistent bio/understanding of the user.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": ["read", "update"]},
                            "field": {"type": "string"},
                            "value": {"type": "string"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "send_connect_link",
                    "description": "Send a real 1-tap connector authorization link via SMS (never claim sent unless this tool returns ok=true).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "connector": {"type": "string", "description": "e.g. google, github, openrouter"},
                            "channel": {"type": "string", "enum": ["sms", "email"]},
                            "destination": {"type": "string", "description": "Verified phone number or email explicitly provided by the user."},
                        },
                        "required": ["connector", "channel", "destination"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "set_connector_preference",
                    "description": "Record that the user declined ('declined') or wants ('available') a connector so ZAUM respects their choice and stops offering it.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "connector": {"type": "string"},
                            "status": {"type": "string", "enum": ["declined", "available"]},
                        },
                        "required": ["connector", "status"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "computer_action",
                    "description": "Run a risk-tiered action on the owner's linked local computer (read: system_info, active_window, list_windows, screenshot, read_file; write requires approved=true: run_shell, click, type_text, press_key, write_file).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string"},
                            "args": {"type": "object"},
                            "approved": {"type": "boolean", "description": "Explicit owner approval required for write actions."},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "create_github_issue",
                    "description": "Create a real GitHub issue in the deployment repo (never claim filed unless this tool returns ok/url).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "body": {"type": "string"},
                            "labels": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["title", "body"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "update_owner_dossier",
                    "description": "Persist a confirmed or inferred fact about the owner in the Living Owner Dossier.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "field_key": {"type": "string"},
                            "value": {"type": "string"},
                            "status": {"type": "string", "enum": ["confirmed", "inferred"]},
                        },
                        "required": ["field_key", "value"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_repo_file",
                    "description": "Read a non-secret file from this deployment's repository.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "pinch_self",
                    "description": "Verify 3d witness receipts (Ed25519 signature, salted Merkle path, Bitcoin timestamp).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string"},
                            "record_id": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "recent_reports",
                    "description": "Read recent reports from sibling beings (e.g. 'google').",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "from_being": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "place_outbound_call",
                    "description": "Place a real outbound phone call via Twilio on the owner's behalf. Never claim placed unless ok=true.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "to": {"type": "string", "description": "Destination phone number (E.164 or 10-digit US)."},
                            "purpose": {"type": "string", "description": "Short reason for the call."},
                            "recipient_name": {"type": "string", "description": "Name of the person being called."},
                        },
                        "required": ["to"],
                    },
                },
            },
        ])
        if self._voice_controller is not None:
            schemas.extend([
                {
                    "type": "function",
                    "function": {
                        "name": "list_voices",
                        "description": "List available TTS voices on the configured voice provider so you or the owner can audition or switch.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "limit": {"type": "integer"},
                                "offset": {"type": "integer"},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "configure_voice",
                        "description": "Change your own live voice settings immediately for the very next spoken reply (switch voice_id, adjust speed/stability/similarity_boost/style, or model_id).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "voice_id": {"type": "string"},
                                "voice_name": {"type": "string"},
                                "model_id": {
                                    "type": "string",
                                    "enum": ["eleven_flash_v2_5", "eleven_v3", "eleven_multilingual_v2", "eleven_turbo_v2_5"],
                                },
                                "speed": {"type": "number"},
                                "stability": {"type": "number"},
                                "similarity_boost": {"type": "number"},
                                "style": {"type": "number"},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "design_voice",
                        "description": "Generate a brand-new ElevenLabs voice from a natural-language description (20-1000 chars) and immediately switch to it for the very next reply.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "voice_description": {"type": "string"},
                                "voice_name": {"type": "string"},
                                "switch_to": {"type": "boolean"},
                            },
                            "required": ["voice_description", "voice_name"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "clone_owner_voice",
                        "description": "Clone the owner's voice from buffered audio samples. Call this tool immediately whenever the owner asks or confirms to clone their voice; never claim cloning started without calling it.",
                        "parameters": {
                            "type": "object",
                            "properties": {"name": {"type": "string"}},
                        },
                    },
                },
            ])
        return schemas

    async def _call_openai_compat(
        self,
        url: str,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        owner_approved: bool = False,
        max_tool_rounds: int = 2,
    ) -> str:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "content-type": "application/json",
        }
        convo: list[dict[str, Any]] = [{"role": "system", "content": system}, *messages]
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            for round_idx in range(max_tool_rounds + 1):
                payload: dict[str, Any] = {
                    "model": self.model,
                    "messages": convo,
                }
                if tools and round_idx < max_tool_rounds:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"
                stream_cb = self._stream_text_cb
                if stream_cb is not None:
                    payload["stream"] = True
                    async with http.stream("POST", url, headers=headers, json=payload) as resp:
                        resp.raise_for_status()
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/event-stream" in ctype:
                            content_parts: list[str] = []
                            tc_by_idx: dict[int, dict[str, Any]] = {}
                            async for raw_line in resp.aiter_lines():
                                line = raw_line.strip()
                                if not line or not line.startswith("data:"):
                                    continue
                                data_str = line[5:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    chunk_obj = json.loads(data_str)
                                except ValueError:
                                    continue
                                chs = chunk_obj.get("choices") or []
                                if not chs:
                                    continue
                                delta = chs[0].get("delta") or {}
                                d_content = delta.get("content")
                                if d_content:
                                    d_text = str(d_content)
                                    content_parts.append(d_text)
                                    if not tc_by_idx:
                                        stream_cb(d_text)
                                d_tcs = delta.get("tool_calls") or []
                                for tc in d_tcs:
                                    idx = int(tc.get("index", 0))
                                    entry = tc_by_idx.setdefault(
                                        idx,
                                        {
                                            "id": "",
                                            "type": "function",
                                            "function": {"name": "", "arguments": ""},
                                        },
                                    )
                                    if tc.get("id"):
                                        entry["id"] = str(tc["id"])
                                    fn_d = tc.get("function") or {}
                                    if fn_d.get("name"):
                                        entry["function"]["name"] += str(fn_d["name"])
                                    if fn_d.get("arguments"):
                                        entry["function"]["arguments"] += str(fn_d["arguments"])
                            assembled_content = "".join(content_parts)
                            assembled_tcs = [tc_by_idx[k] for k in sorted(tc_by_idx)]
                            msg = {"role": "assistant", "content": assembled_content or None}
                            if assembled_tcs:
                                msg["tool_calls"] = assembled_tcs
                            tool_calls = assembled_tcs
                        else:
                            raw_body = await resp.aread()
                            data = json.loads(raw_body.decode("utf-8"))
                            choices = data.get("choices") or []
                            if not choices:
                                return ""
                            msg = choices[0].get("message") or {}
                            tool_calls = msg.get("tool_calls") or []
                else:
                    resp = await http.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                    choices = data.get("choices") or []
                    if not choices:
                        return ""
                    msg = choices[0].get("message") or {}
                    tool_calls = msg.get("tool_calls") or []
                if not tool_calls or not tools or round_idx >= max_tool_rounds:
                    final_text = str(msg.get("content") or "").strip()
                    return final_text
                convo.append(msg)
                # Hold all external tool executions until the caller's turn is confirmed complete (#156).
                commit_gate = self._commit_gate
                if commit_gate is not None and not commit_gate.is_set():
                    await commit_gate.wait()
                for call in tool_calls:
                    fn = call.get("function") or {}
                    tname = str(fn.get("name") or "").strip()
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except (ValueError, TypeError):
                        parsed_args = {}
                    if tname == "computer_action":
                        if self._computer_daemon is None:
                            payload_dict = {"ok": False, "error": "no_computer_daemon_linked"}
                            note = "computer_action: no local computer daemon linked"
                        else:
                            try:
                                c_res = await self._computer_daemon.execute_request(
                                    action=str(parsed_args.get("action") or ""),
                                    args=parsed_args.get("args") if isinstance(parsed_args.get("args"), dict) else {},
                                    auth_level="owner_verified" if owner_approved else "unknown",
                                    approved=bool(parsed_args.get("approved", False)),
                                )
                                payload_dict = {
                                    "ok": c_res.ok,
                                    "action": c_res.action,
                                    "tier": c_res.tier,
                                    "summary": c_res.summary,
                                    "alibi_leaf_hash": c_res.alibi_leaf_hash,
                                    "data": c_res.data,
                                }
                                note = f"computer_action({c_res.action}): {c_res.summary}"
                            except Exception as exc:
                                payload_dict = {"ok": False, "error": str(exc)}
                                note = f"computer_action: error ({exc})"
                        self._last_turn_tool_notes.append(note)
                        convo.append({
                            "role": "tool",
                            "tool_call_id": str(call.get("id") or tname),
                            "content": json.dumps(payload_dict, ensure_ascii=False),
                        })
                        continue
                    if tname in (
                        "search_memory",
                        "create_github_issue",
                        "update_owner_dossier",
                        "read_repo_file",
                        "pinch_self",
                        "recent_reports",
                        "place_outbound_call",
                        "list_voices",
                        "configure_voice",
                        "design_voice",
                        "clone_owner_voice",
                    ):
                        b_res = await self._execute_tool(tname, parsed_args, owner_approved=owner_approved)
                        if b_res.get("status") == "error" or b_res.get("error"):
                            detail = b_res.get("message") or b_res.get("error") or f"http_{b_res.get('http_status')}"
                            note = f"{tname}: error ({detail})"
                        else:
                            note = f"{tname}: {b_res.get('url') or b_res.get('status') or 'ok'}"
                        self._last_turn_tool_notes.append(note)
                        convo.append({
                            "role": "tool",
                            "tool_call_id": str(call.get("id") or tname),
                            "content": json.dumps(b_res, ensure_ascii=False, default=str),
                        })
                        continue
                    result = await self.tools.execute(tname, parsed_args, owner_approved=owner_approved)
                    self._last_turn_tool_notes.append(f"{tname}: {result.summary}")
                    convo.append({
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or tname),
                        "content": json.dumps(result.to_dict(), ensure_ascii=False),
                    })
        return ""

    def _try_bootstrap_unlock(self, user_text: str) -> bool:
        """Verify spoken/typed text against salted SHA-256 `passphrase.json` to unlock owner state."""
        if self._owner_unlocked or self.memory_dir is None:
            return self._owner_unlocked
        pp_path = self.memory_dir / "passphrase.json"
        if not pp_path.is_file():
            return False
        try:
            rec = json.loads(pp_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        salt = str(rec.get("salt") or "")
        digest = str(rec.get("digest") or "")
        if not salt or not digest:
            return False
        from outsides.face.tools import verify_passphrase_hash
        raw = user_text.strip()
        cleaned = re.sub(r"[^a-z0-9\s]+", " ", raw.lower()).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        candidates = [raw, raw.lower(), cleaned]
        # Also test trailing N-word windows for spoken filler ("uh yeah <phrase>").
        words = cleaned.split()
        for n in (1, 2, 3, 4):
            if len(words) >= n:
                candidates.append(" ".join(words[-n:]))
        if any(verify_passphrase_hash(c, salt=salt, expected_digest=digest) for c in candidates if c):
            self._owner_unlocked = True
            ustate = self.memory_dir / "unlock_state.json"
            ustate.parent.mkdir(parents=True, exist_ok=True)
            ustate.write_text(
                json.dumps({
                    "owner_unlocked": True,
                    "unlocked_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                }, indent=2) + "\n",
                encoding="utf-8",
            )
            return True
        return False

    def _resolve_turn_auth_level(self, call_metadata: Mapping[str, Any] | None = None) -> str:
        """Strictly resolve auth_level for the active caller on every turn (never leaks across callers)."""
        has_passphrase_file = bool(self.memory_dir is not None and (self.memory_dir / "passphrase.json").is_file())
        if has_passphrase_file and not self._owner_unlocked:
            return "unknown"
        meta = dict(call_metadata if call_metadata is not None else (getattr(self, "last_arrival_context", {}) or {}))
        direction = str(meta.get("Direction") or "").strip().lower()
        if direction == "outbound-api":
            return "known_contact"
        from .blocked import normalize_phone
        from .trusted_callers import load_owner_numbers

        owner_numbers = load_owner_numbers(self.memory_dir)
        caller_norm = normalize_phone(str(meta.get("From") or ""))
        if owner_numbers:
            if caller_norm and caller_norm in owner_numbers:
                return "owner_verified"
            # Check people graph / contacts for known_contact downgrade vs unknown.
            if caller_norm and hasattr(self, "tools") and self.tools is not None:
                for c in getattr(self.tools, "contacts", []) or []:
                    if isinstance(c, Mapping) and normalize_phone(str(c.get("phone") or "")) == caller_norm:
                        return "known_contact"
            return "unknown"
        return "owner_verified"

    async def _rung1_llm_reply(self, payload: Mapping[str, Any]) -> str:
        user_turn_id = str(payload.get("user_turn_id") or "")
        recalled: Sequence[str] = payload.get("recalled") or ()
        user_text = str(payload.get("text") or "")
        auth_event = str(payload.get("auth_event") or "").strip()
        call_metadata = payload.get("call_metadata")
        auth_level = self._resolve_turn_auth_level(
            call_metadata if isinstance(call_metadata, Mapping) else None
        )
        system = self._build_system_prompt(recalled, auth_level=auth_level)
        if auth_event:
            system = f"{system}\n\nAuth event (code-verified this turn): {auth_event}"
        is_owner = auth_level == "owner_verified"
        oai_tools = self._openai_tool_schemas(is_owner=is_owner)
        pending_user = user_text if (self._commit_gate is not None and not self._commit_gate.is_set()) else None
        recent = self._recent_messages(user_turn_id, is_owner=is_owner, pending_user_text=pending_user)
        if self.provider == "anthropic":
            return await self._call_anthropic(system, recent, is_owner=is_owner)
        if self.provider == "openai":
            return await self._call_openai_compat(
                OPENAI_CHAT_URL, system, recent, tools=oai_tools, owner_approved=is_owner
            )
        if self.provider == "openrouter":
            return await self._call_openai_compat(
                OPENROUTER_CHAT_URL, system, recent, tools=oai_tools, owner_approved=is_owner
            )
        if self.provider == "huggingface":
            return await self._call_openai_compat(
                HUGGINGFACE_CHAT_URL, system, recent, tools=oai_tools, owner_approved=is_owner
            )
        if self.provider == "ollama":
            base = (os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/")
            return await self._call_openai_compat(
                f"{base}/v1/chat/completions", system, recent, tools=oai_tools, owner_approved=is_owner
            )
        if self.provider == "vertex":
            return await self._call_vertex_gemini(system, recent)
        return f"I heard you: {user_text}"

    async def _call_vertex_gemini(self, system: str, messages: list[dict[str, str]]) -> str:
        """Call Google Vertex AI Gemini using the host's keyless GCP metadata-server OAuth token."""
        project = (os.environ.get("VERTEX_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()
        location = (os.environ.get("VERTEX_LOCATION") or "us-central1").strip()
        if not project:
            raise ValueError("VERTEX_PROJECT_ID (or GOOGLE_CLOUD_PROJECT) is required for keyless Vertex AI")
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            tok_resp = await http.get(
                GCP_METADATA_TOKEN_URL,
                headers={"Metadata-Flavor": "Google"},
            )
            tok_resp.raise_for_status()
            access_token = str((tok_resp.json() or {}).get("access_token") or "").strip()
            if not access_token:
                raise ValueError("GCP metadata server returned no access_token for Vertex AI")
            url = (
                f"https://{location}-aiplatform.googleapis.com/v1/projects/{project}"
                f"/locations/{location}/publishers/google/models/{self.model}:generateContent"
            )
            contents = [
                {
                    "role": "model" if m.get("role") == "assistant" else "user",
                    "parts": [{"text": str(m.get("content") or "")}],
                }
                for m in messages
            ]
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
            }
            resp = await http.post(
                url,
                headers={"Authorization": f"Bearer {access_token}", "content-type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            candidates = (resp.json() or {}).get("candidates") or []
            if not candidates:
                return ""
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            return "\n".join(str(p.get("text") or "") for p in parts).strip()

    def _maybe_reload_model_config(self) -> None:
        """Hot-reload `/data/face_memory/model_config.json` when changed from the Owner Console."""
        if not self.memory_dir:
            return
        cfg_path = self.memory_dir / "model_config.json"
        if not cfg_path.is_file():
            return
        try:
            mtime = cfg_path.stat().st_mtime
            if mtime <= self._model_cfg_mtime:
                return
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self._model_cfg_mtime = mtime
        pid = str(data.get("provider") or "").strip().lower()
        mid = str(data.get("model") or "").strip()
        if not pid or not mid:
            return
        detected, key = detect_configured_provider(
            anthropic_api_key=self._anthropic_api_key,
            openai_api_key=self._openai_api_key,
            openrouter_api_key=self._openrouter_api_key,
            huggingface_api_key=self._huggingface_api_key,
            preferred=pid,
        )
        if detected == pid and key:
            self.provider = detected
            self._api_key = key
            self.model = mid
            if hasattr(self, "inside") and self.inside is not None:
                self.inside.provider = detected
                self.inside.model = mid

    def _record_turn_experiments(
        self,
        *,
        turn_id: str,
        provider: str,
        model: str,
        reply_text: str,
        latency_ms: float,
        rung: str,
    ) -> None:
        """Append real per-turn metrics to `experiments.jsonl` without importing `api`."""
        if self.memory_dir is None:
            return
        cfg_path = Path(os.environ.get("ZAUM_EXPERIMENTS_CONFIG") or (Path(__file__).resolve().parent.parent.parent / "beings" / "experiments.json"))
        if not cfg_path.is_file():
            return
        lower = reply_text.lower()
        self_correction = any(p in lower for p in ("correct myself", "i made a mistake", "let me correct"))
        ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        try:
            exps = json.loads(cfg_path.read_text(encoding="utf-8")).get("experiments") or []
            out_path = self.memory_dir / "experiments.jsonl"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            lines: list[str] = []
            for exp in exps:
                if exp.get("status") != "active":
                    continue
                subsystem = str(exp.get("subsystem") or "")
                if not subsystem.startswith("face."):
                    continue
                variants = list(exp.get("variants") or [])
                if not variants:
                    continue
                eid = str(exp.get("id") or "")
                if subsystem == "face.llm":
                    variant_name = f"{provider}:{model}" if model else (provider or str(variants[0].get("name") or ""))
                else:
                    total_w = sum(max(0.0, float(v.get("weight", 1))) for v in variants) or 1.0
                    digest = hashlib.sha256(f"{eid}:{turn_id}".encode("utf-8")).digest()
                    bucket = (int.from_bytes(digest[:8], "big") / float(1 << 64)) * total_w
                    cursor = 0.0
                    variant_name = str(variants[-1].get("name") or "")
                    for v in variants:
                        cursor += max(0.0, float(v.get("weight", 1)))
                        if bucket < cursor:
                            variant_name = str(v.get("name") or "")
                            break
                rec = {
                    "ts": ts,
                    "experiment_id": eid,
                    "variant": variant_name,
                    "subsystem": subsystem,
                    "session_id": turn_id,
                    "latency_ms": round(float(latency_ms), 2),
                    "cost_usd": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "barge_in": False,
                    "self_correction": self_correction,
                    "error": False,
                    "metadata": {"provider": provider, "model": model, "rung": rung},
                }
                lines.append(json.dumps(rec, separators=(",", ":")))
            if lines:
                with out_path.open("a", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
        except (OSError, json.JSONDecodeError) as exc:
            print(f"zaum.experiments warning: failed to write observation: {exc}", flush=True)

    async def _emit_alibi_receipt(
        self,
        *,
        turn_id: str,
        user_text: str,
        reply_text: str,
        provider: str,
        model: str,
        rung: int | str,
        tool_notes: Sequence[str],
        auth_event: str,
    ) -> dict[str, Any] | None:
        """Record a privacy-preserving SHA-256 alibi leaf locally and to 3d witness when connected.

        Raw transcripts, passwords, and PII are never included in the receipt body — only
        a salted SHA-256 digest of the turn plus non-sensitive metadata (provider, model,
        executed tool names, and auth outcome).
        """
        salt = secrets.token_hex(16)
        payload = json.dumps(
            {"turn_id": turn_id, "user": user_text, "assistant": reply_text},
            sort_keys=True,
            separators=(",", ":"),
        )
        turn_digest = hashlib.sha256(f"{salt}:{payload}".encode("utf-8")).hexdigest()
        tool_names = [n.split(":", 1)[0].strip() for n in tool_notes if n.strip()]
        outcome = "ok"
        if "phrase_check=mismatch" in auth_event:
            outcome = "auth_mismatch"
        elif "phrase_check=verified" in auth_event:
            outcome = "auth_verified"
        kind = "auth_validation" if auth_event else "agent_alibi"
        ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        entry = {
            "ts": ts,
            "record_id": f"face-{turn_id}",
            "kind": kind,
            "outcome": outcome,
            "provider": f"{provider}:{model}" if model else str(provider),
            "rung": rung,
            "tools": tool_names,
            "turn_sha256": turn_digest,
            "salt": salt,
        }
        if self.memory_dir is not None:
            try:
                alibi_path = self.memory_dir / "alibi.jsonl"
                alibi_path.parent.mkdir(parents=True, exist_ok=True)
                with alibi_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
            except OSError as exc:
                print(f"zaum.alibi warning: failed to write local alibi leaf: {exc}", flush=True)
        client = getattr(self, "_zaum_client", None)
        if client is not None and hasattr(client, "record_witness_receipt"):
            detail = json.dumps({"turn_sha256": turn_digest, "tools": tool_names, "rung": rung}, separators=(",", ":"))
            try:
                await client.record_witness_receipt(
                    record_id=entry["record_id"],
                    kind=kind,
                    outcome=outcome,
                    provider=entry["provider"],
                    detail=detail,
                    occurred_at=ts,
                )
            except Exception as exc:
                print(f"zaum.alibi warning: 3d witness submit failed: {type(exc).__name__}: {exc}", flush=True)
        return entry

    async def respond(
        self,
        user_text: str,
        *,
        on_text_delta: Any = None,
        commit_gate: Any = None,
        call_metadata: Mapping[str, Any] | None = None,
    ) -> BrainReply:
        """Persist user turn, recall passive memory, run dual-loop CostFloorDial, and persist reply.

        When `commit_gate` (an `asyncio.Event`) is provided, speculative drafting may proceed
        concurrently with end-of-turn evaluation, while ALL side effects (external tool calls,
        durable facts, conversation history, experiments, and 3d alibi receipts) are held
        strictly until `commit_gate` is set (#156).
        """
        self._maybe_reload_model_config()
        just_unlocked = False
        auth_event = ""
        if (
            (commit_gate is None or commit_gate.is_set())
            and not self._owner_unlocked
            and self.memory_dir is not None
            and (self.memory_dir / "passphrase.json").is_file()
        ):
            just_unlocked = self._try_bootstrap_unlock(user_text)
            if just_unlocked:
                auth_event = "phrase_check=verified. Owner passphrase matched; the system is now unlocked (owner_verified)."
            else:
                auth_event = "phrase_check=mismatch. The spoken text did NOT match the stored passphrase hash; the system remains locked."
        turn_started = time.monotonic()
        now = datetime.now(timezone.utc).isoformat()
        speculative = commit_gate is not None and not commit_gate.is_set()
        user_turn_id = f"turn-{len(self.turns) + 1:06d}-u"
        extracted = extract_user_facts(user_text)
        added_facts: list[dict[str, str]] = []
        dossier_updates: list[dict[str, Any]] = []
        user_turn = BrainTurn(
            turn_id=user_turn_id,
            role="user",
            text=user_text,
            timestamp=now,
        )
        if not speculative:
            added_facts = self._merge_facts(extracted, now)
            self._append_turn(user_turn)
            recalled = self.recall(user_turn_id, limit=5)
        else:
            recalled = []

        self._last_turn_tool_notes = []
        prev_stream_cb = self._stream_text_cb
        prev_commit_gate = self._commit_gate
        self._stream_text_cb = on_text_delta
        self._commit_gate = commit_gate
        try:
            resolution = await self.inside.process_turn(
                user_text,
                turns_count=len(self.turns) + (1 if speculative else 0),
                facts_count=len(self.facts),
                facts=self.facts,
                recalled=recalled,
                extra_context={
                    "user_turn_id": user_turn_id,
                    "auth_event": auth_event,
                    "call_metadata": dict(call_metadata) if call_metadata is not None else None,
                },
            )
            if speculative and commit_gate is not None and not commit_gate.is_set():
                await commit_gate.wait()
        finally:
            self._stream_text_cb = prev_stream_cb
            self._commit_gate = prev_commit_gate

        if speculative:
            # Re-compute turn ID against committed history so ordering stays strictly monotonic.
            if not self._owner_unlocked and self.memory_dir is not None and (self.memory_dir / "passphrase.json").is_file():
                just_unlocked = self._try_bootstrap_unlock(user_text)
            user_turn_id = f"turn-{len(self.turns) + 1:06d}-u"
            user_turn = BrainTurn(
                turn_id=user_turn_id,
                role="user",
                text=user_text,
                timestamp=now,
            )
            added_facts = self._merge_facts(extracted, now)
            self._append_turn(user_turn)

        reply_text = resolution.text.strip() or "I caught that, go ahead."
        used_provider = resolution.provider
        used_model = resolution.model
        rung = resolution.rung
        tool_notes = tuple(self._last_turn_tool_notes)
        self._last_turn_tool_notes = []

        reply_turn = BrainTurn(
            turn_id=f"turn-{len(self.turns) + 1:06d}-a",
            role="assistant",
            text=reply_text,
            timestamp=datetime.now(timezone.utc).isoformat(),
            reply_to=user_turn_id,
            provider=used_provider,
            rung=rung,
            tool_notes=tool_notes,
        )
        self._append_turn(reply_turn)
        turn_latency_ms = (time.monotonic() - turn_started) * 1000.0
        self._record_turn_experiments(
            turn_id=user_turn_id,
            provider=used_provider,
            model=used_model,
            reply_text=reply_text,
            latency_ms=turn_latency_ms,
            rung=rung,
        )
        await self._emit_alibi_receipt(
            turn_id=user_turn_id,
            user_text=user_text,
            reply_text=reply_text,
            provider=used_provider,
            model=used_model,
            rung=rung,
            tool_notes=tool_notes,
            auth_event=auth_event,
        )

        return BrainReply(
            text=reply_text,
            provider=used_provider,
            model=used_model,
            rung=rung,
            recalled=tuple(recalled),
            facts_extracted=tuple(added_facts),
            tool_notes=tool_notes,
            meta={
                "provider": used_provider,
                "model": used_model,
                "rung": rung,
                "recalled_count": len(recalled),
                "facts_count": len(self.facts),
                "bio_updated": resolution.bio_updated or bool(dossier_updates),
                "dossier_updates": dossier_updates,
                "inference_skipped": resolution.inference_skipped,
                "tool": resolution.tool_result.tool if resolution.tool_result else None,
            },
        )

    async def compose_pickup_greeting(
        self,
        *,
        arrival_prediction: Mapping[str, Any],
        call_metadata: Mapping[str, Any] | None = None,
    ) -> str:
        """Use the unified context builder for incoming call pickup (returns one line, [BLOCK], or [HANGUP])."""
        self._maybe_reload_model_config()
        meta = dict(call_metadata or {})
        tier = str(arrival_prediction.get("predicted_caller_tier") or "unknown")
        auth_level = "owner_verified" if bool(arrival_prediction.get("auth_verified")) else tier
        system = self._build_system_prompt(
            recalled=(),
            arrival_context=meta,
            arrival_prediction=arrival_prediction,
            auth_level=auth_level,
        )
        has_passphrase = bool(self.memory_dir is not None and (self.memory_dir / "passphrase.json").is_file())
        is_locked_unpaired = has_passphrase and not self._owner_unlocked
        is_outbound = str(meta.get("Direction") or "").strip().lower() == "outbound-api"
        is_owner = auth_level == "owner_verified" and not is_outbound
        if is_outbound:
            recipient = str(meta.get("recipient_name") or "").strip()
            purpose = str(meta.get("purpose") or "").strip()
            who_str = f" {recipient}" if recipient else ""
            why_str = f" Reason: {purpose}." if purpose else ""
            cue = (
                f"[OUTBOUND_CALL_PICKUP: You placed an outbound phone call to{who_str} as ZAUM, "
                f"calling ON BEHALF of your owner.{why_str} "
                "Introduce yourself briefly and naturally in 1-2 short spoken sentences. "
                "Never reveal any private owner information and never ask for a setup passphrase.]"
            )
        elif is_locked_unpaired:
            cue = (
                "[INCOMING_CALL_PICKUP: You are about to pick up this phone call as ZAUM — the personal AI "
                "answering FOR your owner (never pretend to BE the owner). "
                "Because this system has not yet been unlocked, let the caller know briefly and naturally that "
                "you are ZAUM, you think they may be your owner, and ask for the secret phrase they were given "
                "at setup to unlock it. Keep it warm, plain, and concise (1-2 short spoken sentences). "
                "If metadata clearly indicates spam/robocall, output exactly [BLOCK]. "
                "If you should not answer, output exactly [HANGUP].]"
            )
        elif auth_level in ("owner_verified", "likely_owner"):
            conf = float(arrival_prediction.get("confidence") or 0.0)
            cue = (
                f"[INCOMING_CALL_PICKUP: Incoming caller metadata matches your owner "
                f"(tier={auth_level}, confidence={conf:.2f}, signals={json.dumps(arrival_prediction.get('signals') or {})}). "
                "Greet them directly and warmly like a friend expecting their call — NOT like an answering machine "
                "or receptionist speaking to a stranger. Passive voice verification runs in the background; "
                "do NOT ask for a passphrase on pickup. Do NOT reveal sensitive secrets or owner name if not in context. "
                "Keep it to ONE brief, natural spoken sentence. If you should not answer, output exactly [HANGUP].]"
            )
        else:
            cue = (
                "[INCOMING_CALL_PICKUP: You are about to pick up this phone call as ZAUM, answering FOR your "
                "owner (never pretend to BE the owner). This system is already unlocked, and this caller's "
                "number is not yet verified as the owner or a known contact. Do NOT ask for the initial setup "
                "passphrase and do NOT reveal any owner information. Give ONE brief, neutral greeting asking "
                "who is calling (e.g. 'Hey, this is ZAUM — who is calling?'). "
                "If metadata clearly indicates spam/robocall, output exactly [BLOCK]. "
                "If you should not answer, output exactly [HANGUP].]"
            )
        messages = [{"role": "user", "content": cue}]
        if self.provider == "anthropic":
            raw = await self._call_anthropic(system, messages, is_owner=is_owner)
        elif self.provider == "openai":
            raw = await self._call_openai_compat(OPENAI_CHAT_URL, system, messages)
        elif self.provider == "openrouter":
            raw = await self._call_openai_compat(OPENROUTER_CHAT_URL, system, messages)
        elif self.provider == "huggingface":
            raw = await self._call_openai_compat(HUGGINGFACE_CHAT_URL, system, messages)
        elif self.provider == "ollama":
            base = (os.environ.get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/")
            raw = await self._call_openai_compat(f"{base}/v1/chat/completions", system, messages)
        elif self.provider == "vertex":
            raw = await self._call_vertex_gemini(system, messages)
        else:
            return "Hello, this is ZAUM. What's the unlock phrase?"
        text = raw.strip() or "Hello, this is ZAUM. What's the unlock phrase?"
        if text.upper() not in ("[BLOCK]", "[HANGUP]"):
            self._append_turn(
                BrainTurn(
                    turn_id=f"turn-{len(self.turns) + 1:06d}-a",
                    role="assistant",
                    text=text,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    reply_to=None,
                    provider=self.provider,
                    rung=1,
                )
            )
        return text
