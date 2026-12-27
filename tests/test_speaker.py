"""Unit tests for passive speaker recognition and same-line multi-speaker detection."""
from __future__ import annotations

import array
import audioop
import math
from pathlib import Path

from outsides.face.speaker import CallSpeakerTracker, extract_voiceprint


def _synth_voice_mulaw(f0: float, *, duration_s: float = 0.8, sample_rate: int = 8000) -> bytes:
    """Synthesize voiced speech-like harmonic stack encoded as 8kHz mu-law."""
    n = int(duration_s * sample_rate)
    samples = array.array("h")
    for i in range(n):
        t = i / float(sample_rate)
        val = (
            0.55 * math.sin(2.0 * math.pi * f0 * t)
            + 0.30 * math.sin(2.0 * math.pi * 2.0 * f0 * t)
            + 0.15 * math.sin(2.0 * math.pi * 3.0 * f0 * t)
        )
        samples.append(int(max(-32767, min(32767, val * 14000))))
    return audioop.lin2ulaw(samples.tobytes(), 2)


def test_enrolled_speaker_passes_and_different_speaker_fails(tmp_path: Path):
    voice_owner = _synth_voice_mulaw(125.0)
    voice_owner_repeat = _synth_voice_mulaw(128.0)
    voice_other = _synth_voice_mulaw(310.0)

    tracker = CallSpeakerTracker(memory_dir=tmp_path)
    assert tracker.check_utterance(voice_owner).status == "unenrolled"

    vec = extract_voiceprint(voice_owner)
    assert len(vec) == 18
    tracker.store.enroll("owner", vec)

    res_pass = tracker.check_utterance(voice_owner_repeat)
    assert res_pass.status == "match"
    assert res_pass.matched_speaker_id == "owner"

    res_fail = tracker.check_utterance(voice_other)
    assert res_fail.status in ("mismatch", "uncertain")
    assert res_fail.matched_speaker_id != "owner" or res_fail.similarity < res_pass.similarity


def test_detects_same_line_speaker_change_and_return(tmp_path: Path):
    voice_a = _synth_voice_mulaw(130.0)
    voice_b = _synth_voice_mulaw(330.0)

    tracker = CallSpeakerTracker(memory_dir=tmp_path)
    r1 = tracker.check_utterance(voice_a)
    assert r1.cluster_id == "speaker_1"
    assert r1.speaker_changed is False

    r2 = tracker.check_utterance(voice_b)
    assert r2.cluster_id == "speaker_2"
    assert r2.speaker_changed is True

    r3 = tracker.check_utterance(voice_a)
    assert r3.cluster_id == "speaker_1"
    assert r3.speaker_changed is True


def test_progressive_enrollment_merges_samples(tmp_path: Path):
    tracker = CallSpeakerTracker(memory_dir=tmp_path)
    tracker.store.enroll("owner", extract_voiceprint(_synth_voice_mulaw(125.0)))
    entry = tracker.store.enroll("owner", extract_voiceprint(_synth_voice_mulaw(130.0)))
    assert entry["samples"] == 2
