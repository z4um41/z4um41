"""Tests for the modular, model-driven OverlapGate (prosody + semantic signals)."""
from __future__ import annotations

import asyncio
import audioop
import json

import httpx

from outsides.face.overlap_gate import (
    AcousticSignal,
    OpenAICompatOverlapClassifier,
    OverlapGate,
    SemanticSignal,
    build_default_overlap_gate,
    extract_acoustic_signal,
)


def _tone_ulaw(amplitude: int = 2000, frames: int = 20) -> bytes:
    """Generate deterministic 8kHz μ-law audio frames for acoustic signal tests."""
    import math
    import struct

    samples = [int(amplitude * math.sin(2.0 * math.pi * 440.0 * i / 8000.0)) for i in range(160 * frames)]
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    return audioop.lin2ulaw(pcm, 2)


class _StubProsody:
    def __init__(self, label: str, confidence: float) -> None:
        self.label = label
        self.confidence = confidence

    async def analyze(self, raw_ulaw: bytes, *, acoustic: AcousticSignal) -> AcousticSignal:
        return AcousticSignal(
            duration_ms=acoustic.duration_ms,
            avg_rms=acoustic.avg_rms,
            peak_rms=acoustic.peak_rms,
            speech_ratio=acoustic.speech_ratio,
            rms_spike_ratio=acoustic.rms_spike_ratio,
            prosody_label=self.label,
            prosody_confidence=self.confidence,
            prosody_source="stub_audio_model",
        )


class _StubSemantic:
    def __init__(self, action: str, confidence: float = 0.9, reason: str = "stub") -> None:
        self.action = action
        self.confidence = confidence
        self.reason = reason
        self.seen: list[dict] = []

    async def classify(self, *, overlap_text: str, assistant_text: str, acoustic: AcousticSignal) -> SemanticSignal:
        self.seen.append({"overlap_text": overlap_text, "assistant_text": assistant_text, "acoustic": acoustic})
        return SemanticSignal(
            action=self.action,  # type: ignore[arg-type]
            confidence=self.confidence,
            reason=self.reason,
            source="stub_llm",
        )


def test_extract_acoustic_signal_metrics():
    sig = extract_acoustic_signal(_tone_ulaw(amplitude=2000, frames=25), speech_rms_threshold=400)
    assert sig.duration_ms == 500
    assert sig.avg_rms > 1000
    assert sig.peak_rms >= sig.avg_rms
    assert sig.speech_ratio == 1.0
    assert sig.prosody_source == "local_rms"


def test_prosody_urgent_shush_short_circuits_without_transcript():
    sem = _StubSemantic("interrupt")
    gate = OverlapGate(semantic=sem, prosody=_StubProsody("distress", 0.92))
    dec = asyncio.run(gate.evaluate(_tone_ulaw(), overlap_text="", assistant_text="Let me explain..."))
    assert dec.action == "shush"
    assert dec.winning_signal == "prosody"
    assert sem.seen == []
    detail = dec.to_detail()
    assert detail["action"] == "shush"
    assert detail["is_backchannel"] is False
    assert detail["acoustic"]["prosody_label"] == "distress"
    assert set(detail["timings_ms"]) == {"prosody_ms", "semantic_ms", "total_ms"}
    assert detail["timings_ms"]["total_ms"] >= 0.0


def test_semantic_classifier_receives_context_and_non_english_text():
    sem = _StubSemantic("shush", confidence=0.88, reason="caller asked to pause in Spanish")
    gate = OverlapGate(semantic=sem)
    dec = asyncio.run(
        gate.evaluate(
            _tone_ulaw(),
            overlap_text="espera un segundo",
            assistant_text="Should I book the flight for Tuesday?",
        )
    )
    assert dec.action == "shush"
    assert dec.winning_signal == "semantic"
    assert sem.seen[0]["overlap_text"] == "espera un segundo"
    assert "Tuesday" in sem.seen[0]["assistant_text"]


def test_openai_compat_classifier_is_model_and_url_configurable():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "action": "ignore",
                            "confidence": 0.94,
                            "reason": "passive affirmation",
                        })
                    }
                }]
            },
        )

    clf = OpenAICompatOverlapClassifier(
        api_key="sk-test-fake-key",  # hygiene: synthetic unit test key
        model="custom-small-model",
        base_url="https://example.invalid/v1/chat/completions",
        transport=httpx.MockTransport(handler),
    )
    sig = asyncio.run(
        clf.classify(
            overlap_text="mm-hmm",
            assistant_text="I'm walking through the steps.",
            acoustic=extract_acoustic_signal(_tone_ulaw(frames=15)),
        )
    )
    assert sig.action == "ignore"
    assert sig.source == "openai_compat:custom-small-model"
    assert captured["url"] == "https://example.invalid/v1/chat/completions"
    assert captured["body"]["model"] == "custom-small-model"
    assert captured["body"]["response_format"] == {"type": "json_object"}


def test_semantic_error_falls_back_safely_to_ignore():
    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream unavailable")

    gate = build_default_overlap_gate(
        api_key="sk-test-fake-key",  # hygiene: synthetic unit test key
        transport=httpx.MockTransport(failing_handler),
    )
    dec = asyncio.run(gate.evaluate(_tone_ulaw(), overlap_text="hey wait", assistant_text="talking"))
    assert dec.action == "ignore"
    assert dec.winning_signal == "fallback"
    assert dec.reason.startswith("semantic_error:")


def test_turn_end_check_holds_incomplete_fragments_and_releases_complete():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        payload = json.loads(body["messages"][1]["content"])
        txt = payload["caller_transcript_so_far"]
        if txt in ("Um...", "In my"):
            res = {"status": "incomplete", "confidence": 0.93, "reason": "mid-thought"}
        else:
            res = {"status": "complete", "confidence": 0.96, "reason": "full question"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(res)}}]})

    gate = build_default_overlap_gate(
        api_key="sk-test-fake-key",  # hygiene: synthetic unit test key
        transport=httpx.MockTransport(handler),
    )
    te_inc = asyncio.run(gate.evaluate_turn_end(caller_text="In my", assistant_text="Where are they?", silence_ms=1000))
    assert te_inc.status == "incomplete"
    assert te_inc.to_detail()["status"] == "incomplete"
    assert te_inc.turn_end_ms >= 0.0

    te_done = asyncio.run(
        gate.evaluate_turn_end(caller_text="Can you import my iPhone contacts?", assistant_text="", silence_ms=1000)
    )
    assert te_done.status == "complete"
