"""Tests for single-use expiring onboarding invites (#155 Slice 3)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from outsides.face.db import FaceDB, shared_scope_id
from outsides.face.tools import build_onboarding_invite_url


def test_onboarding_invite_hashes_token_and_graduates_person_in_place(tmp_path):
    db = FaceDB(memory_dir=tmp_path)
    caller_id = "phone_15550109999"
    db.upsert_person(
        caller_id,
        "Friend Caller",
        phone_norm="15550109999",
        claim_status="provisional",
        preferred_language="french",
    )
    scope = shared_scope_id("owner", caller_id)
    db.append_scoped_turn(
        turn_id="t1",
        scope_id=scope,
        author_person_id=caller_id,
        role="user",
        text="bonjour",
    )

    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    invite = db.create_onboarding_invite(caller_id, ttl_seconds=600, now=now)
    raw_token = invite["token"]
    assert invite["path"] == f"/join/{raw_token}"

    # Raw token must never be stored in SQLite (only SHA-256 hash).
    with sqlite3.connect(str(db.sqlite_path)) as conn:
        rows = conn.execute("SELECT token_hash FROM onboarding_invites").fetchall()
    assert len(rows) == 1
    assert rows[0][0] != raw_token
    assert len(rows[0][0]) == 64

    # Redemption upgrades provisional -> claimed preserving language & shared history.
    claimed = db.redeem_onboarding_invite(
        raw_token,
        key_binding_id="passkey_abc123",
        now=now + timedelta(seconds=60),
    )
    assert claimed["person_id"] == caller_id
    assert claimed["claim_status"] == "claimed"
    assert claimed["preferred_language"] == "french"
    assert claimed["key_binding_id"] == "passkey_abc123"
    assert len(db.list_scoped_turns(scope, viewer_person_id=caller_id)) == 1

    # Single-use: second redemption must fail closed.
    with pytest.raises(ValueError, match="already redeemed"):
        db.redeem_onboarding_invite(
            raw_token,
            key_binding_id="passkey_second",
            now=now + timedelta(seconds=90),
        )


def test_onboarding_invite_fails_closed_on_expiry_and_unknown_token(tmp_path):
    db = FaceDB(memory_dir=tmp_path)
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    invite = db.create_onboarding_invite("phone_15550107777", ttl_seconds=300, now=now)

    with pytest.raises(ValueError, match="expired"):
        db.redeem_onboarding_invite(
            invite["token"],
            key_binding_id="passkey_exp",
            now=now + timedelta(seconds=301),
        )

    with pytest.raises(ValueError, match="invalid"):
        db.redeem_onboarding_invite("does-not-exist", key_binding_id="passkey_bad", now=now)


def test_build_onboarding_invite_url_uses_canonical_domain(monkeypatch):
    monkeypatch.setenv("ZAUM_DOMAIN", "app.example.test")
    url = build_onboarding_invite_url("tok123")
    assert url == "https://app.example.test/join/tok123"
    assert "#connect-" not in url

    monkeypatch.delenv("ZAUM_DOMAIN", raising=False)
    with pytest.raises(ValueError, match="ZAUM_DOMAIN"):
        build_onboarding_invite_url("tok123")
