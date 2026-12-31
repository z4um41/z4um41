"""Twilio Voice TwiML, Media Streams WebSocket protocol, and custody-gated SMS bridge."""
from __future__ import annotations

import asyncio
import audioop
import base64
import hashlib
import hmac
import io
import logging
import os
import time
import wave
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from xml.sax.saxutils import escape

from fastapi import WebSocket, WebSocketDisconnect

from outsides.common import ZaumOutsideClient

log = logging.getLogger("zaum.face.twilio")


def mulaw_to_wav(mulaw_bytes: bytes, *, sample_rate: int = 8000) -> bytes:
    """Wrap raw 8kHz G.711 mu-law bytes in a standard 16-bit mono PCM WAV container."""
    pcm = audioop.ulaw2lin(mulaw_bytes, 2)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def compute_twilio_signature(url: str, params: Mapping[str, Any] | None, auth_token: str) -> str:
    """Compute Twilio X-Twilio-Signature (HMAC-SHA1 + base64 over URL + sorted form params)."""
    payload = url
    if params:
        for key in sorted(params.keys()):
            payload += f"{key}{params[key]}"
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(
    url: str,
    params: Mapping[str, Any] | None,
    signature: str | None,
    auth_token: str,
) -> bool:
    """Verify Twilio webhook X-Twilio-Signature using constant-time comparison."""
    if not signature or not auth_token:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature.strip())


_CALL_METADATA_KEYS = (
    "From",
    "To",
    "CallSid",
    "FromCity",
    "FromState",
    "FromCountry",
    "ForwardedFrom",
    "CallerName",
    "StirVerstat",
    "Direction",
    "recipient_name",
    "purpose",
)


def extract_call_metadata(params: Mapping[str, Any] | None) -> dict[str, str]:
    """Extract non-empty pre-pickup Twilio call metadata for stream handoff."""
    if not params:
        return {}
    out: dict[str, str] = {}
    for key in _CALL_METADATA_KEYS:
        raw = params.get(key)
        val = str(raw).strip() if raw is not None else ""
        if val:
            out[key] = val
    return out


def build_reject_twiml(*, reason: str = "rejected") -> str:
    """Return TwiML that rejects an incoming call immediately with zero stream/LLM cost."""
    safe_reason = reason if reason in ("rejected", "busy") else "rejected"
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Reject reason="{safe_reason}"/></Response>'


def has_enough_speech(raw_ulaw: bytes, *, rms_threshold: int = 400, min_ratio: float = 0.15, frame_bytes: int = 160) -> bool:
    """Return True only if enough 20ms μ-law frames exceed the RMS speech floor (skips silent hiss before STT)."""
    if not raw_ulaw or len(raw_ulaw) < frame_bytes:
        return False
    total = len(raw_ulaw) // frame_bytes
    active = 0
    for i in range(total):
        chunk = raw_ulaw[i * frame_bytes : (i + 1) * frame_bytes]
        if audioop.rms(audioop.ulaw2lin(chunk, 2), 2) >= rms_threshold:
            active += 1
    return (active / total) >= min_ratio


def pop_speakable_chunk(buffer: str, *, final: bool = False, min_clause_chars: int = 56) -> tuple[str, str]:
    """Pop the first complete sentence/clause from a streaming LLM text buffer for low-latency TTS."""
    if not buffer:
        return "", ""
    if final:
        return buffer.strip(), ""
    # Prefer natural sentence boundaries first (. ! ? or newline followed by whitespace or end).
    best = -1
    for i, ch in enumerate(buffer):
        if ch in ".!?\n":
            nxt = buffer[i + 1] if i + 1 < len(buffer) else ""
            if ch == "\n" or nxt in (" ", "\t", "\n"):
                best = i + 1
                break
    if best > 0:
        return buffer[:best].strip(), buffer[best:].lstrip()
    # Fall back to a clause boundary once enough words have arrived so first audio starts quickly.
    if len(buffer) >= min_clause_chars:
        for i in range(min_clause_chars - 1, -1, -1):
            ch = buffer[i]
            if ch in ",;:—" and (i + 1 < len(buffer) and buffer[i + 1] == " "):
                return buffer[: i + 1].strip(), buffer[i + 1 :].lstrip()
    return "", buffer


def build_voice_twiml(
    stream_url: str,
    *,
    greeting: str | None = None,
    stream_params: Mapping[str, str] | None = None,
) -> str:
    say_block = f"<Say>{escape(greeting)}</Say>" if greeting else ""
    params_xml = "".join(
        f'<Parameter name="{escape(str(k))}" value="{escape(str(v))}"/>'
        for k, v in (stream_params or {}).items()
        if str(k).strip() and str(v).strip()
    )
    stream_block = (
        f'<Stream url="{escape(stream_url)}">{params_xml}</Stream>'
        if params_xml
        else f'<Stream url="{escape(stream_url)}"/>'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response>{say_block}<Connect>{stream_block}</Connect></Response>"
    )


