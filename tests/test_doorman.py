"""Offline tests proving structural isolation for the Doorman answering machine."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from outsides.face.doorman import (
    DoormanDirectory,
    build_doorman_context,
    classify_caller,
    is_likely_spam,
    load_face_doorman_config,
    promote_to_owner,
    record_visitor_message,
)
from outsides.face.pots import ChallengeCard, PotsAuthError, PotsAuthPolicy


def test_face_doorman_config_loads_and_fails_loud():
    cfg = load_face_doorman_config()
    assert cfg["max_output_tokens"] > 0
    assert cfg["pin_max_attempts"] > 0
    assert isinstance(cfg["spam_keywords"], list)

    with pytest.raises(ValueError, match="missing 'doorman'"):
        with patch("outsides.face.doorman.runtime_config.being", return_value={}):
            load_face_doorman_config()


def test_spoofed_owner_caller_id_never_grants_owner_tier():
    directory = DoormanDirectory(
        owner_numbers=frozenset({"+13235550100"}),
        blocked_numbers=frozenset({"+18005559999"}),
        contacts={
            "+14155550199": {
                "name": "Recruiter",
                "relay_note": "I am free Thursday after 2pm.",
            }
        },
    )
    # Owner caller ID still stays in unauthenticated `doorman` tier!
    ident = classify_caller("+1 (323) 555-0100", directory)
    assert ident.auth_tier == "doorman"
    assert ident.claimed_owner is True

    # Unknown caller stays in `doorman`.
    unknown = classify_caller("+12125550123", directory)
    assert unknown.auth_tier == "doorman"
    assert unknown.claimed_owner is False
    assert unknown.relay_note is None

    # Blocked spam number is flagged immediately.
    spam = classify_caller("+18005559999", directory)
    assert spam.blocked_spam is True

    # Contact gets only their own explicit relay note.
    contact = classify_caller("+14155550199", directory)
    assert contact.auth_tier == "contact"
    assert contact.contact_name == "Recruiter"
    assert contact.relay_note == "I am free Thursday after 2pm."


def test_doorman_context_contains_zero_owner_secrets_or_tools(tmp_path: Path):
    cfg = load_face_doorman_config()
    # Even if an owner dossier with sensitive secrets exists on disk, Doorman never reads it.
    dossier = tmp_path / "owner_dossier.json"
    dossier.write_text(json.dumps({"owner_name": "TOP_SECRET_NAME", "notes": "BANK_ACCOUNT_12345"}))

    directory = DoormanDirectory(owner_numbers=frozenset({"+13235550100"}))
    ident = classify_caller("+13235550100", directory)
    ctx = build_doorman_context(ident, cfg)

    assert ctx["auth_tier"] == "doorman"
    assert ctx["tools"] == []
    assert ctx["max_output_tokens"] == cfg["max_output_tokens"]
    assert "TOP_SECRET_NAME" not in ctx["system_prompt"]
    assert "BANK_ACCOUNT_12345" not in ctx["system_prompt"]
    assert "ZERO access" in ctx["system_prompt"]


def test_spam_screening_blocks_before_llm():
    cfg = load_face_doorman_config()
    assert is_likely_spam("Hello, we are calling about your extended car warranty!", cfg) is True
    assert is_likely_spam("Hi, this is Alex calling back about your interview.", cfg) is False


def test_visitor_message_records_urgency_and_claim(tmp_path: Path):
    msg_file = tmp_path / "visitors" / "messages.jsonl"
    directory = DoormanDirectory(contacts={"+14155550199": {"name": "Alex (Acme)"}})
    ident = classify_caller("+14155550199", directory)
    rec = record_visitor_message(
        msg_file,
        identity=ident,
        summary="Following up on the senior engineer role; asked for a callback today.",
        urgent=True,
    )
    assert rec["urgent"] is True
    assert rec["auth_tier"] == "contact"
    lines = msg_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["contact_name"] == "Alex (Acme)"


def test_promote_to_owner_requires_mfa_and_logs_attempts():
    card, _ = ChallengeCard.generate()
    policy = PotsAuthPolicy(pin="4829", callback_number="+13235550100", card=card, max_attempts=2)
    directory = DoormanDirectory(owner_numbers=frozenset({"+13235550100"}))
    ident = classify_caller("+13235550100", directory)
    events: list[dict] = []

    still_doorman, res_bad = promote_to_owner(
        ident,
        candidate_pin="0000",
        policy=policy,
        on_auth_attempt=events.append,
    )
    assert still_doorman.auth_tier == "doorman"
    assert res_bad["authenticated"] is False

    owner_ident, res_ok = promote_to_owner(
        still_doorman,
        candidate_pin="4829",
        policy=policy,
        on_auth_attempt=events.append,
    )
    assert owner_ident.auth_tier == "owner"
    assert res_ok["authenticated"] is True
    assert [e["outcome"] for e in events] == ["denied", "ok"]

    # After exhausting max attempts, lockout raises 423 and records locked receipt.
    policy2 = PotsAuthPolicy(pin="4829", callback_number="+13235550100", card=card, max_attempts=1)
    events2: list[dict] = []
    with pytest.raises(PotsAuthError) as exc_info:
        promote_to_owner(ident, candidate_pin="9999", policy=policy2, on_auth_attempt=events2.append)
    assert exc_info.value.status == 423
    assert events2[-1]["outcome"] == "locked"
