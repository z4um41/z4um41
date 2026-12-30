"""Unit tests for the post-call FaceDB telemetry analyzer."""
from __future__ import annotations

from pathlib import Path

from outsides.face.db import FaceDB
from scripts.analyze_call import analyze_call_from_db, format_report


def test_analyze_call_computes_latency_overlaps_and_anomalies(tmp_path: Path):
    db = FaceDB(memory_dir=tmp_path)
    db.log_call(
        call_sid="CA_AN_1",
        direction="inbound",
        from_norm="+15551112222",
        stir_verstat="TN-Validation-Passed-A",
        decision="accept",
    )
    db.log_call_event(call_sid="CA_AN_1", event_type="speech_start", ts_ms=1000)
    db.log_call_event(call_sid="CA_AN_1", event_type="speech_end", ts_ms=2000)
    db.log_call_event(call_sid="CA_AN_1", event_type="tts_first_byte", ts_ms=3200)  # 1200ms
    db.log_call_event(call_sid="CA_AN_1", event_type="overlap_detected", ts_ms=3800, detail={"action": "ignore"})
    db.log_call_event(call_sid="CA_AN_1", event_type="overlap_detected", ts_ms=4200, detail={"action": "shush"})
    db.log_call_event(call_sid="CA_AN_1", event_type="barge_in_clear", ts_ms=4210)
    db.log_call_event(call_sid="CA_AN_1", event_type="speech_end", ts_ms=5000)
    db.log_call_event(call_sid="CA_AN_1", event_type="tts_first_byte", ts_ms=8100)  # 3100ms anomaly

    report = analyze_call_from_db(tmp_path / "face.db")
    assert report["ok"] is True
    assert report["call_sid"] == "CA_AN_1"
    assert report["turn_latency_ms"]["samples"] == [1200, 3100]
    assert report["turn_latency_ms"]["max"] == 3100
    assert report["overlaps"] == {"ignore": 1, "shush": 1, "interrupt": 0}
    assert report["barge_in_clears"] == 1
    assert len(report["anomalies"]) == 1

    rendered = format_report(report)
    assert "CA_AN_1" in rendered
    assert "shush=1" in rendered


def test_analyze_call_flags_ambiguous_interleaved_turn_and_sums_overlap_total(tmp_path: Path):
    """Exact #160 synthetic checks: reject pre-speech decision pairing & include stt_ms in overlap total."""
    db = FaceDB(memory_dir=tmp_path)
    db.log_call(call_sid="CA_160", direction="inbound", from_norm="+15551112222", decision="accept")
    db.log_call_event(call_sid="CA_160", event_type="speech_end", ts_ms=1000)
    db.log_call_event(call_sid="CA_160", event_type="speech_end", ts_ms=1400)
    # Decision ended at 1500ms after 310ms runtime -> started at 1190ms (before speech_end at 1400ms).
    db.log_call_event(call_sid="CA_160", event_type="turn_end_check", ts_ms=1500, detail={"turn_end_ms": 310.0})
    db.log_call_event(call_sid="CA_160", event_type="tts_first_byte", ts_ms=1530)
    # Legacy overlap record where total_ms omitted stt_ms (1100ms STT + 800ms classify = 1900ms).
    db.log_call_event(
        call_sid="CA_160",
        event_type="overlap_detected",
        ts_ms=2500,
        detail={"action": "interrupt", "timings_ms": {"stt_ms": 1100.0, "semantic_ms": 800.0, "total_ms": 800.0}},
    )

    report = analyze_call_from_db(tmp_path / "face.db", call_sid="CA_160")
    assert report["turn_latency_ms"]["samples"] == []
    assert report["ambiguous_pairings"] == 1
    assert report["overlap_gate"]["total_ms_p50"] == 1900
