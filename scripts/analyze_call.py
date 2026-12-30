"""Post-call performance analyzer reading exact millisecond telemetry from FaceDB."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def analyze_call_from_db(db_path: Path, *, call_sid: str | None = None) -> dict[str, Any]:
    """Build a structured timing, barge-in, and anomaly report for one call in face.db."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        if call_sid:
            log_row = conn.execute("SELECT * FROM call_logs WHERE call_sid = ?", (call_sid,)).fetchone()
        else:
            log_row = conn.execute("SELECT * FROM call_logs ORDER BY created_at DESC LIMIT 1").fetchone()
        if log_row is None:
            return {"ok": False, "error": "no_calls_found"}
        sid = str(log_row["call_sid"])
        rows = conn.execute(
            "SELECT event_type, ts_ms, detail_json FROM call_events WHERE call_sid = ? ORDER BY ts_ms ASC, event_id ASC",
            (sid,),
        ).fetchall()
    finally:
        conn.close()

    events = [
        {"event_type": str(r["event_type"]), "ts_ms": int(r["ts_ms"]), "detail": json.loads(r["detail_json"] or "{}")}
        for r in rows
    ]
    t0 = events[0]["ts_ms"] if events else 0

    latencies_ms: list[int] = []
    decision_to_audio_ms: list[int] = []
    unmatched_events = 0
    ambiguous_pairings = 0
    last_user_end_ms: int | None = None
    last_user_end_by_gen: dict[int, int] = {}
    last_decision_ms: int | None = None
    last_decision_gen: int | None = None
    last_decision_start_ms: int | None = None
    overlaps = {"ignore": 0, "shush": 0, "interrupt": 0}
    overlap_signals = {"prosody": 0, "semantic": 0, "fallback": 0}
    overlap_stt_ms: list[int] = []
    overlap_semantic_ms: list[int] = []
    overlap_gate_ms: list[int] = []
    overlap_total_ms: list[int] = []
    semantic_sources: dict[str, int] = {}
    barge_in_clears = 0
    presence_cues = 0
    anomalies: list[str] = []
    timeline: list[str] = []

    for ev in events:
        etype = ev["event_type"]
        ts = ev["ts_ms"]
        detail = ev["detail"]
        dt_s = (ts - t0) / 1000.0
        gen = detail.get("gen") if isinstance(detail.get("gen"), int) else None
        timeline.append(f"+{dt_s:6.2f}s  {etype:18s} {json.dumps(detail, sort_keys=True)}")

        if etype == "speech_end":
            last_user_end_ms = ts
            if gen is not None:
                last_user_end_by_gen[gen] = ts
        elif etype == "barge_in_clear":
            barge_in_clears += 1
            last_user_end_ms = ts
            if gen is not None:
                last_user_end_by_gen[gen] = ts
        elif etype == "turn_end_check":
            dur = float(detail.get("turn_end_ms") or 0.0)
            last_decision_ms = ts
            last_decision_gen = gen
            last_decision_start_ms = int(round(ts - dur)) if dur > 0 else ts
        elif etype == "presence_cue":
            presence_cues += 1
        elif etype == "overlap_detected":
            action = str(detail.get("action") or ("ignore" if detail.get("is_backchannel") else "interrupt"))
            overlaps[action] = overlaps.get(action, 0) + 1
            win = str(detail.get("winning_signal") or "").strip()
            if win:
                overlap_signals[win] = overlap_signals.get(win, 0) + 1
            timings = detail.get("timings_ms")
            if isinstance(timings, dict):
                stt_v = timings.get("stt_ms")
                sem_v = timings.get("semantic_ms")
                gate_v = timings.get("gate_ms")
                tot_v = timings.get("total_ms")
                if stt_v is not None:
                    overlap_stt_ms.append(int(round(float(stt_v))))
                if sem_v is not None:
                    overlap_semantic_ms.append(int(round(float(sem_v))))
                if gate_v is not None:
                    overlap_gate_ms.append(int(round(float(gate_v))))
                if tot_v is not None:
                    # Handle legacy records where total_ms omitted stt_ms (#160).
                    tot_num = float(tot_v)
                    if gate_v is None and stt_v is not None and sem_v is not None and tot_num < float(stt_v):
                        tot_num = float(stt_v) + tot_num
                    overlap_total_ms.append(int(round(tot_num)))
            sem = detail.get("semantic")
            if isinstance(sem, dict) and sem.get("source"):
                src = str(sem["source"])
                semantic_sources[src] = semantic_sources.get(src, 0) + 1
        elif etype == "tts_first_byte":
            anchor_ms: int | None = None
            if gen is not None and gen in last_user_end_by_gen:
                anchor_ms = last_user_end_by_gen.pop(gen)
            elif gen is not None:
                unmatched_events += 1
            elif last_user_end_ms is not None:
                # Guard against pairing a decision that began BEFORE a newer speech_end (#160).
                if (
                    last_decision_ms is not None
                    and last_decision_start_ms is not None
                    and last_decision_start_ms < last_user_end_ms
                    and last_decision_ms >= last_user_end_ms
                ):
                    ambiguous_pairings += 1
                    anomalies.append(
                        f"+{dt_s:.2f}s ambiguous pairing skipped: decision started at "
                        f"{last_decision_start_ms}ms before speech_end {last_user_end_ms}ms"
                    )
                else:
                    anchor_ms = last_user_end_ms
                last_user_end_ms = None
            else:
                unmatched_events += 1
            if anchor_ms is not None:
                delta = ts - anchor_ms
                if 0 <= delta <= 30_000:
                    latencies_ms.append(delta)
                    if delta > 2500:
                        anomalies.append(f"+{dt_s:.2f}s high perceived latency: {delta}ms")
            if last_decision_ms is not None and (gen is None or gen == last_decision_gen):
                d_delta = ts - last_decision_ms
                if 0 <= d_delta <= 30_000:
                    decision_to_audio_ms.append(d_delta)
                last_decision_ms = None
                last_decision_gen = None
                last_decision_start_ms = None

    return {
        "ok": True,
        "call_sid": sid,
        "direction": str(log_row["direction"]),
        "stir_verstat": str(log_row["stir_verstat"]),
        "decision": str(log_row["decision"]),
        "event_count": len(events),
        "turn_latency_ms": {
            "samples": latencies_ms,
            "p50": _percentile(latencies_ms, 50),
            "p95": _percentile(latencies_ms, 95),
            "max": max(latencies_ms) if latencies_ms else None,
        },
        "decision_to_audio_ms": {
            "samples": decision_to_audio_ms,
            "p50": _percentile(decision_to_audio_ms, 50),
            "p95": _percentile(decision_to_audio_ms, 95),
        },
        "unmatched_events": unmatched_events,
        "ambiguous_pairings": ambiguous_pairings,
        "overlaps": overlaps,
        "overlap_gate": {
            "winning_signals": overlap_signals,
            "stt_ms_p50": _percentile(overlap_stt_ms, 50),
            "semantic_ms_p50": _percentile(overlap_semantic_ms, 50),
            "gate_ms_p50": _percentile(overlap_gate_ms, 50),
            "total_ms_p50": _percentile(overlap_total_ms, 50),
            "semantic_ms_p95": _percentile(overlap_semantic_ms, 95),
            "semantic_sources": semantic_sources,
        },
        "barge_in_clears": barge_in_clears,
        "presence_cues": presence_cues,
        "anomalies": anomalies,
        "timeline": timeline,
    }


