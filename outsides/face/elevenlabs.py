"""Explicit ElevenLabs Text-to-Speech voice pipeline (never silent fallback)."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx

from outsides.common import ZaumOutsideClient
from .brain import PersonalFaceBrain, transcribe_audio_openai
from .pipeline import BaseVoicePipeline, DEFAULT_GREETING, VoiceTurnResult

log = logging.getLogger("zaum.face.elevenlabs")

ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_ELEVENLABS_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"
DEFAULT_ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
DEFAULT_ELEVENLABS_OUTPUT_FORMAT = "mp3_22050_32"
ALLOWED_TTS_MODELS = ("eleven_flash_v2_5", "eleven_v3", "eleven_multilingual_v2", "eleven_turbo_v2_5")
_AUDIO_TAG_RE = re.compile(r"\s*\[[a-zA-Z][a-zA-Z0-9\s\-_]{0,32}\]\s*")


def strip_audio_tags(text: str) -> str:
    """Remove ElevenLabs v3 inline performance tags like [whispers] or [laughs] for clean UI captions."""
    cleaned = _AUDIO_TAG_RE.sub(" ", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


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
        memory_dir: str | Path | None = None,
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
        self.voice_name: str = ""
        self.model_id = (
            model_id if model_id is not None else os.environ.get("ELEVENLABS_MODEL_ID", "")
        ).strip() or DEFAULT_ELEVENLABS_MODEL_ID
        self.stability: float | None = None
        self.similarity_boost: float | None = None
        self.style: float | None = None
        self.speed: float | None = None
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
        resolved_mem = (
            Path(str(memory_dir).strip())
            if memory_dir is not None and str(memory_dir).strip()
            else (self.brain.memory_dir if self.brain is not None else None)
        )
        if resolved_mem is None:
            env_mem = os.environ.get("ZAUM_FACE_MEMORY_DIR", "").strip()
            resolved_mem = Path(env_mem) if env_mem else None
        self._voice_config_path: Path | None = (resolved_mem / "voice_config.json") if resolved_mem is not None else None
        self._owner_audio_samples: list[tuple[bytes, str]] = []
        self._owner_audio_bytes_total: int = 0
        self._max_owner_audio_bytes: int = 3 * 1024 * 1024  # ~3 MB rolling buffer
        self._sample_requester: Any = None
        self._load_voice_config()
        if self.brain is not None and hasattr(self.brain, "attach_voice_controller"):
            self.brain.attach_voice_controller(self)
        if stt_api_key is not None:
            self._stt_api_key = stt_api_key.strip()
        elif self.brain is not None:
            self._stt_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        else:
            self._stt_api_key = ""
        self._stt_transport = stt_transport

    def _load_voice_config(self) -> None:
        if self._voice_config_path is None or not self._voice_config_path.is_file():
            return
        try:
            data = json.loads(self._voice_config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        if isinstance(data.get("voice_id"), str) and data["voice_id"].strip():
            self.voice_id = data["voice_id"].strip()
        if isinstance(data.get("voice_name"), str):
            self.voice_name = data["voice_name"].strip()
        if isinstance(data.get("model_id"), str) and data["model_id"].strip() in ALLOWED_TTS_MODELS:
            self.model_id = data["model_id"].strip()
        for attr in ("stability", "similarity_boost", "style", "speed"):
            val = data.get(attr)
            if isinstance(val, (int, float)):
                setattr(self, attr, float(val))

    def _save_voice_config(self) -> None:
        if self._voice_config_path is None:
            return
        try:
            self._voice_config_path.parent.mkdir(parents=True, exist_ok=True)
            self._voice_config_path.write_text(
                json.dumps(self.voice_config(), indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def voice_config(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "voice_name": self.voice_name,
            "model_id": self.model_id,
            "stability": self.stability,
            "similarity_boost": self.similarity_boost,
            "style": self.style,
            "speed": self.speed,
            "v3_audio_tags_active": self.model_id == "eleven_v3",
            "owner_audio_samples_count": len(self._owner_audio_samples),
        }

    def configure_voice(
        self,
        *,
        voice_id: str | None = None,
        voice_name: str | None = None,
        model_id: str | None = None,
        stability: float | None = None,
        similarity_boost: float | None = None,
        style: float | None = None,
        speed: float | None = None,
    ) -> dict[str, Any]:
        if voice_id is not None and str(voice_id).strip():
            self.voice_id = str(voice_id).strip()
        if voice_name is not None:
            self.voice_name = str(voice_name).strip()
        if model_id is not None and str(model_id).strip():
            m = str(model_id).strip()
            if m not in ALLOWED_TTS_MODELS:
                raise ValueError(f"Unsupported model_id '{m}'. Allowed: {', '.join(ALLOWED_TTS_MODELS)}")
            self.model_id = m
        if stability is not None:
            self.stability = max(0.0, min(1.0, float(stability)))
        if similarity_boost is not None:
            self.similarity_boost = max(0.0, min(1.0, float(similarity_boost)))
        if style is not None:
            self.style = max(0.0, min(1.0, float(style)))
        if speed is not None:
            self.speed = max(0.7, min(1.2, float(speed)))
        self._save_voice_config()
        return {"status": "updated", **self.voice_config()}

    def set_owner_sample_requester(self, requester: Any) -> None:
        """Register an async callback that requests the owner's local audio buffer on demand."""
        self._sample_requester = requester

    def record_owner_audio_sample(self, audio_bytes: bytes, *, mime_type: str = "audio/wav") -> None:
        if not audio_bytes:
            return
        self._owner_audio_samples.append((audio_bytes, mime_type))
        self._owner_audio_bytes_total += len(audio_bytes)
        while self._owner_audio_bytes_total > self._max_owner_audio_bytes and len(self._owner_audio_samples) > 1:
            old_bytes, _ = self._owner_audio_samples.pop(0)
            self._owner_audio_bytes_total -= len(old_bytes)

    async def list_voices(self, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        url = f"{ELEVENLABS_API_BASE}/voices"
        headers = {"xi-api-key": self.api_key, "Accept": "application/json"}
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            resp = await http.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        raw_voices = [v for v in (data.get("voices") or []) if isinstance(v, dict)]
        start = max(0, int(offset))
        end = start + max(1, min(int(limit), 100))
        out: list[dict[str, Any]] = []
        for v in raw_voices[start:end]:
            labels = v.get("labels") or {}
            traits = ", ".join(
                str(labels.get(k))
                for k in ("gender", "accent", "age", "descriptive", "use_case")
                if labels.get(k)
            )
            desc = (v.get("description") or "").strip()[:90]
            entry: dict[str, Any] = {
                "voice_id": v.get("voice_id", ""),
                "name": v.get("name", ""),
            }
            if traits:
                entry["traits"] = traits
            if desc:
                entry["description"] = desc
            out.append(entry)
        return {
            "total": len(raw_voices),
            "offset": start,
            "count": len(out),
            "voices": out,
        }

    async def design_voice(
        self,
        *,
        voice_description: str,
        voice_name: str,
        preview_text: str | None = None,
        switch_to: bool = True,
    ) -> dict[str, Any]:
        desc = (voice_description or "").strip()
        if len(desc) < 20:
            raise ValueError("voice_description must be at least 20 characters")
        name = (voice_name or "").strip() or "Designed Voice"
        headers = {
            "xi-api-key": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        preview_payload: dict[str, Any] = {
            "voice_description": desc[:1000],
            "model_id": "eleven_ttv_v3",
        }
        if preview_text and len(preview_text.strip()) >= 100:
            preview_payload["text"] = preview_text.strip()[:1000]
        else:
            preview_payload["auto_generate_text"] = True

        step = "design"
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=max(self._timeout_s, 45.0)) as http:
                prev_resp = await http.post(
                    f"{ELEVENLABS_API_BASE}/text-to-voice/design",
                    headers=headers,
                    json=preview_payload,
                )
                prev_resp.raise_for_status()
                previews = (prev_resp.json() or {}).get("previews") or []
                if not previews:
                    return {
                        "status": "error",
                        "step": "design",
                        "message": "ElevenLabs Voice Design returned no previews.",
                    }
                generated_voice_id = str(previews[0].get("generated_voice_id") or "").strip()
                if not generated_voice_id:
                    return {
                        "status": "error",
                        "step": "design",
                        "message": "Voice Design preview missing generated_voice_id.",
                    }

                step = "create"
                create_resp = await http.post(
                    f"{ELEVENLABS_API_BASE}/text-to-voice",
                    headers=headers,
                    json={
                        "voice_name": name[:80],
                        "voice_description": desc[:1000],
                        "generated_voice_id": generated_voice_id,
                    },
                )
                create_resp.raise_for_status()
                created = create_resp.json() or {}
        except httpx.TimeoutException:
            return {
                "status": "error",
                "step": step,
                "message": f"ElevenLabs Voice Design timed out during '{step}' step; active voice preserved.",
            }
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code == 403:
                return {
                    "status": "error",
                    "step": step,
                    "http_status": 403,
                    "message": (
                        f"ElevenLabs rejected Voice Design during '{step}' step (HTTP 403). "
                        "The API key likely lacks voices_write / Voice Design permission, or the account tier "
                        "does not include Voice Design. Active voice preserved."
                    ),
                }
            return {
                "status": "error",
                "step": step,
                "http_status": status_code,
                "message": f"ElevenLabs Voice Design failed during '{step}' step (HTTP {status_code}); active voice preserved.",
            }
        new_voice_id = str(created.get("voice_id") or "").strip()
        if not new_voice_id:
            return {
                "status": "error",
                "step": "create",
                "message": "ElevenLabs Voice Design create step returned no voice_id; active voice preserved.",
            }
        activated = False
        if switch_to:
            self.configure_voice(voice_id=new_voice_id, voice_name=name)
            activated = True
        return {
            "status": "designed",
            "step": "activated" if activated else "created",
            "voice_id": new_voice_id,
            "voice_name": name,
            "switched": activated,
        }

    async def clone_owner_voice(
        self,
        *,
        name: str = "Owner Voice",
        description: str = "Instant voice clone created with owner consent from live conversation",
        switch_to: bool = True,
    ) -> dict[str, Any]:
        if not self._owner_audio_samples and self._sample_requester is not None:
            try:
                await self._sample_requester()
            except Exception:
                pass
        if not self._owner_audio_samples:
            return {
                "status": "needs_audio_sample",
                "message": (
                    "No raw owner audio samples have been captured yet in this session. "
                    "Ask the owner to send a short voice sample (30-60 seconds of clear speech) "
                    "before cloning."
                ),
            }
        headers = {"xi-api-key": self.api_key, "Accept": "application/json"}
        files = []
        for idx, (raw, mime) in enumerate(self._owner_audio_samples):
            ext = "mp3" if "mpeg" in mime else ("m4a" if "mp4" in mime or "m4a" in mime else "wav")
            files.append(("files", (f"sample_{idx}.{ext}", raw, mime)))
        form_data = {"name": (name or "Owner Voice").strip()[:80], "description": description[:500]}
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=max(self._timeout_s, 45.0)) as http:
                resp = await http.post(
                    f"{ELEVENLABS_API_BASE}/voices/add",
                    headers=headers,
                    data=form_data,
                    files=files,
                )
                resp.raise_for_status()
                created = resp.json() or {}
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code == 403:
                return {
                    "status": "error",
                    "http_status": 403,
                    "message": (
                        "ElevenLabs rejected Instant Voice Cloning (HTTP 403). The API key likely lacks "
                        "voices_write permission or the account plan does not include voice cloning."
                    ),
                }
            return {
                "status": "error",
                "http_status": status_code,
                "message": f"ElevenLabs Voice Cloning failed (HTTP {status_code}): {exc.response.text[:200]}",
            }
        new_voice_id = str(created.get("voice_id") or "").strip()
        if switch_to and new_voice_id:
            self.configure_voice(voice_id=new_voice_id, voice_name=form_data["name"])
        return {
            "status": "cloned",
            "voice_id": new_voice_id,
            "voice_name": form_data["name"],
            "samples_used": len(self._owner_audio_samples),
            "switched": switch_to,
        }

    async def synthesize(self, text: str, *, output_format: str | None = None) -> tuple[str, str]:
        fmt = output_format or self.output_format
        mime = _mime_for_output_format(fmt)
        url = f"{ELEVENLABS_API_BASE}/text-to-speech/{self.voice_id}?output_format={fmt}&optimize_streaming_latency=3"
        headers = {
            "xi-api-key": self.api_key,
            "Accept": mime,
            "Content-Type": "application/json",
        }
        payload = self._build_tts_payload(text)
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            resp = await http.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            audio_b64 = base64.b64encode(resp.content).decode("ascii")
        return audio_b64, mime

    def _build_tts_payload(self, text: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "text": text,
            "model_id": self.model_id,
        }
        voice_settings: dict[str, Any] = {}
        if self.stability is not None:
            voice_settings["stability"] = self.stability
        if self.similarity_boost is not None:
            voice_settings["similarity_boost"] = self.similarity_boost
        if self.style is not None:
            voice_settings["style"] = self.style
        if self.speed is not None:
            voice_settings["speed"] = self.speed
        if voice_settings:
            payload["voice_settings"] = voice_settings
        return payload

    async def stream_synthesize(
        self,
        text: str,
        *,
        output_format: str | None = None,
        chunk_size: int = 3200,
    ):
        """Yield raw audio chunks from ElevenLabs `/stream` as soon as the first syllable arrives."""
        fmt = output_format or self.output_format
        mime = _mime_for_output_format(fmt)
        url = f"{ELEVENLABS_API_BASE}/text-to-speech/{self.voice_id}/stream?output_format={fmt}&optimize_streaming_latency=4"
        headers = {
            "xi-api-key": self.api_key,
            "Accept": mime,
            "Content-Type": "application/json",
        }
        payload = self._build_tts_payload(text)
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_s) as http:
            async with http.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes(chunk_size=chunk_size):
                    if chunk:
                        yield chunk, mime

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
            if self.brain is not None:
                try:
                    receipt = await self.client.post_dialogue(text, transaction_id=txn_id)
                except Exception as exc:
                    # The brain still answers, but this turn is not in the pair room. Say so.
                    log.warning("dialogue post failed; this turn is not recorded in Matrix (%s): %s",
                                type(exc).__name__, exc)
                    receipt = None
            else:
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
        display_reply = strip_audio_tags(reply) if self.model_id == "eleven_v3" else reply
        return VoiceTurnResult(
            user_text=text,
            reply_text=display_reply,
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
        self.record_owner_audio_sample(audio_bytes, mime_type=mime_type)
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
