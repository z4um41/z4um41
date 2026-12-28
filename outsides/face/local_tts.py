"""Explicit local HTTP TTS pipeline (Piper / Kokoro / OpenAI-compatible local server, zero vendor keys)."""
from __future__ import annotations

import audioop
import base64
import io
import os
import wave
from typing import Any

import httpx

from outsides.common import ZaumOutsideClient
from .brain import PersonalFaceBrain, transcribe_audio_openai
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, VoiceTurnResult

TWILIO_ULAW_SAMPLE_RATE = 8000


def wav_to_ulaw8k(wav_bytes: bytes) -> bytes:
    """Convert mono/stereo 16-bit WAV audio from local TTS (Piper/Kokoro) into 8 kHz μ-law for Twilio."""
    if not wav_bytes:
        return b""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        frames = audioop.lin2lin(frames, sampwidth, 2)
    if channels > 1:
        frames = audioop.tomono(frames, 2, 0.5, 0.5)
    if framerate != TWILIO_ULAW_SAMPLE_RATE:
        frames, _ = audioop.ratecv(frames, 2, 1, framerate, TWILIO_ULAW_SAMPLE_RATE, None)
    return audioop.lin2ulaw(frames, 2)


class LocalTTSVoicePipeline(BaseVoicePipeline):
    """Voice pipeline backed by a local HTTP TTS endpoint (e.g., Piper or Kokoro container)."""

    mode = "local_tts"

    def __init__(
        self,
        *,
        client: ZaumOutsideClient | None = None,
        greeting: str = DEFAULT_GREETING,
        tts_url: str | None = None,
        voice: str | None = None,
        model: str | None = None,
        output_format: str = "wav",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 30.0,
        brain: PersonalFaceBrain | None = None,
        stt_transport: httpx.AsyncBaseTransport | None = None,
    ):
        resolved_url = (
            tts_url if tts_url is not None else os.environ.get("LOCAL_TTS_URL", "")
        ).strip()
        if not resolved_url:
            raise ValueError("LOCAL_TTS_URL is required when using the 'local_tts' voice pipeline")
        super().__init__(client=client, greeting=greeting)
        self.tts_url = resolved_url
        self.voice = (voice if voice is not None else os.environ.get("LOCAL_TTS_VOICE", "")).strip() or "default"
        self.model = (model if model is not None else os.environ.get("LOCAL_TTS_MODEL", "")).strip() or "local"
        self.output_format = output_format
        self._transport = transport
        self._timeout_s = timeout_s
        self._stt_transport = stt_transport
        if brain is not None:
            self.brain: PersonalFaceBrain | None = brain
        elif (
            os.environ.get("ZAUM_FACE_BRAIN", "").strip().lower() == "auto"
            and PersonalFaceBrain.has_configured_provider()
        ):
            self.brain = PersonalFaceBrain()
        else:
            self.brain = None

    def voice_config(self) -> dict[str, Any]:
        return {
            "provider": "local_tts",
            "tts_url": self.tts_url,
            "voice_id": self.voice,
            "voice_name": self.voice,
            "model_id": self.model,
            "output_format": self.output_format,
        }

    async def synthesize(self, text: str, *, output_format: str | None = None) -> tuple[str, str]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Cannot synthesize empty text")
        fmt = (output_format or self.output_format or "wav").strip().lower()
        want_ulaw = fmt.startswith("ulaw")
        payload = {
            "input": cleaned,
            "text": cleaned,
            "voice": self.voice,
            "model": self.model,
            "response_format": "wav",
        }
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            resp = await http.post(self.tts_url, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Local TTS failed ({resp.status_code}): {resp.text}")
        raw = resp.content
        if want_ulaw:
            out_bytes = wav_to_ulaw8k(raw)
            return base64.b64encode(out_bytes).decode("ascii"), "audio/mulaw"
        return base64.b64encode(raw).decode("ascii"), "audio/wav"

    async def handle_text(self, text: str, *, txn_id: str | None = None) -> VoiceTurnResult:
        receipt = None
        if self.client is not None:
            receipt = await self.client.post_dialogue(text, transaction_id=txn_id)
        meta: dict[str, Any] = {"mode": self.mode}
        if receipt is not None:
            meta["receipt"] = receipt
        if self.brain is not None:
            brain_reply = await self.brain.respond(text)
            reply = brain_reply.text
            meta["provider"] = brain_reply.provider
            meta["model"] = brain_reply.model
            if brain_reply.tool_notes:
                meta["tool_notes"] = brain_reply.tool_notes
        elif receipt is not None:
            reply = str(receipt.get("reply") or receipt.get("text") or "Received.")
        else:
            reply = f"You said: {text}"
        audio_b64, audio_mime = await self.synthesize(reply)
        return VoiceTurnResult(
            user_text=text,
            reply_text=reply,
            audio_b64=audio_b64,
            audio_mime=audio_mime,
            meta=meta,
        )

    async def handle_audio(
        self, audio_bytes: bytes, *, mime_type: str = "audio/wav", txn_id: str | None = None
    ) -> VoiceTurnResult:
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for local_tts handle_audio STT unless pre-transcribed")
        transcript = await transcribe_audio_openai(
            audio_bytes,
            mime_type=mime_type,
            api_key=api_key,
            transport=self._stt_transport,
        )
        return await self.handle_text(transcript, txn_id=txn_id)
