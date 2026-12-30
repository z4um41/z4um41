"""Modular, language-agnostic overlap gate for full-duplex voice barge-in.

Combines two independent, swappable signal producers behind ONE authoritative gate:
  1. ProsodyAnalyzer (raw μ-law audio -> acoustic/emotional urgency signal; local math now,
     swappable for a native audio/prosody model later without touching semantics or the brain).
  2. SemanticOverlapClassifier (progressive transcript + current assistant text + acoustic
     summary -> ignore | shush | interrupt via any fast small OpenAI-compatible model).

Zero English word lists, zero regexes. Every decision records both inputs and the winning
signal so post-call analysis can audit and tune thresholds from real telemetry.
"""
from __future__ import annotations

import audioop
from dataclasses import asdict, dataclass
import json
import logging
import os
import time
from typing import Any, Literal, Protocol

import httpx

log = logging.getLogger("zaum.face.overlap_gate")

OverlapAction = Literal["ignore", "shush", "interrupt"]
VALID_ACTIONS: frozenset[str] = frozenset({"ignore", "shush", "interrupt"})

DEFAULT_OVERLAP_MODEL = "gpt-4o-mini"
DEFAULT_OVERLAP_BASE_URL = "https://api.openai.com/v1/chat/completions"

_OVERLAP_SYSTEM_PROMPT = (
    "You are the real-time overlap gate for a spoken AI phone assistant. "
    "The assistant is currently speaking, and the caller just produced an overlapping audio burst "
    "(possibly a short fragment in ANY language, or an emotional/non-verbal cue). "
    "Given what the assistant was saying, the caller's overlapping transcript, and acoustic metrics "
    "(duration_ms, avg_rms, peak_rms, speech_ratio, rms_spike_ratio, optional prosody_label), "
    "classify what the assistant should do right now:\n"
    "- \"ignore\": backchannel, filler, mild affirmation, laughter, or passive listening cue that "
    "does NOT want to take the floor or pause the assistant (keep speaking).\n"
    "- \"shush\": caller wants the assistant to stop/pause/be quiet/hold on or sounds urgently "
    "agitated/distressed asking it to yield — clear playback immediately and stay SILENT.\n"
    "- \"interrupt\": caller wants to cut in with content, a question, a correction, or an actual "
    "answer to what the assistant asked — clear playback and respond to them.\n"
    "Respond ONLY with compact JSON: "
    "{\"action\":\"ignore|shush|interrupt\",\"confidence\":0.0,\"reason\":\"brief\"}"
)


_TURN_END_SYSTEM_PROMPT = (
    "You are the real-time end-of-turn detector for a spoken AI phone assistant. "
    "The caller paused briefly after speaking. Given what the assistant last said, the caller's "
    "transcript so far (in ANY language), and silence_ms, decide whether the caller has FINISHED "
    "their turn or is clearly mid-thought / trailing off / pausing to think:\n"
    "- \"incomplete\": filler/hesitation only (\"um\", \"uh\", \"let me see\"), cut-off word or "
    "dangling preposition/article/verb (\"in my\", \"can you just impl\", \"you're being\", \"and then\"), "
    "or clearly hasn't finished their sentence yet — WAIT silently.\n"
    "- \"complete\": a finished question, request, statement, or short direct reply that makes sense "
    "to answer right now.\n"
    "Respond ONLY with compact JSON: "
    "{\"status\":\"complete|incomplete\",\"confidence\":0.0,\"reason\":\"brief\"}"
)


@dataclass(frozen=True)
class TurnEndDecision:
    """Result of the small-model end-of-turn completeness check."""

    status: Literal["complete", "incomplete"]
    confidence: float
    reason: str
    source: str
    turn_end_ms: float = 0.0
    silence_ms: int = 0
    text: str = ""

    def to_detail(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "confidence": self.confidence,
            "reason": self.reason,
            "source": self.source,
            "turn_end_ms": round(self.turn_end_ms, 1),
            "silence_ms": self.silence_ms,
            "text": self.text,
        }


