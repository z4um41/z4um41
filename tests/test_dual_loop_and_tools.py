"""Tests for custody-aware FaceToolRegistry, ContinuousFaceInside dual loop, and PersonalFaceBrain integration."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from history.graph import Chunk, PassiveMemoryGraph
from outsides.face import (
    ContinuousFaceInside,
    FaceToolRegistry,
    InterjectionDecision,
    PersonalFaceBrain,
    ToolResult,
    hash_passphrase,
    verify_passphrase_hash,
)
from outsides.face.brain import DEFAULT_ANTHROPIC_MODEL
from outsides.face.dual_loop import deterministic_embedding


def _clear_provider_env(monkeypatch) -> None:
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "HUGGINGFACE_API_KEY",
        "ZAUM_FACE_MODEL",
        "ZAUM_FACE_MEMORY_DIR",
        "ZAUM_FACE_BRAIN",
    ):
        monkeypatch.delenv(key, raising=False)


def test_update_bio_and_persistence_across_restarts(tmp_path):
    mem_dir = tmp_path / "face_mem"
    reg1 = FaceToolRegistry(memory_dir=mem_dir)

    async def phase1():
        res = await reg1.execute(
            "update_bio",
            {
                "name": "Mina",
                "location": "Osaka",
                "role": "systems designer",
                "preferences": ["concise bullet points", "morning briefings"],
                "active_projects": ["Rail atlas", "Audio archive"],
                "communication_style": "direct and warm",
                "notes": ["Prefers metric units"],
            },
        )
        assert res.ok is True
        assert res.data["changed"] is True
        assert "Mina" in res.summary
        assert "Rail atlas" in res.summary

    asyncio.run(phase1())
    bio_file = mem_dir / "bio.json"
    assert bio_file.is_file()

    # Restart: fresh registry reloads bio.json
    reg2 = FaceToolRegistry(memory_dir=mem_dir)

    async def phase2():
        get_res = await reg2.execute("update_bio", {"action": "get"})
        assert get_res.ok is True
        bio = get_res.data["bio"]
        assert bio["owner_profile"]["name"] == "Mina"
        assert bio["owner_profile"]["location"] == "Osaka"
        assert "Rail atlas" in bio["active_projects"]
        assert "morning briefings" in bio["preferences"]
        assert bio["communication_style"] == "direct and warm"
        assert "Prefers metric units" in bio["notes"]

    asyncio.run(phase2())


def test_recall_memory_with_passive_graph_paths(tmp_path):
    mem_dir = tmp_path / "recall_mem"
    graph = PassiveMemoryGraph(similar_k=4, similar_max_distance=0.8)
    graph.register_searcher("face", being="face", can_read_private=True)

    turns = [
        {
            "turn_id": "t-1",
            "role": "user",
            "text": "I am drafting the Kyoto rail transit map for autumn.",
            "timestamp": "2026-10-01T10:00:00+00:00",
        },
        {
            "turn_id": "t-2",
            "role": "assistant",
            "text": "We should verify the Kyoto rail station transfer times.",
            "timestamp": "2026-10-01T10:01:00+00:00",
            "reply_to": "t-1",
        },
        {
            "turn_id": "t-3",
            "role": "user",
            "text": "Buy sourdough bread and olive oil tonight.",
            "timestamp": "2026-10-02T18:00:00+00:00",
        },
    ]
    for t in turns:
        graph.add_chunk(
            Chunk(
                chunk_id=t["turn_id"],
                text=t["text"],
                embedding=deterministic_embedding(t["text"]),
                event_id=t["turn_id"],
                sender=t["role"],
                reply_to=t.get("reply_to"),
                tier="private",
                owner_being="face",
                source="face",
                sent_at=t["timestamp"],
            )
        )

    reg = FaceToolRegistry(memory_dir=mem_dir, graph=graph, turns_provider=lambda: turns)

    async def run():
        res = await reg.execute("recall_memory", {"query": "Kyoto rail transit map", "limit": 5})
        assert res.ok is True
        assert res.data["count"] >= 2
        hits = res.data["hits"]
        hit_ids = {h["chunk_id"] for h in hits}
        assert "t-1" in hit_ids
        assert "t-2" in hit_ids
        # At least one hit carries an explicit path_tokens trail
        assert any(len(h["path_tokens"]) >= 1 for h in hits)

    asyncio.run(run())


def test_search_transcript_keyword_and_date(tmp_path):
    mem_dir = tmp_path / "tx_mem"
    mem_dir.mkdir(parents=True)
    turns_file = mem_dir / "turns.jsonl"
    records = [
        {"turn_id": "t1", "role": "user", "text": "Book train tickets to Sapporo", "timestamp": "2026-11-10T09:00:00+00:00"},
        {"turn_id": "t2", "role": "assistant", "text": "Noted Sapporo train reminder.", "timestamp": "2026-11-10T09:01:00+00:00"},
        {"turn_id": "t3", "role": "user", "text": "Book train tickets to Sendai", "timestamp": "2026-11-12T14:00:00+00:00"},
    ]
    turns_file.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    reg = FaceToolRegistry(memory_dir=mem_dir)

    async def run():
        r_kw = await reg.execute("search_transcript", {"query": "Sapporo"})
        assert r_kw.ok is True
        assert r_kw.data["count"] == 2

        r_date = await reg.execute("search_transcript", {"query": "train", "date": "2026-11-12"})
        assert r_date.ok is True
        assert r_date.data["count"] == 1
        assert r_date.data["matches"][0]["turn_id"] == "t3"

        r_role = await reg.execute("search_transcript", {"query": "Sapporo", "role": "user"})
        assert r_role.data["count"] == 1
        assert r_role.data["matches"][0]["turn_id"] == "t1"

    asyncio.run(run())


def test_manage_contacts_and_schedule_persistence(tmp_path):
    mem_dir = tmp_path / "personal_mem"
    reg1 = FaceToolRegistry(memory_dir=mem_dir)

    async def phase1():
        c1 = await reg1.execute(
            "manage_contacts",
            {"action": "add", "name": "Kenji Sato", "email": "kenji@example.test", "phone": "+1-555-0101", "relationship": "colleague"},
        )
        assert c1.ok is True
        assert "Kenji Sato" in c1.summary

        # Update existing contact without creating a duplicate
        c2 = await reg1.execute(
            "manage_contacts",
            {"action": "add", "name": "Kenji Sato", "notes": "Prefers afternoon calls"},
        )
        assert c2.ok is True
        assert c2.data["count"] == 1

        s1 = await reg1.execute(
            "manage_schedule",
            {"action": "add", "title": "Submit transit design", "due_at": "2026-12-15T17:00Z"},
        )
        assert s1.ok is True
        s2 = await reg1.execute(
            "manage_schedule",
            {"action": "add", "title": "Buy espresso beans"},
        )
        assert s2.ok is True

        done = await reg1.execute("manage_schedule", {"action": "complete", "title": "espresso"})
        assert done.ok is True
        assert done.data["item"]["status"] == "completed"

    asyncio.run(phase1())
    assert (mem_dir / "contacts.json").is_file()
    assert (mem_dir / "schedule.json").is_file()

    # Reload in a fresh registry
    reg2 = FaceToolRegistry(memory_dir=mem_dir)

    async def phase2():
        lookup = await reg2.execute("manage_contacts", {"action": "lookup", "query": "kenji"})
        assert lookup.ok is True
        assert lookup.data["count"] == 1
        assert lookup.data["contacts"][0]["notes"] == "Prefers afternoon calls"

        sched = await reg2.execute("manage_schedule", {"action": "list"})
        assert sched.ok is True
        assert sched.data["count"] == 2
        assert sched.data["pending_count"] == 1

    asyncio.run(phase2())


def test_web_research_with_mock_transport_and_scheme_guard(tmp_path):
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "api.duckduckgo.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "Heading": "Kyoto Subway",
                    "AbstractText": "Kyoto Municipal Subway operates the Karasuma and Tozai lines.",
                },
                headers={"content-type": "application/json"},
            )
        if "example.test/page" in str(request.url):
            return httpx.Response(
                200,
                text="<html><head><script>ignored()</script></head><body><h1>Transit Guide</h1><p>Open 05:30 to 23:30.</p></body></html>",
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    reg = FaceToolRegistry(memory_dir=tmp_path / "web_mem", transport=httpx.MockTransport(handler))

    async def run():
        r_query = await reg.execute("web_research", {"query": "Kyoto Subway"})
        assert r_query.ok is True
        assert "Karasuma" in r_query.summary

        r_url = await reg.execute("web_research", {"url": "https://example.test/page"})
        assert r_url.ok is True
        assert "Transit Guide" in r_url.summary
        assert "ignored()" not in r_url.summary

        r_blocked = await reg.execute("web_research", {"url": "file:///etc/passwd"})
        assert r_blocked.ok is False
        assert r_blocked.error == "unsupported_scheme"

    asyncio.run(run())
    assert len(seen_urls) == 2


def test_verify_passphrase_salted_sha256_no_plaintext(tmp_path):
    mem_dir = tmp_path / "auth_mem"
    secret_phrase = "amber-lantern-42"

    reg1 = FaceToolRegistry(memory_dir=mem_dir)
    rec = reg1.set_owner_passphrase(secret_phrase)
    assert rec["algorithm"] == "sha256"
    assert verify_passphrase_hash(secret_phrase, salt=rec["salt"], expected_digest=rec["digest"]) is True
    assert verify_passphrase_hash("wrong-phrase", salt=rec["salt"], expected_digest=rec["digest"]) is False

    # Plaintext must NEVER appear on disk
    raw_disk = (mem_dir / "passphrase.json").read_text(encoding="utf-8")
    assert secret_phrase not in raw_disk

    # Restart and verify via tool
    reg2 = FaceToolRegistry(memory_dir=mem_dir)

    async def run():
        ok_res = await reg2.execute("verify_passphrase", {"passphrase": secret_phrase})
        assert ok_res.ok is True
        assert ok_res.data["verified"] is True
        assert secret_phrase not in json.dumps(ok_res.to_dict())

        bad_res = await reg2.execute("verify_passphrase", {"passphrase": "not-the-phrase"})
        assert bad_res.ok is True
        assert bad_res.data["verified"] is False

    asyncio.run(run())


def test_owner_approval_custody_gate_on_all_tools(tmp_path):
    reg = FaceToolRegistry(memory_dir=tmp_path / "custody_mem")

    # Every built-in tool explicitly declares requires_owner_approval as a bool
    listed = reg.list_tools()
    assert len(listed) == 7
    for spec in listed:
        assert isinstance(spec["requires_owner_approval"], bool)

    sent: list[dict] = []

    def send_email_handler(args):
        sent.append(dict(args))
        return ToolResult(ok=True, tool="send_email", summary="Sent email.", data=dict(args), requires_owner_approval=True)

    reg.register(
        "send_email",
        send_email_handler,
        description="Send an outbound email (requires owner approval).",
        requires_owner_approval=True,
    )

    async def run():
        denied = await reg.execute("send_email", {"to": "friend@example.test", "body": "Hi"})
        assert denied.ok is False
        assert denied.requires_owner_approval is True
        assert denied.error == "owner_approval_required"
        assert sent == []

        approved = await reg.execute(
            "send_email",
            {"to": "friend@example.test", "body": "Hi"},
            owner_approved=True,
        )
        assert approved.ok is True
        assert len(sent) == 1

    asyncio.run(run())


def test_continuous_face_inside_interjection_decisions_and_async_loop(tmp_path):
    inside = ContinuousFaceInside(memory_dir=tmp_path / "inside_mem", surprise_threshold=0.5)

    # 1. Routine/heartbeat stays silent
    d_hb = inside.decide_interjection({"kind": "heartbeat", "text": "ping"})
    assert d_hb.action == "silent"

    d_empty = inside.decide_interjection({"kind": "observation", "text": "   "})
    assert d_empty.action == "silent"

    # 2. Urgent / due reminder speaks
    d_due = inside.decide_interjection({"kind": "reminder_due", "title": "Join architecture review", "due_at": "15:00 UTC"})
    assert d_due.action == "speak"
    assert d_due.message and "architecture review" in d_due.message

    # 3. Seed two unconnected clusters, then introduce a bridge observation -> speaks
    c_a = Chunk(
        chunk_id="cluster-a",
        text="quantum cryptography lattice protocol",
        embedding=deterministic_embedding("quantum cryptography lattice protocol"),
        tier="private",
        owner_being="face",
        source="face",
    )
    c_b = Chunk(
        chunk_id="cluster-b",
        text="botanical greenhouse orchid irrigation",
        embedding=deterministic_embedding("botanical greenhouse orchid irrigation"),
        tier="private",
        owner_being="face",
        source="face",
    )
    inside.graph.add_chunk(c_a)
    inside.graph.add_chunk(c_b)

    d_bridge = inside.decide_interjection(
        {"kind": "observation", "text": "quantum cryptography lattice protocol botanical greenhouse orchid irrigation"}
    )
    assert d_bridge.action == "speak"
    assert d_bridge.is_bridge is True

    # 4. Repeating the exact same observation immediately -> redundant -> silent
    d_dup = inside.decide_interjection(
        {"kind": "observation", "text": "quantum cryptography lattice protocol botanical greenhouse orchid irrigation"}
    )
    assert d_dup.action == "silent"
    assert d_dup.reason == "redundant_observation"

    # 5. Async continuous background loop fires callback only on speak decisions
    spoken: list[InterjectionDecision] = []

    async def on_speak(dec: InterjectionDecision) -> None:
        spoken.append(dec)

    async def run_loop_test():
        bg = ContinuousFaceInside(memory_dir=tmp_path / "bg_mem", on_interjection=on_speak)
        await bg.start()
        try:
            await bg.enqueue_bio_extraction("My name is Ren and I'm working on acoustic sensors.")
            await bg.enqueue_observation({"kind": "keepalive", "text": "still here"})
            await bg.enqueue_observation({"kind": "reminder_due", "title": "Calibrate microphone", "urgent": True})
            await bg.flush()
        finally:
            await bg.stop()

        assert bg.tools.bio["owner_profile"]["name"] == "Ren"
        assert "acoustic sensors" in bg.tools.bio["active_projects"]
        assert len(spoken) == 1
        assert spoken[0].action == "speak"
        assert "Calibrate microphone" in (spoken[0].message or "")

    asyncio.run(run_loop_test())


def test_personal_face_brain_end_to_end_dual_loop_and_tools(monkeypatch, tmp_path):
    _clear_provider_env(monkeypatch)
    assert DEFAULT_ANTHROPIC_MODEL == "claude-haiku-5-5"

    mem_dir = tmp_path / "e2e_mem"
    llm_calls: list[dict] = []

    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append(body)
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "I have your project and schedule context ready."}]},
        )

    brain1 = PersonalFaceBrain(
        memory_dir=mem_dir,
        anthropic_api_key="sk-ant-e2e",
        transport=httpx.MockTransport(anthropic_handler),
    )
    assert brain1.model == "claude-haiku-5-5"

    async def phase1():
        # Rung 0 tool commands execute with ZERO LLM calls
        r_sched = await brain1.respond("Remind me to review acoustic telemetry at 18:00 UTC")
        assert r_sched.rung == 0
        assert r_sched.provider == "rung0"
        assert r_sched.meta["tool"] == "manage_schedule"

        r_list = await brain1.respond("show my schedule")
        assert r_list.rung == 0
        assert "acoustic telemetry" in r_list.text

        r_contact = await brain1.respond("add contact Elena elena@example.test +1-555-0199")
        assert r_contact.rung == 0
        assert r_contact.meta["tool"] == "manage_contacts"

        r_lookup = await brain1.respond("find contact Elena")
        assert r_lookup.rung == 0
        assert "elena@example.test" in r_lookup.text

        assert llm_calls == []

        # Conversational turn extracts bio.json in background and escalates to Rung 1
        r_llm = await brain1.respond("My name is Noor and I'm working on the solar glider.")
        assert r_llm.rung == 1
        assert r_llm.provider == "anthropic"
        assert r_llm.model == "claude-haiku-5-5"
        assert r_llm.meta["bio_updated"] is True

        # Bio summary & transcript search both run at Rung 0 ($0)
        r_bio = await brain1.respond("show my bio")
        assert r_bio.rung == 0
        assert "Noor" in r_bio.text
        assert "solar glider" in r_bio.text

        r_tx = await brain1.respond("search transcript for solar glider")
        assert r_tx.rung == 0
        assert "solar glider" in r_tx.text

    asyncio.run(phase1())
    assert len(llm_calls) == 1
    # System prompt sent to Rung 1 includes live bio.json + pending schedule + contacts
    raw_sys = llm_calls[0]["system"]
    sys_prompt = raw_sys if isinstance(raw_sys, str) else "\n".join(b.get("text", "") for b in raw_sys if isinstance(b, dict))
    assert "Noor" in sys_prompt
    assert "solar glider" in sys_prompt
    assert "acoustic telemetry" in sys_prompt
    assert "Elena" in sys_prompt

    # Verify persistence across restart
    assert (mem_dir / "bio.json").is_file()
    assert (mem_dir / "schedule.json").is_file()
    assert (mem_dir / "contacts.json").is_file()

    brain2 = PersonalFaceBrain(
        memory_dir=mem_dir,
        anthropic_api_key="sk-ant-e2e",
        transport=httpx.MockTransport(anthropic_handler),
    )

    async def phase2():
        r_done = await brain2.respond("complete reminder acoustic telemetry")
        assert r_done.rung == 0
        assert "completed" in r_done.text.lower()

        r_bio2 = await brain2.respond("bio summary")
        assert r_bio2.rung == 0
        assert "Noor" in r_bio2.text

    asyncio.run(phase2())
    assert len(llm_calls) == 1
