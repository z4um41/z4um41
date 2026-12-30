"""Contract and failure-mode regression tests for ElevenLabs Voice Design (#162)."""
from __future__ import annotations

import asyncio
import json

import httpx

from outsides.face.elevenlabs import ElevenLabsVoicePipeline

_DESC = "A calm, steady, warm conversational voice with crisp articulation."


def _pipeline(tmp_path, handler) -> ElevenLabsVoicePipeline:
    return ElevenLabsVoicePipeline(
        api_key="test-el-key",
        voice_id="v_working",
        memory_dir=tmp_path,
        transport=httpx.MockTransport(handler),
    )


def test_design_voice_uses_published_endpoints_and_requires_created_voice_id(tmp_path):
    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append((request.method, request.url.path, body))
        if request.url.path.endswith("/v1/text-to-voice/design"):
            return httpx.Response(200, json={"previews": [{"generated_voice_id": "gen_tmp_1"}]})
        if request.url.path.endswith("/v1/text-to-voice"):
            return httpx.Response(200, json={})  # Missing voice_id must fail closed.
        return httpx.Response(404)

    pipe = _pipeline(tmp_path, handler)
    res = asyncio.run(pipe.design_voice(voice_description=_DESC, voice_name="Studio"))
    assert res["status"] == "error"
    assert res["step"] == "create"
    assert pipe.voice_id == "v_working"
    assert [p for _, p, _ in seen] == ["/v1/text-to-voice/design", "/v1/text-to-voice"]
    assert seen[1][2]["generated_voice_id"] == "gen_tmp_1"


def test_design_voice_empty_previews_preserves_working_voice(tmp_path):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"previews": []})

    pipe = _pipeline(tmp_path, handler)
    res = asyncio.run(pipe.design_voice(voice_description=_DESC, voice_name="Studio"))
    assert res["status"] == "error"
    assert res["step"] == "design"
    assert pipe.voice_id == "v_working"


def test_design_voice_http_errors_report_step_without_leaking_body(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/text-to-voice/design"):
            return httpx.Response(200, json={"previews": [{"generated_voice_id": "gen_tmp_2"}]})
        return httpx.Response(404, text="SENSITIVE_PROVIDER_BODY_SECRET")

    pipe = _pipeline(tmp_path, handler)
    res = asyncio.run(pipe.design_voice(voice_description=_DESC, voice_name="Studio"))
    assert res["status"] == "error"
    assert res["step"] == "create"
    assert res["http_status"] == 404
    assert "SENSITIVE_PROVIDER_BODY_SECRET" not in res["message"]
    assert pipe.voice_id == "v_working"


def test_design_voice_timeout_preserves_working_voice(tmp_path):
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    pipe = _pipeline(tmp_path, handler)
    res = asyncio.run(pipe.design_voice(voice_description=_DESC, voice_name="Studio"))
    assert res["status"] == "error"
    assert res["step"] == "design"
    assert pipe.voice_id == "v_working"


def test_design_voice_switch_false_does_not_change_active_voice(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/text-to-voice/design"):
            return httpx.Response(200, json={"previews": [{"generated_voice_id": "gen_tmp_3"}]})
        if request.url.path.endswith("/v1/text-to-voice"):
            return httpx.Response(200, json={"voice_id": "v_new_real"})
        return httpx.Response(404)

    pipe = _pipeline(tmp_path, handler)
    res = asyncio.run(pipe.design_voice(voice_description=_DESC, voice_name="Studio", switch_to=False))
    assert res["status"] == "designed"
    assert res["step"] == "created"
    assert res["voice_id"] == "v_new_real"
    assert res["switched"] is False
    assert pipe.voice_id == "v_working"