@dataclass(frozen=True)
class AcousticSignal:
    """Language-independent acoustic summary computed from raw 8kHz μ-law audio."""

    duration_ms: int
    avg_rms: float
    peak_rms: float
    speech_ratio: float
    rms_spike_ratio: float
    prosody_label: str = "neutral"
    prosody_confidence: float = 0.0
    prosody_source: str = "local_rms"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SemanticSignal:
    """Structured intent classification from a small, swappable semantic model."""

    action: OverlapAction
    confidence: float
    reason: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OverlapDecision:
    """Authoritative combined decision emitted by OverlapGate and logged to call_events."""

    action: OverlapAction
    reason: str
    winning_signal: Literal["prosody", "semantic", "fallback"]
    acoustic: AcousticSignal
    semantic: SemanticSignal | None
    overlap_text: str
    prosody_ms: float = 0.0
    semantic_ms: float = 0.0
    total_ms: float = 0.0
    assistant_text_len: int = 0

    def to_detail(self) -> dict[str, Any]:
        return {
            "text": self.overlap_text,
            "action": self.action,
            "is_backchannel": self.action == "ignore",
            "reason": self.reason,
            "winning_signal": self.winning_signal,
            "assistant_text_len": self.assistant_text_len,
            "timings_ms": {
                "prosody_ms": round(self.prosody_ms, 1),
                "semantic_ms": round(self.semantic_ms, 1),
                "total_ms": round(self.total_ms, 1),
            },
            "acoustic": self.acoustic.to_dict(),
            "semantic": self.semantic.to_dict() if self.semantic is not None else None,
        }


class ProsodyAnalyzer(Protocol):
    """Swappable raw-audio prosody/emotion signal producer."""

    async def analyze(self, raw_ulaw: bytes, *, acoustic: AcousticSignal) -> AcousticSignal: ...


class SemanticOverlapClassifier(Protocol):
    """Swappable small-model semantic intent classifier."""

    async def classify(
        self,
        *,
        overlap_text: str,
        assistant_text: str,
        acoustic: AcousticSignal,
    ) -> SemanticSignal: ...

    async def check_turn_end(
        self,
        *,
        caller_text: str,
        assistant_text: str,
        silence_ms: int,
    ) -> TurnEndDecision: ...


class NoopProsodyAnalyzer:
    """Default zero-latency analyzer preserving local RMS acoustic metrics until an audio model is attached."""

    async def analyze(self, raw_ulaw: bytes, *, acoustic: AcousticSignal) -> AcousticSignal:
        return acoustic


def extract_acoustic_signal(
    raw_ulaw: bytes,
    *,
    speech_rms_threshold: int = 400,
    frame_bytes: int = 160,
    sample_rate: int = 8000,
) -> AcousticSignal:
    """Compute lightweight acoustic energy metrics directly from 8kHz μ-law audio frames."""
    if not raw_ulaw:
        return AcousticSignal(
            duration_ms=0,
            avg_rms=0.0,
            peak_rms=0.0,
            speech_ratio=0.0,
            rms_spike_ratio=0.0,
        )
    duration_ms = int(round((len(raw_ulaw) / float(sample_rate)) * 1000.0))
    total_frames = len(raw_ulaw) // frame_bytes
    if total_frames <= 0:
        rms = float(audioop.rms(audioop.ulaw2lin(raw_ulaw, 2), 2))
        return AcousticSignal(
            duration_ms=duration_ms,
            avg_rms=round(rms, 1),
            peak_rms=round(rms, 1),
            speech_ratio=1.0 if rms >= speech_rms_threshold else 0.0,
            rms_spike_ratio=1.0 if rms > 0 else 0.0,
        )
    values: list[float] = []
    active = 0
    for i in range(total_frames):
        frame = raw_ulaw[i * frame_bytes : (i + 1) * frame_bytes]
        r = float(audioop.rms(audioop.ulaw2lin(frame, 2), 2))
        values.append(r)
        if r >= speech_rms_threshold:
            active += 1
    avg_rms = sum(values) / float(total_frames)
    peak_rms = max(values)
    spike = (peak_rms / avg_rms) if avg_rms > 1.0 else 0.0
    return AcousticSignal(
        duration_ms=duration_ms,
        avg_rms=round(avg_rms, 1),
        peak_rms=round(peak_rms, 1),
        speech_ratio=round(active / float(total_frames), 3),
        rms_spike_ratio=round(spike, 2),
    )


