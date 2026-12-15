"""Tests for RollingSlackWindow and DraftApprovalStore (Batch 1)."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from outsides.slack import (
    DraftApprovalStore,
    RollingSlackWindow,
    SlackWindowMessage,
    create_slack_app,
    render_full_slack_blocks,
    split_full_slack_text,
)


def test_rolling_slack_window_bounds_20_to_40_and_summarizes_rolled_off():
    win = RollingSlackWindow(min_keep=20, max_messages=40)
    for i in range(45):
        win.append("D100", SlackWindowMessage(ts=f"1700.{i:04d}", user=f"U{i%3}", text=f"msg {i}"))

    state = win.get("D100")
    assert len(state.messages) == 24  # rolled 21 when hitting 41, then added 4 more
    assert state.rolled_off_count == 21
    assert "msg 0" in state.rolled_off_summary
    assert state.messages[0].text == "msg 21"
    assert state.messages[-1].text == "msg 44"

    # Duplicate ts is idempotent
    win.append("D100", SlackWindowMessage(ts="1700.0044", user="U0", text="dup"))
    assert len(win.get("D100").messages) == 24


def test_full_slack_blocks_avoid_truncation_and_keep_buttons_across_newer_decisions():
    long_body = ("Paragraph content about deployment readiness.\n\n" * 120).strip()
    chunks = split_full_slack_text(long_body)
    assert len(chunks) >= 2
    assert all(len(c) <= 2900 for c in chunks)

    blocks = render_full_slack_blocks(long_body, draft_id="drf_abc123", include_buttons=True)
    assert blocks[-1]["type"] == "actions"
    assert len(blocks) == len(chunks) + 1

    store = DraftApprovalStore()
    # Unconfirmed drafts cannot be placed in shared channels
    with pytest.raises(ValueError, match="private DM"):
        store.create(
            person_id="p1", turn_id="t1", target_channel="C_PUBLIC",
            body="draft", private_dm_channel="C_PUBLIC",
        )

    d1 = store.create(person_id="p1", turn_id="t1", target_channel="C_ENG", body="First draft", private_dm_channel="D_P1")
    d2 = store.create(person_id="p1", turn_id="t2", target_channel="C_ENG", body="Second draft", private_dm_channel="D_P1")

    # Deciding newer draft d2 leaves older draft d1 pending and its buttons active
    store.decide(d2.draft_id, decision="skipped", actor="U_P1", source="slack")
    pending_t1 = store.list_pending(person_id="p1", turn_id="t1")
    assert [d.draft_id for d in pending_t1] == [d1.draft_id]

    # Reply naming pending draft d1 attaches its buttons
    reply_blocks = store.blocks_for_reply(f"Ready to send {d1.draft_id} whenever you approve.", person_id="p1")
    assert reply_blocks[-1]["type"] == "actions"
    assert reply_blocks[-1]["block_id"] == f"draft_actions_{d1.draft_id}"

    # Web decision syncs cleanly
    decided = store.decide(d1.draft_id, decision="confirmed", actor="owner-web", source="web")
    assert decided.status == "confirmed"
    assert decided.decided_via == "web"
    assert store.list_pending(person_id="p1") == []


def test_slack_app_web_and_slack_draft_sync_routes():
    app = create_slack_app(signing_secret="")
    d = app.state.draft_store.create(
        person_id="alice", turn_id="turn-9", target_channel="C_OPS",
        body="Full status update", private_dm_channel="D_ALICE",
    )
    client = TestClient(app)

    r_list = client.get("/v1/slack/drafts", params={"person_id": "alice", "turn_id": "turn-9"})
    assert r_list.status_code == 200
    assert len(r_list.json()["drafts"]) == 1

    r_web = client.post(f"/v1/slack/drafts/{d.draft_id}/decision", json={"decision": "confirmed", "actor": "alice"})
    assert r_web.status_code == 200
    assert r_web.json()["decided_via"] == "web"

    r_empty = client.get("/v1/slack/drafts", params={"person_id": "alice"})
    assert r_empty.json()["drafts"] == []
