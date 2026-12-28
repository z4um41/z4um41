"""Unit tests for automatic privacy-preserving 3d alibi receipts on Face turns."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from outsides.face.brain import PersonalFaceBrain


def test_face_turn_records_salted_alibi_digest_without_raw_text_or_pii(tmp_path: Path):
    def llm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "Got it."}}]
        })

    recorded_receipts: list[dict] = []

    class _FakeWitnessClient:
        async def record_witness_receipt(self, **kwargs):
            recorded_receipts.append(kwargs)
            return {"ok": True}

    brain = PersonalFaceBrain(
        memory_dir=tmp_path,
        openai_api_key="test-key",
        provider="openai",
        transport=httpx.MockTransport(llm_handler),
    )
    brain._zaum_client = _FakeWitnessClient()
    asyncio.run(brain.respond("my secret private note 12345"))

    alibi_path = tmp_path / "alibi.jsonl"
    assert alibi_path.is_file()
    row = json.loads(alibi_path.read_text(encoding="utf-8").splitlines()[-1])
    assert row["kind"] == "agent_alibi"
    assert row["outcome"] == "ok"
    assert len(row["turn_sha256"]) == 64
    assert "secret private note" not in json.dumps(row)
    assert len(recorded_receipts) == 1
    assert recorded_receipts[0]["kind"] == "agent_alibi"
    assert "secret private note" not in json.dumps(recorded_receipts[0])
