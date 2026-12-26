"""End-to-end simulated voice conversation tests (turn-taking, barge-in, latency, traces)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from outsides.face import ElevenLabsVoicePipeline, PersonalFaceBrain, create_face_app
from scripts.voice_e2e_sim import DEFAULT_SCENARIO, run_sync_simulation


def test_simulated_voice_e2e_conversation_and_latency(tmp_path: Path):
    """Replays a full multi-turn spoken session over /ws/voice?mode=contextual and checks all invariants."""
    llm_calls = 0

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        nonlocal llm_calls
        llm_calls += 1
        body = json.loads(request.content.decode("utf-8"))
        raw_sys = body["system"]
        sys_text = raw_sys if isinstance(raw_sys, str) else "\n".join(b.get("text", "") for b in raw_sys if isinstance(b, dict))
        assert "Matrix bio" in sys_text
        assert "Memory primitives:" in sys_text
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": f"Got it, turn {llm_calls} came through clearly."}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 420, "output_tokens": 12},
            },
        )

    def elevenlabs_handler(request: httpx.Request) -> httpx.Response:
        assert "eleven_flash_v2_5" in request.content.decode("utf-8")
        return httpx.Response(200, content=b"ID3-FLASH-MP3", headers={"content-type": "audio/mpeg"})

    brain = PersonalFaceBrain(
        memory_dir=tmp_path / "sim_mem",
        anthropic_api_key="sk-ant-test",
        transport=httpx.MockTransport(anthropic_handler),
    )
    pipe = ElevenLabsVoicePipeline(
        api_key="el-test",
        transport=httpx.MockTransport(elevenlabs_handler),
        brain=brain,
    )
    app = create_face_app(pipeline=pipe)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/voice?mode=contextual&visitor_id=sim_ci_01") as ws:
            report = run_sync_simulation(ws, target="test-client", scenario=DEFAULT_SCENARIO)

    assert report.passed, report.summary_table()
    assert report.opening_text
    assert report.opening_audio_bytes > 0
    # Wait and ignore turns must NOT invoke the LLM
    reply_turns = [t for t in report.turns if t.actual_type == "reply"]
    assert len(reply_turns) == 3
    assert all(not t.has_markdown_or_code for t in reply_turns)
    # Isolated visitor traces must be recorded without polluting owner memory
    assert brain.turns == []
    traces_file = tmp_path / "sim_mem" / "visitors" / "sim_ci_01" / "traces.jsonl"
    assert traces_file.is_file()
    trace_lines = [json.loads(line) for line in traces_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(trace_lines) >= 3
