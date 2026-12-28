"""Tests for local_tts pipeline, scripts/setup.py wizard, and Face <-> ComputerDaemon wiring."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import struct
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from outsides.computer import ComputerDaemon
from outsides.face.brain import PersonalFaceBrain
from outsides.face.local_tts import LocalTTSVoicePipeline, wav_to_ulaw8k
from outsides.face.pipeline import VALID_PIPELINES, create_pipeline
from outsides.face.tools import verify_passphrase_hash
from scripts.setup import run_setup


def _make_wav_bytes(framerate: int = 22050, samples: int = 2205) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(framerate)
        wf.writeframes(
            b"".join(struct.pack("<h", 1200 if (i // 20) % 2 == 0 else -1200) for i in range(samples))
        )
    return buf.getvalue()


def test_local_tts_listed_and_requires_url(monkeypatch: pytest.MonkeyPatch):
    assert "local_tts" in VALID_PIPELINES
    monkeypatch.delenv("LOCAL_TTS_URL", raising=False)
    with pytest.raises(ValueError, match="LOCAL_TTS_URL"):
        LocalTTSVoicePipeline()


def test_local_tts_create_and_synthesize_ulaw_and_wav(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LOCAL_TTS_URL", "http://piper.local:5000/synthesize")
    p = create_pipeline("local_tts")
    assert isinstance(p, LocalTTSVoicePipeline)

    wav_bytes = _make_wav_bytes(framerate=16000, samples=1600)  # 0.1s -> ~800 ulaw bytes
    ulaw = wav_to_ulaw8k(wav_bytes)
    assert 790 <= len(ulaw) <= 810

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://piper.local:5000/synthesize"
        return httpx.Response(200, content=wav_bytes)

    pipe = LocalTTSVoicePipeline(
        tts_url="http://piper.local:5000/synthesize",
        transport=httpx.MockTransport(handler),
    )
    ulaw_b64, ulaw_mime = asyncio.run(pipe.synthesize("Hello locally.", output_format="ulaw_8000"))
    assert ulaw_mime == "audio/mulaw"
    assert 790 <= len(base64.b64decode(ulaw_b64)) <= 810

    wav_b64, wav_mime = asyncio.run(pipe.synthesize("Hello locally.", output_format="wav"))
    assert wav_mime == "audio/wav"
    assert base64.b64decode(wav_b64) == wav_bytes


def test_setup_wizard_writes_env_and_salted_passphrase_only(tmp_path: Path):
    env_path = tmp_path / ".env"
    mem_dir = tmp_path / "face_memory"
    res = run_setup(
        env_path=env_path,
        memory_dir=mem_dir,
        defaults={
            "provider": "openai",
            "llm_key": "sk-test-123",
            "llm_model": "gpt-4.1-mini",
            "voice_pipeline": "local_tts",
            "local_tts_url": "http://piper:5000/synthesize",
            "owner_phone": "+15550001111",
            "domain": "zaum.example.org",
            "phrase": "Silver Lantern",
        },
    )
    assert res["voice_pipeline"] == "local_tts"
    env_text = env_path.read_text(encoding="utf-8")
    assert "ZAUM_VOICE_PIPELINE=local_tts" in env_text
    assert "LOCAL_TTS_URL=http://piper:5000/synthesize" in env_text
    assert "Silver Lantern" not in env_text

    pp_raw = (mem_dir / "passphrase.json").read_text(encoding="utf-8")
    assert "Silver Lantern" not in pp_raw
    pp = json.loads(pp_raw)
    assert verify_passphrase_hash("silver lantern", salt=pp["salt"], expected_digest=pp["digest"]) is True
    assert verify_passphrase_hash("wrong phrase", salt=pp["salt"], expected_digest=pp["digest"]) is False


class _StubDriver:
    def system_info(self) -> dict[str, Any]:
        return {"os": "Darwin", "release": "24.0", "hostname": "owner-mac"}

    def active_window(self) -> str:
        return "VS Code"

    def list_windows(self) -> list[str]:
        return ["VS Code"]

    def screenshot(self) -> tuple[str, str]:
        return "/tmp/s.png", "ab" * 32

    def run_shell(self, command: str, *, timeout_s: int = 30) -> dict[str, Any]:
        return {"returncode": 0, "stdout": "done", "stderr": ""}

    def click(self, x: int, y: int) -> None:
        pass

    def type_text(self, text: str) -> None:
        pass

    def press_key(self, key: str) -> None:
        pass


def test_face_dispatches_computer_action_only_when_owner_verified(tmp_path: Path):
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_comp_1",
                                        "type": "function",
                                        "function": {
                                            "name": "computer_action",
                                            "arguments": json.dumps({"action": "active_window"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "VS Code is open."}}]},
        )

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(handler),
    )
    daemon = ComputerDaemon(data_dir=tmp_path / "computer", driver=_StubDriver())
    brain.attach_computer_daemon(daemon)

    # Unauthenticated: checklist shows [ ] and zero schemas exposed.
    assert "- [ ] computer_action(" in brain._build_system_prompt([], auth_level="unknown")
    assert brain._openai_tool_schemas(is_owner=False) == []

    # Owner verified: checklist shows [x] and tool call executes through daemon.
    assert "- [x] computer_action(" in brain._build_system_prompt([], auth_level="owner_verified")
    reply = asyncio.run(brain.respond("What window is open?"))
    assert reply.text == "VS Code is open."
    assert any("computer_action(active_window)" in n for n in brain.turns[-1].tool_notes)
    assert (tmp_path / "computer" / "computer_alibi.jsonl").is_file()
