"""Explicit OpenAI Text-to-Speech voice pipeline (zero-new-vendor alt path for web & Twilio)."""
from __future__ import annotations

import audioop
import base64
import os
from typing import Any

import httpx

from outsides.common import ZaumOutsideClient
from .brain import PersonalFaceBrain, transcribe_audio_openai
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, VoiceTurnResult

OPENAI_SPEECH_URL = "https://api.openai.com/v1/audio/speech"
DEFAULT_OPENAI_TTS_MODEL = "gpt-4o-mini-tts"
DEFAULT_OPENAI_TTS_VOICE = "alloy"
OPENAI_PCM_SAMPLE_RATE = 24000
TWILIO_ULAW_SAMPLE_RATE = 8000


def pcm24k_to_ulaw8k(pcm_bytes: bytes) -> bytes:
    """Downsample 24 kHz 16-bit mono PCM from OpenAI TTS into 8 kHz μ-law for Twilio Media Streams."""
    if not pcm_bytes:
        return b""
    # Ensure even byte length for 16-bit samples.
    usable = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    if not usable:
        return b""
    resampled, _ = audioop.ratecv(usable, 2, 1, OPENAI_PCM_SAMPLE_RATE, TWILIO_ULAW_SAMPLE_RATE, None)
    return audioop.lin2ulaw(resampled, 2)


class OpenAITTSVoicePipeline(BaseVoicePipeline):
    """Voice pipeline backed by OpenAI /v1/audio/speech (supports mp3 and Twilio ulaw_8000)."""

    mode = "openai_tts"

    def __init__(
        self,
        *,
        client: ZaumOutsideClient | None = None,
        greeting: str = DEFAULT_GREETING,
        api_key: str | None = None,
        voice: str | None = None,
        model: str | None = None,
        output_format: str = "mp3",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 30.0,
        brain: PersonalFaceBrain | None = None,
        stt_transport: httpx.AsyncBaseTransport | None = None,
    ):
        resolved_key = (
            api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        ).strip()
        if not resolved_key:
            raise ValueError("OPENAI_API_KEY is required when using the 'openai_tts' voice pipeline")
        super().__init__(client=client, greeting=greeting)
        self.api_key = resolved_key
        self.voice = (voice if voice is not None else os.environ.get("OPENAI_TTS_VOICE", "")).strip() or DEFAULT_OPENAI_TTS_VOICE
        self.model = (model if model is not None else os.environ.get("OPENAI_TTS_MODEL", "")).strip() or DEFAULT_OPENAI_TTS_MODEL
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
            "provider": "openai_tts",
            "voice_id": self.voice,
            "voice_name": self.voice,
            "model_id": self.model,
            "output_format": self.output_format,
        }

    async def synthesize(self, text: str, *, output_format: str | None = None) -> tuple[str, str]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Cannot synthesize empty text")
        fmt = (output_format or self.output_format or "mp3").strip().lower()
        want_ulaw = fmt.startswith("ulaw")
        api_format = "pcm" if want_ulaw else "mp3"
        payload = {
            "model": self.model,
            "voice": self.voice,
            "input": cleaned,
            "response_format": api_format,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            resp = await http.post(OPENAI_SPEECH_URL, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI TTS failed ({resp.status_code}): {resp.text}")
        raw = resp.content
        if want_ulaw:
            out_bytes = pcm24k_to_ulaw8k(raw)
            return base64.b64encode(out_bytes).decode("ascii"), "audio/mulaw"
        return base64.b64encode(raw).decode("ascii"), "audio/mpeg"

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
        transcript = await transcribe_audio_openai(
            audio_bytes,
            mime_type=mime_type,
            api_key=self.api_key,
            transport=self._stt_transport,
        )
        return await self.handle_text(transcript, txn_id=txn_id)