_PRESENCE_PHRASES: tuple[str, ...] = ("Mm.", "Hmm.")
_PRESENCE_CUE_CACHE: dict[tuple[str, str], bytes] = {}


def get_cached_presence_cue(voice_id: str, seq: int = 0) -> tuple[str, bytes] | None:
    """Return a rotated cached 8kHz μ-law floor-holding cue for the active voice, or None if cold."""
    vid = (voice_id or "").strip()
    if not vid:
        return None
    n = len(_PRESENCE_PHRASES)
    for offset in range(n):
        phrase = _PRESENCE_PHRASES[(seq + offset) % n]
        audio = _PRESENCE_CUE_CACHE.get((vid, phrase))
        if audio:
            return phrase, audio
    return None


async def warm_presence_cues(pipeline: Any) -> int:
    """Pre-synthesize brief in-voice floor-holding cues into RAM (0ms runtime latency, $0 LLM cost)."""
    vid = str(getattr(pipeline, "voice_id", "") or "").strip()
    if not vid or not hasattr(pipeline, "synthesize"):
        return 0
    warmed = 0
    for phrase in _PRESENCE_PHRASES:
        key = (vid, phrase)
        if key in _PRESENCE_CUE_CACHE:
            continue
        try:
            audio_b64, _ = await pipeline.synthesize(phrase, output_format="ulaw_8000")
            raw = base64.b64decode(audio_b64) if audio_b64 else b""
            if raw:
                _PRESENCE_CUE_CACHE[key] = raw
                warmed += 1
        except Exception as exc:
            log.warning("presence cue warmup failed (%s, %s): %s", phrase, type(exc).__name__, exc)
    return warmed


def _load_twilio_voice_config() -> dict[str, int]:
    """Load explicit Twilio Media Streams audio thresholds from `beings/face/runtime.json`."""
    import runtime_config
    cfg = runtime_config.being("face").get("twilio_voice")
    if not isinstance(cfg, dict):
        raise ValueError("beings/face/runtime.json missing 'twilio_voice' object")
    keys = (
        "speech_rms_threshold",
        "barge_in_rms_threshold",
        "barge_in_chunks_needed",
        "silence_chunks_to_flush",
        "max_utterance_seconds",
    )
    missing = [k for k in keys if k not in cfg]
    if missing:
        raise ValueError(f"beings/face/runtime.json twilio_voice missing required keys: {missing}")
    return {k: int(cfg[k]) for k in keys}


class _CallLanguageTracker:
    """Sticky per-call Whisper language tracker.

    Ignores short/low-signal utterances (e.g. "yeah", "mm-hm") so a single
    backchannel cannot flip the call's detected language. Supplies the sticky
    language as a Whisper hint on short clips and overlap checks, while leaving
    longer utterances free to auto-detect so genuine mid-call switches trigger
    after `switch_streak` consecutive substantive turns.
    """

    def __init__(
        self,
        *,
        min_words: int = 4,
        switch_streak: int = 2,
        short_clip_bytes: int = 12000,
    ) -> None:
        self.current = ""
        self.pending = ""
        self.pending_streak = 0
        self.min_words = min_words
        self.switch_streak = switch_streak
        self.short_clip_bytes = short_clip_bytes

    def hint_for_clip(self, audio_len: int) -> str | None:
        if self.current and audio_len < self.short_clip_bytes:
            return self.current
        return None

    def observe(self, detected_lang: str, transcript: str) -> str:
        lang = (detected_lang or "").strip().lower()
        if not lang or len((transcript or "").split()) < self.min_words:
            return self.current
        if not self.current:
            self.current = lang
            self.pending = ""
            self.pending_streak = 0
            return self.current
        if lang == self.current:
            self.pending = ""
            self.pending_streak = 0
            return self.current
        if lang == self.pending:
            self.pending_streak += 1
        else:
            self.pending = lang
            self.pending_streak = 1
        if self.pending_streak >= self.switch_streak:
            self.current = lang
            self.pending = ""
            self.pending_streak = 0
        return self.current