def format_report(report: dict[str, Any]) -> str:
    if not report.get("ok"):
        return f"Call analysis failed: {report.get('error')}"
    lat = report["turn_latency_ms"]
    ov = report["overlaps"]
    og = report.get("overlap_gate") or {}
    ws = og.get("winning_signals") or {}
    lines = [
        f"Call: {report['call_sid']} ({report['direction']}, decision={report['decision']}, stir={report['stir_verstat']})",
        f"Events: {report['event_count']} | Barge-in clears: {report['barge_in_clears']} | Presence cues: {report.get('presence_cues', 0)}",
        f"Overlaps: ignore={ov.get('ignore', 0)} shush={ov.get('shush', 0)} interrupt={ov.get('interrupt', 0)}",
        (
            f"Overlap gate: signals(prosody={ws.get('prosody', 0)}, semantic={ws.get('semantic', 0)}, fallback={ws.get('fallback', 0)}) "
            f"stt_p50={og.get('stt_ms_p50')}ms semantic_p50={og.get('semantic_ms_p50')}ms "
            f"semantic_p95={og.get('semantic_ms_p95')}ms sources={og.get('semantic_sources') or {}}"
        ),
        f"Latency (speech_end/clear -> tts_first_byte): p50={lat['p50']}ms p95={lat['p95']}ms max={lat['max']}ms",
    ]
    if report["anomalies"]:
        lines.append("Anomalies:")
        lines.extend(f"  - {item}" for item in report["anomalies"])
    lines.append("Timeline:")
    lines.extend(report["timeline"])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze exact call timing and barge-in data from face.db")
    parser.add_argument("--db", default="/data/face_memory/face.db", help="Path to face.db")
    parser.add_argument("--call-sid", default=None, help="Specific CallSid (defaults to latest)")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args()

    report = analyze_call_from_db(Path(args.db), call_sid=args.call_sid)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
