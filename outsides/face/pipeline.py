"""Explicit pluggable voice pipelines: realtime, turn_audio, elevenlabs, openai_tts, local_tts, or mock (never silent fallback)."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from outsides.common import ZaumOutsideClient

VALID_PIPELINES = ("realtime", "turn_audio", "elevenlabs", "openai_tts", "local_tts", "mock")
DEFAULT_GREETING = "Hey."


@dataclass
class VoiceTurnResult:
    user_text: str
    reply_text: str
    audio_b64: str | None = None
    audio_mime: str | None = None
    meta: dict[str, Any] | None = None


class BaseVoicePipeline:
    mode: str

    def __init__(self, *, client: ZaumOutsideClient | None = None, greeting: str = DEFAULT_GREETING):
        self.client = client
        self.greeting = greeting

    async def start_session(self) -> dict[str, Any]:
        return {"mode": self.mode, "greeting": self.greeting}

    async def handle_text(self, text: str, *, txn_id: str | None = None) -> VoiceTurnResult:
        raise NotImplementedError

    async def handle_audio(self, audio_bytes: bytes, *, mime_type: str = "audio/wav", txn_id: str | None = None) -> VoiceTurnResult:
        raise NotImplementedError


class MockVoicePipeline(BaseVoicePipeline):
    mode = "mock"

    def __init__(
        self,
        *,
        client: ZaumOutsideClient | None = None,
        greeting: str = DEFAULT_GREETING,
        brain: Any = None,
    ):
        super().__init__(client=client, greeting=greeting)
        self.brain = brain

    async def handle_text(self, text: str, *, txn_id: str | None = None) -> VoiceTurnResult:
        receipt = None
        if self.client is not None:
            receipt = await self.client.post_dialogue(text, transaction_id=txn_id)
        if self.brain is not None:
            brain_reply = await self.brain.respond(text)
            reply = brain_reply.text
            meta: dict[str, Any] | None = {
                **({"receipt": receipt} if receipt else {}),
                "brain": brain_reply.meta,
            }
        else:
            reply = f"I heard you: {text}"
            meta = {"receipt": receipt} if receipt else None
        audio = base64.b64encode(f"MOCK_WAV:{reply}".encode("utf-8")).decode("ascii")
        return VoiceTurnResult(
            user_text=text,
            reply_text=reply,
            audio_b64=audio,
            audio_mime="audio/wav",
            meta=meta,
        )

    async def handle_audio(self, audio_bytes: bytes, *, mime_type: str = "audio/wav", txn_id: str | None = None) -> VoiceTurnResult:
        decoded = audio_bytes.decode("utf-8", errors="ignore").strip() or f"<{len(audio_bytes)} bytes {mime_type}>"
        return await self.handle_text(decoded, txn_id=txn_id)


class TurnAudioVoicePipeline(BaseVoicePipeline):
    """Turn-based metered STT -> Zaum dialogue -> metered TTS pipeline."""

    mode = "turn_audio"

    def __init__(self, *, client: ZaumOutsideClient, greeting: str = DEFAULT_GREETING, work_ref: str = "face-voice"):
        super().__init__(client=client, greeting=greeting)
        self.work_ref = work_ref

    async def transcribe(self, audio_bytes: bytes, *, mime_type: str = "audio/wav") -> str:
        assert self.client is not None
        res = await self.client.call_model({
            "kind": "audio_transcribe",
            "work_ref": self.work_ref,
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "mime_type": mime_type,
        })
        return str(res.get("text") or res.get("content") or "").strip()

    async def speak(self, text: str) -> tuple[str | None, str | None]:
        assert self.client is not None
        res = await self.client.call_model({
            "kind": "audio_speak",
            "work_ref": self.work_ref,
            "input": text,
        })
        return res.get("audio_b64"), res.get("mime_type", "audio/mpeg")

    async def handle_text(self, text: str, *, txn_id: str | None = None) -> VoiceTurnResult:
        assert self.client is not None
        receipt = await self.client.post_dialogue(text, transaction_id=txn_id)
        reply = f"Received ({receipt.get('event_id', 'ok')}): {text}"
        audio_b64, mime = await self.speak(reply)
        return VoiceTurnResult(user_text=text, reply_text=reply, audio_b64=audio_b64, audio_mime=mime, meta={"receipt": receipt})

    async def handle_audio(self, audio_bytes: bytes, *, mime_type: str = "audio/wav", txn_id: str | None = None) -> VoiceTurnResult:
        user_text = await self.transcribe(audio_bytes, mime_type=mime_type)
        return await self.handle_text(user_text, txn_id=txn_id)


class RealtimeVoicePipeline(BaseVoicePipeline):
    """Mints an ephemeral realtime session via Zaum API metered call."""

    mode = "realtime"

    def __init__(self, *, client: ZaumOutsideClient, greeting: str = DEFAULT_GREETING, work_ref: str = "face-realtime"):
        super().__init__(client=client, greeting=greeting)
        self.work_ref = work_ref

    async def start_session(self) -> dict[str, Any]:
        assert self.client is not None
        session = await self.client.call_model({
            "kind": "realtime_session",
            "work_ref": self.work_ref,
            "instructions": self.greeting,
        })
        return {"mode": self.mode, "greeting": self.greeting, "realtime_session": session}

    async def handle_text(self, text: str, *, txn_id: str | None = None) -> VoiceTurnResult:
        assert self.client is not None
        receipt = await self.client.post_dialogue(text, transaction_id=txn_id)
        return VoiceTurnResult(user_text=text, reply_text=f"Forwarded to realtime pair ({receipt.get('event_id', 'ok')})", meta={"receipt": receipt})

    async def handle_audio(self, audio_bytes: bytes, *, mime_type: str = "audio/wav", txn_id: str | None = None) -> VoiceTurnResult:
        return VoiceTurnResult(
            user_text=f"<{len(audio_bytes)} bytes {mime_type}>",
            reply_text="Stream audio directly to minted WebRTC/WebSocket realtime session",
        )


def create_pipeline(
    mode: str,
    *,
    client: ZaumOutsideClient | None = None,
    greeting: str = DEFAULT_GREETING,
    brain: Any = None,
) -> BaseVoicePipeline:
    if mode not in VALID_PIPELINES:
        raise ValueError(f"Unsupported ZAUM_VOICE_PIPELINE {mode!r}; expected one of {VALID_PIPELINES}")
    if mode == "mock":
        return MockVoicePipeline(client=client, greeting=greeting, brain=brain)
    if mode == "elevenlabs":
        from .elevenlabs import ElevenLabsVoicePipeline

        return ElevenLabsVoicePipeline(client=client, greeting=greeting, brain=brain)
    if mode == "openai_tts":
        from .openai_tts import OpenAITTSVoicePipeline

        return OpenAITTSVoicePipeline(client=client, greeting=greeting, brain=brain)
    if mode == "local_tts":
        from .local_tts import LocalTTSVoicePipeline

        return LocalTTSVoicePipeline(client=client, greeting=greeting, brain=brain)
    if client is None:
        raise ValueError(f"Voice pipeline {mode!r} requires a configured ZaumOutsideClient")
    if mode == "turn_audio":
        return TurnAudioVoicePipeline(client=client, greeting=greeting)
    return RealtimeVoicePipeline(client=client, greeting=greeting)
