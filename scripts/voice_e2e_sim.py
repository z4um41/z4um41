"""Automated E2E Voice Conversation Simulator & Latency Benchmark.

Replays realistic multi-turn spoken transcripts (openings, mid-thought pauses,
barge-in interruptions, repo lookups, memory recall, and blank-slate bio turns)
over ``/ws/voice?mode=contextual`` and measures end-to-end response times,
turn-taking decisions, audio payload sizes, and spoken-style invariants.

Usage (live server, isolated visitor room so owner memory stays clean):
    python -m scripts.voice_e2e_sim --url https://app.zaum.ai --visitor-id sim_bench_01
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from dataclasses import dataclass, field
import json
import re
import time
from typing import Any, Sequence


@dataclass(frozen=True)
class SimTurn:
    """One simulated spoken utterance in a voice E2E scenario."""

    label: str
    text: str
    kind: str = "text"  # "text" | "partial_transcript" | "interrupt"
    silence_ms: int = 1200
    expect_action: str = "reply"  # "reply" | "turn_wait" | "turn_ignore" | "clear"


DEFAULT_SCENARIO: tuple[SimTurn, ...] = (
    SimTurn("mid_thought_pause", "I was thinking about checking my calendar and", kind="partial_transcript", silence_ms=900, expect_action="turn_wait"),
    SimTurn("filler_ignored", "uh hmm", kind="partial_transcript", silence_ms=900, expect_action="turn_ignore"),
    SimTurn("direct_question", "Hey, what can you actually do right now?", kind="partial_transcript", silence_ms=1100, expect_action="reply"),
    SimTurn("barge_in_clear", "", kind="interrupt", expect_action="clear"),
    SimTurn("interrupted_followup", "Wait — just check the README and tell me in plain English what this project is.", kind="text", expect_action="reply"),
    SimTurn("memory_check", "Remember that my favorite coffee is cortado.", kind="text", expect_action="reply"),
)


@dataclass
class TurnMetric:
    label: str
    kind: str
    expected: str
    actual_type: str
    latency_ms: float
    reply_text: str = ""
    audio_bytes: int = 0
    word_count: int = 0
    has_markdown_or_code: bool = False
    ok: bool = True
    note: str = ""


@dataclass
class SimReport:
    target: str
    opening_ms: float = 0.0
    opening_text: str = ""
    opening_audio_bytes: int = 0
    turns: list[TurnMetric] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(t.ok for t in self.turns)

    def summary_table(self) -> str:
        lines = [
            f"Voice E2E Simulation Report — {self.target}",
            f"Opening: {self.opening_ms:.0f} ms | audio={self.opening_audio_bytes} B | text={self.opening_text[:90]!r}",
            "-" * 96,
            f"{'Turn':24s} {'Expected':12s} {'Actual':12s} {'Latency':>9s} {'Words':>6s} {'Audio':>9s} {'OK':>4s}",
            "-" * 96,
        ]
        for t in self.turns:
            lines.append(
                f"{t.label:24s} {t.expected:12s} {t.actual_type:12s} "
                f"{t.latency_ms:7.0f}ms {t.word_count:6d} {t.audio_bytes:8d}B {'PASS' if t.ok else 'FAIL':>4s}"
            )
            if t.reply_text:
                lines.append(f"    -> {t.reply_text[:120]}")
            if t.note:
                lines.append(f"    !  {t.note}")
        lines.append("-" * 96)
        reply_latencies = [t.latency_ms for t in self.turns if t.actual_type == "reply"]
        if reply_latencies:
            avg_ms = sum(reply_latencies) / len(reply_latencies)
            max_ms = max(reply_latencies)
            lines.append(f"Reply latency: avg={avg_ms:.0f} ms | max={max_ms:.0f} ms | turns_ok={sum(t.ok for t in self.turns)}/{len(self.turns)}")
        return "\n".join(lines)


_CODE_OR_MD_RE = re.compile(r"```|`[^`]+`|\*\*[^*]+\*\*|^\s*[-*]\s+", re.MULTILINE)


def _has_spoken_style_violation(text: str) -> bool:
    return bool(_CODE_OR_MD_RE.search(text or ""))


def _decode_audio_len(msg: dict[str, Any]) -> int:
    b64 = msg.get("audio_b64")
    if not b64 or not isinstance(b64, str):
        return 0
    try:
        return len(base64.b64decode(b64))
    except Exception:
        return 0


def run_sync_simulation(
    ws_session: Any,
    *,
    target: str = "in-process",
    scenario: Sequence[SimTurn] = DEFAULT_SCENARIO,
) -> SimReport:
    """Run the simulated multi-turn voice scenario against a Starlette/FastAPI TestClient WebSocket."""
    report = SimReport(target=target)
    ready = ws_session.receive_json()
    assert ready.get("type") == "ready", f"Expected ready frame, got {ready!r}"

    t0 = time.perf_counter()
    ws_session.send_json({"type": "open"})
    opening = ws_session.receive_json()
    report.opening_ms = (time.perf_counter() - t0) * 1000.0
    report.opening_text = str(opening.get("text") or "")
    report.opening_audio_bytes = _decode_audio_len(opening)

    for step in scenario:
        ts = time.perf_counter()
        if step.kind == "interrupt":
            ws_session.send_json({"type": "interrupt"})
        elif step.kind == "partial_transcript":
            ws_session.send_json({"type": "partial_transcript", "text": step.text, "silence_ms": step.silence_ms})
        else:
            ws_session.send_json({"type": "text", "text": step.text})
        resp = ws_session.receive_json()
        elapsed_ms = (time.perf_counter() - ts) * 1000.0
        actual_type = str(resp.get("type") or "")
        reply_text = str(resp.get("text") or "")
        audio_bytes = _decode_audio_len(resp)
        words = len(reply_text.split()) if reply_text else 0
        md_bad = _has_spoken_style_violation(reply_text)
        ok = actual_type == step.expect_action
        note = ""
        if actual_type == "reply" and audio_bytes == 0:
            ok = False
            note = "missing audio_b64"
        report.turns.append(
            TurnMetric(
                label=step.label,
                kind=step.kind,
                expected=step.expect_action,
                actual_type=actual_type,
                latency_ms=elapsed_ms,
                reply_text=reply_text,
                audio_bytes=audio_bytes,
                word_count=words,
                has_markdown_or_code=md_bad,
                ok=ok,
                note=note,
            )
        )
    return report


async def run_live_simulation(
    base_url: str,
    *,
    visitor_id: str = "sim_bench",
    scenario: Sequence[SimTurn] = DEFAULT_SCENARIO,
) -> SimReport:
    """Run the simulated voice conversation against a live HTTPS/WSS server using websockets."""
    import websockets

    ws_base = base_url.rstrip("/")
    if ws_base.startswith("https://"):
        ws_base = "wss://" + ws_base[len("https://"):]
    elif ws_base.startswith("http://"):
        ws_base = "ws://" + ws_base[len("http://"):]
    uri = f"{ws_base}/ws/voice?mode=contextual&visitor_id={visitor_id}"

    report = SimReport(target=uri)
    async with websockets.connect(uri, max_size=16 * 1024 * 1024, open_timeout=15) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        if ready.get("type") != "ready":
            raise RuntimeError(f"Expected ready frame, got {ready!r}")

        t0 = time.perf_counter()
        await ws.send(json.dumps({
            "type": "open",
            "arrival_context": {"device": "e2e-simulator", "language": "en-US"},
        }))
        opening = json.loads(await asyncio.wait_for(ws.recv(), timeout=25))
        report.opening_ms = (time.perf_counter() - t0) * 1000.0
        report.opening_text = str(opening.get("text") or "")
        report.opening_audio_bytes = _decode_audio_len(opening)

        for step in scenario:
            ts = time.perf_counter()
            if step.kind == "interrupt":
                await ws.send(json.dumps({"type": "interrupt"}))
            elif step.kind == "partial_transcript":
                await ws.send(json.dumps({"type": "partial_transcript", "text": step.text, "silence_ms": step.silence_ms}))
            else:
                await ws.send(json.dumps({"type": "text", "text": step.text}))
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
            elapsed_ms = (time.perf_counter() - ts) * 1000.0
            actual_type = str(resp.get("type") or "")
            reply_text = str(resp.get("text") or "")
            audio_bytes = _decode_audio_len(resp)
            words = len(reply_text.split()) if reply_text else 0
            md_bad = _has_spoken_style_violation(reply_text)
            ok = actual_type == step.expect_action
            note = ""
            if actual_type == "reply" and audio_bytes == 0:
                ok = False
                note = "missing audio_b64"
            report.turns.append(
                TurnMetric(
                    label=step.label,
                    kind=step.kind,
                    expected=step.expect_action,
                    actual_type=actual_type,
                    latency_ms=elapsed_ms,
                    reply_text=reply_text,
                    audio_bytes=audio_bytes,
                    word_count=words,
                    has_markdown_or_code=md_bad,
                    ok=ok,
                    note=note,
                )
            )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulated live voice E2E benchmark")
    parser.add_argument("--url", required=True, help="Base URL of Face server (e.g. https://app.example.com)")
    parser.add_argument("--visitor-id", default=f"sim_{int(time.time())}", help="Isolated visitor room ID")
    args = parser.parse_args()
    report = asyncio.run(run_live_simulation(args.url, visitor_id=args.visitor_id))
    print(report.summary_table())
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
