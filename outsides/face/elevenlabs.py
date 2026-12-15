"""Explicit ElevenLabs Text-to-Speech voice pipeline (never silent fallback)."""
from __future__ import annotations

import base64
import os
from typing import Any

import httpx

from outsides.common import ZaumOutsideClient
from .brain import PersonalFaceBrain, transcribe_audio_openai
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, VoiceTurnResult

ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_ELEVENLABS_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"
DEFAULT_ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
DEFAULT_ELEVENLABS_OUTPUT_FORMAT = "mp3_22050_32"


def _mime_for_output_format(output_format: str) -> str:
    fmt = output_format.lower()
    if fmt.startswith("ulaw"):
        return "audio/mulaw"
    if fmt.startswith("mp3"):
        return "audio/mpeg"
    if fmt.startswith("pcm"):
        return "audio/pcm"
    return "application/octet-stream"


class ElevenLabsVoicePipeline(BaseVoicePipeline):
    """Voice pipeline backed by the ElevenLabs Text-to-Speech REST API."""

    mode = "elevenlabs"

    def __init__(
        self,
        *,
        client: ZaumOutsideClient | None = None,
        greeting: str = DEFAULT_GREETING,
        api_key: str | None = None,
        voice_id: str | None = None,
        model_id: str | None = None,
        output_format: str = DEFAULT_ELEVENLABS_OUTPUT_FORMAT,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 30.0,
        brain: PersonalFaceBrain | None = None,
        stt_api_key: str | None = None,
        stt_transport: httpx.AsyncBaseTransport | None = None,
    ):
        resolved_key = (
            api_key if api_key is not None else os.environ.get("ELEVENLABS_API_KEY", "")
        ).strip()
        if not resolved_key:
            raise ValueError("ELEVENLABS_API_KEY is required when using the 'elevenlabs' voice pipeline")
        super().__init__(client=client, greeting=greeting)
        self.api_key = resolved_key
        self.voice_id = (
            voice_id if voice_id is not None else os.environ.get("ELEVENLABS_VOICE_ID", "")
        ).strip() or DEFAULT_ELEVENLABS_VOICE_ID
        self.model_id = (
            model_id if model_id is not None else os.environ.get("ELEVENLABS_MODEL_ID", "")
        ).strip() or DEFAULT_ELEVENLABS_MODEL_ID
        self.output_format = output_format
        self._transport = transport
        self._timeout_s = timeout_s
        if brain is not None:
            self.brain: PersonalFaceBrain | None = brain
        elif (
            os.environ.get("ZAUM_FACE_BRAIN", "").strip().lower() == "auto"
            and PersonalFaceBrain.has_configured_provider()
        ):
            self.brain = PersonalFaceBrain()
        else:
            self.brain = None
        if stt_api_key is not None:
            self._stt_api_key = stt_api_key.strip()
        elif self.brain is not None:
            self._stt_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        else:
            self._stt_api_key = ""
        self._stt_transport = stt_transport

    async def synthesize(self, text: str, *, output_format: str | None = None) -> tuple[str, str]:
        fmt = output_format or self.output_format
        mime = _mime_for_output_format(fmt)
        url = f"{ELEVENLABS_API_BASE}/text-to-speech/{self.voice_id}?output_format={fmt}&optimize_streaming_latency=3"
        headers = {
            "xi-api-key": self.api_key,
            "Accept": mime,
            "Content-Type": "application/json",
        }
        payload = {
            "text": text,
            "model_id": self.model_id,
        }
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            resp = await http.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            audio_b64 = base64.b64encode(resp.content).decode("ascii")
        return audio_b64, mime

    async def start_session(self, *, output_format: str | None = None) -> dict[str, Any]:
        audio_b64, audio_mime = await self.synthesize(self.greeting, output_format=output_format)
        return {
            "mode": self.mode,
            "greeting": self.greeting,
            "audio_b64": audio_b64,
            "audio_mime": audio_mime,
            "voice_id": self.voice_id,
            "model_id": self.model_id,
        }

    async def handle_text(
        self,
        text: str,
        *,
        txn_id: str | None = None,
        output_format: str | None = None,
    ) -> VoiceTurnResult:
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
        elif receipt is not None:
            reply = f"Received ({receipt.get('event_id', 'ok')}): {text}"
            meta = {"receipt": receipt}
        else:
            reply = f"I heard you: {text}"
            meta = None
        audio_b64, audio_mime = await self.synthesize(reply, output_format=output_format)
        return VoiceTurnResult(
            user_text=text,
            reply_text=reply,
            audio_b64=audio_b64,
            audio_mime=audio_mime,
            meta=meta,
        )

    async def handle_audio(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        txn_id: str | None = None,
        output_format: str | None = None,
    ) -> VoiceTurnResult:
        if self._stt_api_key:
            transcribed = await transcribe_audio_openai(
                audio_bytes,
                mime_type=mime_type,
                api_key=self._stt_api_key,
                transport=self._stt_transport,
                timeout_s=self._timeout_s,
            )
            if not transcribed:
                return VoiceTurnResult(
                    user_text="",
                    reply_text="",
                    audio_b64=None,
                    audio_mime=None,
                    meta={"ignored": "empty_transcript"},
                )
            decoded = transcribed
        else:
            decoded = audio_bytes.decode("utf-8", errors="ignore").strip() or f"<{len(audio_bytes)} bytes {mime_type}>"
        resolved_fmt = output_format
        if resolved_fmt is None and mime_type == "audio/mulaw":
            resolved_fmt = "ulaw_8000"
        return await self.handle_text(decoded, txn_id=txn_id, output_format=resolved_fmt)