def _person_id_for_call(caller_number: str, auth_level: str, call_sid: str = "") -> str:
    """Resolve the uniform colon-free `person_id` for a phone call along the #155 continuum."""
    if auth_level == "owner_verified":
        return "owner"
    digits = "".join(ch for ch in (caller_number or "") if ch.isdigit())
    if digits:
        return f"phone_{digits}"
    sid = "".join(ch for ch in (call_sid or "") if ch.isalnum() or ch in "_-")
    return f"anon_{sid}" if sid else "anon_unknown"


async def handle_media_stream(
    websocket: WebSocket,
    *,
    pipeline: Any,
    caller_number: str | None = None,
    require_doorman: bool = False,
    face_db: Any = None,
) -> None:
    """Handle Twilio Media Streams WebSocket lifecycle: connected, start, media, mark, stop."""
    await websocket.accept()
    voice_cfg = _load_twilio_voice_config()
    call_metadata: dict[str, str] = {}
    stream_sid: str | None = None
    is_elevenlabs = getattr(pipeline, "mode", None) == "elevenlabs"
    utterance = bytearray()
    speech_started = False
    silence_chunks = 0
    speech_rms_threshold = voice_cfg["speech_rms_threshold"]
    barge_in_rms_threshold = voice_cfg["barge_in_rms_threshold"]
    barge_in_chunks_needed = voice_cfg["barge_in_chunks_needed"]
    barge_in_streak = 0
    barge_in_buf = bytearray()
    barge_in_silence = 0
    barge_in_active = False
    playing_until = 0.0
    current_assistant_text = ""
    lang_tracker = _CallLanguageTracker()
    held_utterance = bytearray()
    held_since = 0.0
    send_lock = asyncio.Lock()
    active_responder: asyncio.Task[None] | None = None
    bg_tasks: set[asyncio.Task[None]] = set()
    presence_cue_seq = 0
    turn_gen = 0

    async def _ws_send(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def _cancel_responder(*, send_clear: bool = True) -> None:
        nonlocal active_responder, playing_until, turn_gen
        turn_gen += 1
        task = active_responder
        active_responder = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # invariant: best-effort task cancel on barge-in
                pass
        if send_clear and stream_sid:
            pending_marks.clear()
            playing_until = 0.0
            held_utterance.clear()
            held_since = 0.0
            _log_ev("barge_in_clear")
            await _ws_send({"event": "clear", "streamSid": stream_sid})

    async def _run_turn(raw_utt: bytes, forced_text: str = "", *, gen: int = 0) -> None:
        nonlocal playing_until, speech_started, silence_chunks, held_since, current_assistant_text
        try:
            full_utt = (bytes(held_utterance) + raw_utt) if (not forced_text and held_utterance) else raw_utt
            if not forced_text:
                speaker_res = speaker_tracker.check_utterance(raw_utt)
                if speaker_res.speaker_changed:
                    log.warning(
                        "twilio speaker change detected: cluster=%s status=%s sim=%.3f",
                        speaker_res.cluster_id,
                        speaker_res.status,
                        speaker_res.similarity,
                    )
            else:
                speaker_res = None
            wav_bytes = mulaw_to_wav(full_utt) if full_utt else b""
            _turn_brain = getattr(pipeline, "brain", None)
            per_call_meta = dict(call_metadata or {"From": caller_number or ""})
            per_call_auth = (
                _turn_brain._resolve_turn_auth_level(per_call_meta)
                if (_turn_brain is not None and hasattr(_turn_brain, "_resolve_turn_auth_level"))
                else "unknown"
            )
            if (
                is_elevenlabs
                and hasattr(pipeline, "stream_synthesize")
                and _turn_brain is not None
                and (forced_text or getattr(pipeline, "_stt_api_key", ""))
            ):
                from outsides.face.brain import transcribe_audio_openai_with_meta

                # Only buffer voice samples from verified owner calls with no speaker change (#157).
                if (
                    not forced_text
                    and per_call_auth == "owner_verified"
                    and (speaker_res is None or not speaker_res.speaker_changed)
                    and hasattr(pipeline, "record_owner_audio_sample")
                ):
                    pipeline.record_owner_audio_sample(wav_bytes, mime_type="audio/wav")
                if forced_text:
                    transcribed = forced_text
                else:
                    t_stt_start = time.monotonic()
                    transcribed, detected_lang = await transcribe_audio_openai_with_meta(
                        wav_bytes,
                        mime_type="audio/wav",
                        api_key=pipeline._stt_api_key,
                        language=lang_tracker.hint_for_clip(len(full_utt)),
                        transport=getattr(pipeline, "_stt_transport", None),
                    )
                    stt_ms = (time.monotonic() - t_stt_start) * 1000.0
                    lang_tracker.observe(detected_lang, transcribed)
                    _log_ev(
                        "stt_done",
                        {
                            "stt_ms": round(stt_ms, 1),
                            "bytes": len(full_utt),
                            "chars": len(transcribed),
                            "lang": lang_tracker.current,
                            "gen": gen,
                        },
                    )
                if lang_tracker.current:
                    per_call_meta["detected_language"] = lang_tracker.current
                if not transcribed:
                    return
                te_task: asyncio.Task[Any] | None = None
                release_audio = asyncio.Event()
                if not forced_text:
                    te_task = asyncio.create_task(
                        overlap_gate.evaluate_turn_end(
                            caller_text=transcribed,
                            assistant_text=current_assistant_text,
                            silence_ms=int(silence_chunks_to_flush * 20),
                        )
                    )
                else:
                    release_audio.set()
                tts_queue: asyncio.Queue[str | None] = asyncio.Queue()
                streamed_chars = 0
                pending_text = ""
                sent_first = False
                total_tts_chars = 0

                def _on_text_delta(delta: str) -> None:
                    nonlocal pending_text, streamed_chars
                    if not delta:
                        return
                    pending_text += delta
                    while True:
                        seg, rest = pop_speakable_chunk(pending_text, final=False)
                        if not seg:
                            break
                        pending_text = rest
                        streamed_chars += len(seg)
                        tts_queue.put_nowait(seg)

                async def _tts_pump() -> None:
                    nonlocal playing_until, sent_first, total_tts_chars, current_assistant_text
                    while True:
                        seg = await tts_queue.get()
                        if seg is None:
                            break
                        seg = seg.strip()
                        if not seg:
                            continue
                        # Wait until parallel turn-end check confirms complete before emitting audio.
                        await release_audio.wait()
                        if gen != turn_gen or speech_started:
                            return
                        current_assistant_text = f"{current_assistant_text} {seg}".strip()
                        total_tts_chars += len(seg)
                        if not sent_first and time.monotonic() < playing_until:
                            await _ws_send({"event": "clear", "streamSid": stream_sid})
                            playing_until = 0.0
                        playing_until = max(playing_until, time.monotonic())
                        async for chunk, _ in pipeline.stream_synthesize(seg, output_format="ulaw_8000"):
                            if gen != turn_gen:
                                return
                            if not chunk:
                                continue
                            if not sent_first:
                                if speech_started or gen != turn_gen:
                                    return
                                sent_first = True
                                if cue_task is not None and not cue_task.done():
                                    cue_task.cancel()
                                _log_ev("tts_first_byte", {"chars": len(seg), "streamed": True, "gen": gen})
                            await _ws_send({
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {"payload": base64.b64encode(chunk).decode("ascii")},
                            })
                            playing_until = max(playing_until, time.monotonic()) + (len(chunk) / 8000.0)
                    if sent_first:
                        _log_ev("tts_end", {"chars": total_tts_chars, "gen": gen})
                        playing_until += 0.25

                cue_task: asyncio.Task[None] | None = None

                async def _maybe_send_presence_cue() -> None:
                    nonlocal playing_until, presence_cue_seq
                    await asyncio.sleep(0.38)
                    if gen != turn_gen or speech_started or sent_first or not stream_sid:
                        return
                    vid = str(getattr(pipeline, "voice_id", "") or "").strip()
                    cue = get_cached_presence_cue(vid, presence_cue_seq)
                    if cue is None:
                        return
                    phrase, cue_bytes = cue
                    presence_cue_seq += 1
                    playing_until = max(playing_until, time.monotonic()) + (len(cue_bytes) / 8000.0)
                    _log_ev("presence_cue", {"phrase": phrase, "bytes": len(cue_bytes), "voice_id": vid, "cached": True, "gen": gen})
                    await _ws_send({
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": base64.b64encode(cue_bytes).decode("ascii")},
                    })

                cue_task = asyncio.create_task(_maybe_send_presence_cue())
                pump_task = asyncio.create_task(_tts_pump())
                brain_task = asyncio.create_task(
                    _turn_brain.respond(
                        transcribed,
                        on_text_delta=_on_text_delta,
                        commit_gate=release_audio,
                        call_metadata=per_call_meta,
                    )
                )
                current_assistant_text = ""
                try:
                    if te_task is not None:
                        te = await te_task
                        if gen != turn_gen or speech_started:
                            for t in (cue_task, brain_task, pump_task):
                                if t is not None and not t.done():
                                    t.cancel()
                            await asyncio.gather(
                                *(t for t in (cue_task, brain_task, pump_task) if t is not None),
                                return_exceptions=True,
                            )
                            return
                        te_detail = te.to_detail()
                        te_detail["gen"] = gen
                        _log_ev("turn_end_check", te_detail)
                        hold_elapsed = (time.monotonic() - held_since) if held_since > 0.0 else 0.0
                        if (
                            te.status == "incomplete"
                            and te.confidence >= 0.7
                            and hold_elapsed < 3.5
                            and len(full_utt) < max_utterance_bytes
                        ):
                            for t in (cue_task, brain_task, pump_task):
                                if t is not None and not t.done():
                                    t.cancel()
                            await asyncio.gather(
                                *(t for t in (cue_task, brain_task, pump_task) if t is not None),
                                return_exceptions=True,
                            )
                            held_utterance[:] = full_utt
                            if held_since == 0.0:
                                held_since = time.monotonic()
                            return
                        held_utterance.clear()
                        held_since = 0.0
                        release_audio.set()
                    reply_obj = await brain_task
                    tail, _ = pop_speakable_chunk(pending_text, final=True)
                    if tail:
                        streamed_chars += len(tail)
                        tts_queue.put_nowait(tail)
                    elif streamed_chars == 0:
                        reply_text = str(reply_obj.text or "").strip()
                        if reply_text:
                            tts_queue.put_nowait(reply_text)
                    tts_queue.put_nowait(None)
                    await pump_task
                    if cue_task is not None and not cue_task.done():
                        cue_task.cancel()
                        await asyncio.gather(cue_task, return_exceptions=True)
                    # Record committed turn strictly inside its participant-owned scope (#155 Slice 2).
                    if gen == turn_gen and not speech_started:
                        try:
                            from outsides.face.db import private_scope_id, shared_scope_id
                            from outsides.face.doorman import normalize_phone

                            call_sid = str(call_metadata.get("CallSid") or "").strip()
                            caller_raw = str(per_call_meta.get("From") or caller_number or "")
                            person_id = _person_id_for_call(caller_raw, per_call_auth, call_sid)
                            existing = active_face_db.get_person(person_id)
                            claim_status = (
                                existing["claim_status"]
                                if existing is not None
                                else ("claimed" if person_id == "owner" else "provisional")
                            )
                            display = (
                                existing["display_name"]
                                if existing is not None
                                else ("Owner" if person_id == "owner" else (caller_raw or person_id))
                            )
                            active_face_db.upsert_person(
                                person_id,
                                display,
                                phone_norm=normalize_phone(caller_raw),
                                claim_status=claim_status,
                                preferred_language=lang_tracker.current,
                            )
                            scope_id = (
                                private_scope_id("owner")
                                if person_id == "owner"
                                else shared_scope_id("owner", person_id)
                            )
                            turn_tag = f"{call_sid or stream_sid or 'call'}:g{gen}"
                            active_face_db.append_scoped_turn(
                                turn_id=f"{turn_tag}:u",
                                scope_id=scope_id,
                                author_person_id=person_id,
                                role="user",
                                text=transcribed,
                            )
                            final_reply = str(reply_obj.text or current_assistant_text or "").strip()
                            if final_reply:
                                active_face_db.append_scoped_turn(
                                    turn_id=f"{turn_tag}:a",
                                    scope_id=scope_id,
                                    author_person_id="owner",
                                    role="assistant",
                                    text=final_reply,
                                )
                        except Exception as exc:  # invariant: never drop a live call on memory write failure
                            log.warning("twilio scoped turn write failed (%s): %s", type(exc).__name__, exc)
                except BaseException:
                    for t in (te_task, cue_task, brain_task, pump_task):
                        if t is not None and not t.done():
                            t.cancel()
                    await asyncio.gather(
                        *(t for t in (te_task, cue_task, brain_task, pump_task) if t is not None),
                        return_exceptions=True,
                    )
                    raise
            else:
                turn = (
                    await pipeline.handle_audio(wav_bytes, mime_type="audio/wav", output_format="ulaw_8000")
                    if is_elevenlabs
                    else await pipeline.handle_audio(wav_bytes, mime_type="audio/wav")
                )
                if turn.audio_b64:
                    if time.monotonic() < playing_until:
                        await _ws_send({"event": "clear", "streamSid": stream_sid})
                    await _ws_send({
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": turn.audio_b64},
                    })
                    playing_until = time.monotonic() + (len(base64.b64decode(turn.audio_b64)) / 8000.0) + 0.25
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("twilio utterance failed (%s): %s", type(exc).__name__, exc)

    def _spawn_responder(raw_utt: bytes, forced_text: str = "") -> None:
        nonlocal active_responder, turn_gen
        turn_gen += 1
        my_gen = turn_gen
        if active_responder is not None and not active_responder.done():
            active_responder.cancel()
        task = asyncio.create_task(_run_turn(raw_utt, forced_text=forced_text, gen=my_gen))
        active_responder = task
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)

    async def _classify_overlap(overlap_raw: bytes) -> None:
        stt_key = getattr(pipeline, "_stt_api_key", "")
        if not stt_key or len(overlap_raw) < 2800:
            return
        try:
            from outsides.face.brain import transcribe_audio_openai

            t_stt = time.monotonic()
            overlap_text = await transcribe_audio_openai(
                mulaw_to_wav(overlap_raw),
                mime_type="audio/wav",
                api_key=stt_key,
                language=lang_tracker.current or None,
                transport=getattr(pipeline, "_stt_transport", None),
            )
            stt_ms = (time.monotonic() - t_stt) * 1000.0
            decision = await overlap_gate.evaluate(
                overlap_raw,
                overlap_text=overlap_text,
                assistant_text=current_assistant_text,
            )
            detail = decision.to_detail()
            gate_ms = float(detail["timings_ms"].get("total_ms") or 0.0)
            detail["timings_ms"]["stt_ms"] = round(stt_ms, 1)
            detail["timings_ms"]["gate_ms"] = round(gate_ms, 1)
            detail["timings_ms"]["total_ms"] = round(stt_ms + gate_ms, 1)
            _log_ev("overlap_detected", detail)
            if decision.action == "shush":
                await _cancel_responder(send_clear=True)
                utterance.clear()
            elif decision.action == "interrupt":
                await _cancel_responder(send_clear=True)
                utterance.clear()
                _spawn_responder(b"", forced_text=overlap_text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("twilio overlap classify failed (%s): %s", type(exc).__name__, exc)

    mark_seq = 0
    pending_marks: set[str] = set()
    from outsides.face.db import FaceDB
    from outsides.face.overlap_gate import build_default_overlap_gate
    from outsides.face.speaker import CallSpeakerTracker
    _mem_dir = os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory")
    speaker_tracker = CallSpeakerTracker(memory_dir=_mem_dir)
    active_face_db = face_db if face_db is not None else FaceDB(memory_dir=_mem_dir)
    overlap_gate = build_default_overlap_gate(
        api_key=getattr(pipeline, "_stt_api_key", None) or None,
        speech_rms_threshold=speech_rms_threshold,
    )

    def _log_ev(event_type: str, detail: dict[str, Any] | None = None) -> None:
        sid = str(call_metadata.get("CallSid") or "")
        if not sid:
            return
        if getattr(active_face_db, "_pg_pool", None) is not None and hasattr(active_face_db, "async_log_call_event"):
            t = asyncio.create_task(active_face_db.async_log_call_event(call_sid=sid, event_type=event_type, detail=detail))
            bg_tasks.add(t)
            t.add_done_callback(bg_tasks.discard)
        else:
            active_face_db.log_call_event(call_sid=sid, event_type=event_type, detail=detail)
    silence_chunks_to_flush = voice_cfg["silence_chunks_to_flush"]
    max_utterance_bytes = 8000 * voice_cfg["max_utterance_seconds"]
    session_info = (
        await pipeline.start_session(output_format="ulaw_8000")
        if is_elevenlabs
        else await pipeline.start_session()
    )
    try:
        while True:
            msg = await websocket.receive_json()
            ev = msg.get("event")
            if ev == "connected":
                await websocket.send_json({"event": "session", **session_info})
            elif ev == "start":
                start_obj = msg.get("start") or {}
                stream_sid = start_obj.get("streamSid")
                custom = start_obj.get("customParameters")
                if isinstance(custom, Mapping):
                    call_metadata = extract_call_metadata(custom)
                from outsides.face.blocked import BlockedNumbersStore
                from outsides.face.predictor import predict_call_arrival
                memory_dir = os.environ.get("ZAUM_FACE_MEMORY_DIR", "/data/face_memory")
                blocked_store = BlockedNumbersStore(memory_dir)
                effective_from = call_metadata.get("From") or caller_number or ""
                if effective_from and blocked_store.is_blocked(effective_from):
                    log.info("twilio call rejected (blocked number): %s", effective_from)
                    await websocket.close(code=1000)
                    return
                from outsides.face.trusted_callers import load_owner_numbers
                owner_nums = load_owner_numbers(memory_dir)
                arrival_pred = predict_call_arrival(
                    call_metadata or {"From": effective_from},
                    owner_numbers=owner_nums,
                    memory_dir=memory_dir,
                )
                if str(call_metadata.get("Direction") or "").strip().lower() == "outbound-api":
                    pred_dict = arrival_pred.to_dict() if hasattr(arrival_pred, "to_dict") else dict(arrival_pred)
                    pred_dict["predicted_caller_tier"] = "known_contact"
                    pred_dict["auth_verified"] = False
                    arrival_pred_override: dict[str, Any] | None = pred_dict
                else:
                    arrival_pred_override = None
                _brain = getattr(pipeline, "brain", None)
                if _brain is not None:
                    _brain.last_arrival_context = dict(call_metadata or {"From": effective_from})
                if require_doorman:
                    from outsides.face.doorman import (
                        DoormanDirectory,
                        build_doorman_context,
                        classify_caller,
                        load_face_doorman_config,
                    )
                    doorman_cfg = load_face_doorman_config()
                    ident = classify_caller(effective_from, DoormanDirectory())
                    ctx = build_doorman_context(ident, doorman_cfg)
                    await websocket.send_json({
                        "event": "session",
                        "auth_tier": ctx["auth_tier"],
                        "greeting": ctx["greeting"],
                        "call_metadata": call_metadata,
                        "prediction": arrival_pred.to_dict(),
                    })
                    await websocket.close(code=1000)
                    return
                # Situation-aware model-driven pickup greeting (never canned when brain is attached).
                brain = getattr(pipeline, "brain", None)
                pickup_audio_b64 = session_info.get("audio_b64")
                if brain is not None and hasattr(brain, "compose_pickup_greeting"):
                    line = (
                        await brain.compose_pickup_greeting(
                            arrival_prediction=arrival_pred_override if arrival_pred_override is not None else arrival_pred.to_dict(),
                            call_metadata=call_metadata,
                        )
                    ).strip()
                    if line.upper() == "[BLOCK]":
                        if effective_from:
                            blocked_store.block(effective_from, reason="model_pickup_block")
                        await websocket.close(code=1000)
                        return
                    if line.upper() == "[HANGUP]":
                        await websocket.close(code=1000)
                        return
                    if is_elevenlabs and hasattr(pipeline, "synthesize"):
                        current_assistant_text = line
                        pickup_audio_b64, _ = await pipeline.synthesize(line, output_format="ulaw_8000")
                        wtask = asyncio.create_task(warm_presence_cues(pipeline))
                        bg_tasks.add(wtask)
                        wtask.add_done_callback(bg_tasks.discard)
                if pickup_audio_b64:
                    await websocket.send_json({
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": pickup_audio_b64},
                    })
                    playing_until = time.monotonic() + (len(base64.b64decode(pickup_audio_b64)) / 8000.0)
            elif ev == "media":
                payload = (msg.get("media") or {}).get("payload", "")
                raw = base64.b64decode(payload) if payload else b""
                if not raw:
                    continue
                pcm_chunk = audioop.ulaw2lin(raw, 2)
                rms = audioop.rms(pcm_chunk, 2)
                is_playing = bool(pending_marks) or time.monotonic() < playing_until
                if is_playing:
                    if rms >= barge_in_rms_threshold:
                        barge_in_streak += 1
                        barge_in_silence = 0
                        if barge_in_streak >= barge_in_chunks_needed:
                            barge_in_active = True
                        if barge_in_active:
                            barge_in_buf.extend(raw)
                    elif barge_in_active:
                        barge_in_silence += 1
                        barge_in_buf.extend(raw)
                    else:
                        barge_in_streak = 0
                    # Classify overlapping burst asynchronously so the reader loop NEVER blocks/stacks.
                    if barge_in_active and (barge_in_silence >= 15 or len(barge_in_buf) >= 9600):
                        overlap_raw = bytes(barge_in_buf)
                        barge_in_buf.clear()
                        barge_in_active = False
                        barge_in_streak = 0
                        barge_in_silence = 0
                        ctask = asyncio.create_task(_classify_overlap(overlap_raw))
                        bg_tasks.add(ctask)
                        ctask.add_done_callback(bg_tasks.discard)
                else:
                    barge_in_streak = 0
                    barge_in_active = False
                    barge_in_silence = 0
                    barge_in_buf.clear()
                # Gate incoming STT capture while audio is actively playing so speaker tail echo
                # is never transcribed as a phantom user turn.
                if not is_playing and rms >= speech_rms_threshold:
                    if not speech_started:
                        # Caller resumed speaking while a prior decision/cue/draft was still pending:
                        # invalidate and cancel the stale responder immediately (#159).
                        if active_responder is not None and not active_responder.done():
                            turn_gen += 1
                            active_responder.cancel()
                            active_responder = None
                        _log_ev("speech_start")
                    speech_started = True
                    silence_chunks = 0
                    utterance.extend(raw)
                elif not is_playing and speech_started:
                    silence_chunks += 1
                    utterance.extend(raw)
                if speech_started and (silence_chunks >= silence_chunks_to_flush or len(utterance) >= max_utterance_bytes):
                    raw_utt = bytes(utterance)
                    utterance.clear()
                    speech_started = False
                    silence_chunks = 0
                    _log_ev("speech_end", {"bytes": len(raw_utt)})
                    # Drop sub-0.35s noise bursts or mostly-silent hiss before spending Whisper STT budget.
                    if len(raw_utt) < 2800 or not has_enough_speech(raw_utt, rms_threshold=speech_rms_threshold):
                        continue
                    _spawn_responder(raw_utt)
            elif ev == "mark":
                mark_name = str((msg.get("mark") or {}).get("name") or "")
                pending_marks.discard(mark_name)
                if not pending_marks:
                    playing_until = 0.0
            elif ev == "barge_in":
                await _cancel_responder(send_clear=True)
            elif ev == "stop":
                break
    except WebSocketDisconnect:
        pass
    finally:
        for task in list(bg_tasks):
            task.cancel()
        if bg_tasks:
            await asyncio.gather(*bg_tasks, return_exceptions=True)


async def send_sms(
    client: ZaumOutsideClient,
    *,
    request_event_id: str,
    to: str,
    body: str,
    credential_name: str = "twilio",
    operation: str | None = None,
    transport_send: Callable[[dict[str, Any], str, str], Awaitable[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Custody-backed and exact-action-gated outbound SMS sender."""
    rel = await client.release_credential(credential_name)
    cred_ref = {"name": credential_name, "version": rel["version"]}
    gate = await client.request_action(
        request_event_id=request_event_id,
        action="twilio.send_sms",
        arguments={"to": to, "body": body},
        credential=cred_ref,
        operation=operation,
    )
    if gate["decision"] != "allow":
        return {"status": gate["decision"], "request_id": gate["request_id"], "action": "twilio.send_sms"}

    if transport_send is None:
        raise RuntimeError("No SMS transport sender configured")
    outcome = await transport_send(rel["value"], to, body)
    receipt = await client.report_action(
        request_id=gate["request_id"],
        action="twilio.send_sms",
        occurred_at=datetime.now(timezone.utc).isoformat(),
        credential=cred_ref,
        outcome=outcome,
    )
    return {"status": "executed", "request_id": gate["request_id"], "outcome": outcome, "receipt": receipt}


async def place_outbound_call(
    *,
    to: str,
    purpose: str = "",
    recipient_name: str = "",
    stream_url: str | None = None,
    transport: Any = None,
) -> dict[str, Any]:
    """Place a real outbound Twilio call that streams to ZAUM Face as a non-owner contact."""
    import httpx
    from .blocked import normalize_phone

    digits = normalize_phone(to)
    if not digits:
        return {"ok": False, "error": "invalid_phone_number"}
    if len(digits) == 10:
        norm_to = f"+1{digits}"
    elif len(digits) == 11 and digits.startswith("1"):
        norm_to = f"+{digits}"
    else:
        norm_to = f"+{digits}"
    sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    from_num = os.environ.get("TWILIO_PHONE_NUMBER", "").strip()
    if not (sid and token and from_num):
        return {"ok": False, "error": "twilio_not_configured"}

    resolved_stream = (stream_url or os.environ.get("ZAUM_TWILIO_STREAM_URL") or "").strip()
    if not resolved_stream:
        domain = os.environ.get("ZAUM_DOMAIN", "").strip()
        if domain:
            resolved_stream = f"wss://{domain}/twilio/media-stream"
        else:
            return {"ok": False, "error": "missing_stream_url"}

    twiml = build_voice_twiml(
        resolved_stream,
        greeting=None,
        stream_params={
            "From": norm_to,
            "Direction": "outbound-api",
            "recipient_name": (recipient_name or "").strip(),
            "purpose": (purpose or "").strip(),
        },
    )
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"
    data = {
        "To": norm_to,
        "From": from_num,
        "Twiml": twiml,
    }
    async with httpx.AsyncClient(transport=transport, timeout=15.0) as http:
        resp = await http.post(url, data=data, auth=(sid, token))
    if resp.status_code >= 400:
        return {"ok": False, "error": f"twilio_{resp.status_code}", "detail": resp.text}
    payload = resp.json()
    return {
        "ok": True,
        "to": norm_to,
        "recipient_name": (recipient_name or "").strip(),
        "call_sid": payload.get("sid"),
        "status": payload.get("status"),
    }