class OpenAICompatOverlapClassifier:
    """Fast small-model classifier compatible with any OpenAI-style chat completions endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str | None = None,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 2.5,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = (model or os.environ.get("ZAUM_OVERLAP_MODEL") or DEFAULT_OVERLAP_MODEL).strip()
        self.base_url = (base_url or os.environ.get("ZAUM_OVERLAP_BASE_URL") or DEFAULT_OVERLAP_BASE_URL).strip()
        self._transport = transport
        self._timeout_s = timeout_s
        self._http: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                transport=self._transport,
                timeout=self._timeout_s,
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8, keepalive_expiry=60.0),
            )
        return self._http

    @property
    def source(self) -> str:
        return f"openai_compat:{self.model}"

    async def classify(
        self,
        *,
        overlap_text: str,
        assistant_text: str,
        acoustic: AcousticSignal,
    ) -> SemanticSignal:
        user_payload = json.dumps(
            {
                "assistant_currently_saying": (assistant_text or "").strip(),
                "caller_overlap_transcript": (overlap_text or "").strip(),
                "acoustic": acoustic.to_dict(),
            },
            ensure_ascii=False,
        )
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _OVERLAP_SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }
        http = self._get_client()
        resp = await http.post(self.base_url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        raw_content = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}")
        parsed = json.loads(raw_content)
        action = str(parsed.get("action") or "ignore").strip().lower()
        if action not in VALID_ACTIONS:
            action = "ignore"
        try:
            confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        reason = str(parsed.get("reason") or "classified").strip()
        return SemanticSignal(
            action=action,  # type: ignore[arg-type]
            confidence=confidence,
            reason=reason,
            source=self.source,
        )

    async def check_turn_end(
        self,
        *,
        caller_text: str,
        assistant_text: str,
        silence_ms: int,
    ) -> TurnEndDecision:
        t0 = time.monotonic()
        user_payload = json.dumps(
            {
                "assistant_last_said": (assistant_text or "").strip(),
                "caller_transcript_so_far": (caller_text or "").strip(),
                "silence_ms": int(silence_ms),
            },
            ensure_ascii=False,
        )
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _TURN_END_SYSTEM_PROMPT},
                {"role": "user", "content": user_payload},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }
        http = self._get_client()
        resp = await http.post(self.base_url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
        raw_content = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}")
        parsed = json.loads(raw_content)
        status = str(parsed.get("status") or "complete").strip().lower()
        if status not in ("complete", "incomplete"):
            status = "complete"
        try:
            confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        reason = str(parsed.get("reason") or "classified").strip()
        return TurnEndDecision(
            status=status,  # type: ignore[arg-type]
            confidence=confidence,
            reason=reason,
            source=self.source,
            turn_end_ms=(time.monotonic() - t0) * 1000.0,
            silence_ms=int(silence_ms),
            text=(caller_text or "").strip(),
        )


class OverlapGate:
    """Single authoritative gate fusing prosody and semantic signals."""

    def __init__(
        self,
        *,
        semantic: SemanticOverlapClassifier | None = None,
        prosody: ProsodyAnalyzer | None = None,
        prosody_shush_threshold: float = 0.75,
        speech_rms_threshold: int = 400,
    ) -> None:
        self.semantic = semantic
        self.prosody: ProsodyAnalyzer = prosody if prosody is not None else NoopProsodyAnalyzer()
        self.prosody_shush_threshold = prosody_shush_threshold
        self.speech_rms_threshold = speech_rms_threshold

    async def evaluate(
        self,
        raw_ulaw: bytes,
        *,
        overlap_text: str = "",
        assistant_text: str = "",
    ) -> OverlapDecision:
        t0 = time.monotonic()
        assistant_len = len((assistant_text or "").strip())
        base_acoustic = extract_acoustic_signal(
            raw_ulaw,
            speech_rms_threshold=self.speech_rms_threshold,
        )
        t_pros = time.monotonic()
        try:
            acoustic = await self.prosody.analyze(raw_ulaw, acoustic=base_acoustic)
        except Exception as exc:
            log.warning("prosody analyzer failed (%s): %s", type(exc).__name__, exc)
            acoustic = base_acoustic
        prosody_ms = (time.monotonic() - t_pros) * 1000.0

        # Asymmetric fast-path: high-confidence urgent prosody yields immediately even without words.
        if (
            acoustic.prosody_label in ("shush", "urgent_stop", "distress")
            and acoustic.prosody_confidence >= self.prosody_shush_threshold
        ):
            return OverlapDecision(
                action="shush",
                reason=f"prosody:{acoustic.prosody_label} ({acoustic.prosody_confidence:.2f})",
                winning_signal="prosody",
                acoustic=acoustic,
                semantic=None,
                overlap_text=overlap_text,
                prosody_ms=prosody_ms,
                semantic_ms=0.0,
                total_ms=(time.monotonic() - t0) * 1000.0,
                assistant_text_len=assistant_len,
            )

        cleaned = (overlap_text or "").strip()
        if not cleaned:
            return OverlapDecision(
                action="ignore",
                reason="empty_overlap_transcript",
                winning_signal="fallback",
                acoustic=acoustic,
                semantic=None,
                overlap_text="",
                prosody_ms=prosody_ms,
                semantic_ms=0.0,
                total_ms=(time.monotonic() - t0) * 1000.0,
                assistant_text_len=assistant_len,
            )

        if self.semantic is None:
            return OverlapDecision(
                action="ignore",
                reason="no_semantic_classifier_configured",
                winning_signal="fallback",
                acoustic=acoustic,
                semantic=None,
                overlap_text=cleaned,
                prosody_ms=prosody_ms,
                semantic_ms=0.0,
                total_ms=(time.monotonic() - t0) * 1000.0,
                assistant_text_len=assistant_len,
            )

        t_sem = time.monotonic()
        try:
            sem = await self.semantic.classify(
                overlap_text=cleaned,
                assistant_text=assistant_text,
                acoustic=acoustic,
            )
            sem_ms = (time.monotonic() - t_sem) * 1000.0
            return OverlapDecision(
                action=sem.action,
                reason=sem.reason,
                winning_signal="semantic",
                acoustic=acoustic,
                semantic=sem,
                overlap_text=cleaned,
                prosody_ms=prosody_ms,
                semantic_ms=sem_ms,
                total_ms=(time.monotonic() - t0) * 1000.0,
                assistant_text_len=assistant_len,
            )
        except Exception as exc:
            sem_ms = (time.monotonic() - t_sem) * 1000.0
            log.warning("semantic overlap classifier failed (%s): %s", type(exc).__name__, exc)
            return OverlapDecision(
                action="ignore",
                reason=f"semantic_error:{type(exc).__name__}",
                winning_signal="fallback",
                acoustic=acoustic,
                semantic=None,
                overlap_text=cleaned,
                prosody_ms=prosody_ms,
                semantic_ms=sem_ms,
                total_ms=(time.monotonic() - t0) * 1000.0,
                assistant_text_len=assistant_len,
            )

    async def evaluate_turn_end(
        self,
        *,
        caller_text: str,
        assistant_text: str = "",
        silence_ms: int = 1000,
    ) -> TurnEndDecision:
        """Ask the swappable small model whether the caller paused mid-thought or finished speaking."""
        cleaned = (caller_text or "").strip()
        if not cleaned:
            return TurnEndDecision(
                status="incomplete",
                confidence=1.0,
                reason="empty_transcript",
                source="fallback",
                silence_ms=int(silence_ms),
                text="",
            )
        if self.semantic is None or not hasattr(self.semantic, "check_turn_end"):
            return TurnEndDecision(
                status="complete",
                confidence=0.5,
                reason="no_turn_end_classifier",
                source="fallback",
                silence_ms=int(silence_ms),
                text=cleaned,
            )
        try:
            return await self.semantic.check_turn_end(
                caller_text=cleaned,
                assistant_text=assistant_text,
                silence_ms=silence_ms,
            )
        except Exception as exc:
            log.warning("turn_end classifier failed (%s): %s", type(exc).__name__, exc)
            return TurnEndDecision(
                status="complete",
                confidence=0.5,
                reason=f"turn_end_error:{type(exc).__name__}",
                source="fallback",
                silence_ms=int(silence_ms),
                text=cleaned,
            )


def build_default_overlap_gate(
    *,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    prosody: ProsodyAnalyzer | None = None,
    speech_rms_threshold: int = 400,
) -> OverlapGate:
    """Construct the default modular OverlapGate from env vars and optional overrides."""
    resolved_key = (
        api_key
        if api_key is not None
        else (os.environ.get("ZAUM_OVERLAP_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
    ).strip()
    semantic: SemanticOverlapClassifier | None = None
    if resolved_key:
        semantic = OpenAICompatOverlapClassifier(
            api_key=resolved_key,
            model=model,
            base_url=base_url,
            transport=transport,
        )
    return OverlapGate(
        semantic=semantic,
        prosody=prosody,
        speech_rms_threshold=speech_rms_threshold,
    )
