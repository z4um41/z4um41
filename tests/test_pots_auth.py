"""Tests for POTS-only step-up authentication, single-use Challenge Cards, and TwiML routes."""
import pytest
from fastapi.testclient import TestClient

from outsides.face import ChallengeCard, PotsAuthError, PotsAuthPolicy, create_face_app


def test_challenge_card_single_use_and_printable_grid():
    card, codes = ChallengeCard.generate()
    assert len(codes) == 24
    text = card.render_printable_text(codes, owner_label="TEST CARD")
    assert "A1:" in text and "D6:" in text

    slot = card.issue_challenge()
    secret_code = codes[slot]
    assert card.verify_code(slot, "000000" if secret_code != "000000" else "999999") is False
    assert card.verify_code(slot, secret_code) is True
    # Single-use: replay of same slot & code refused
    assert card.verify_code(slot, secret_code) is False
    assert "[USED]" in card.render_printable_text()


def test_pots_tiers_lockout_callback_and_face_routes():
    card, codes = ChallengeCard.generate()
    policy = PotsAuthPolicy(pin="482913", callback_number="+15550101", card=card, max_attempts=5)
    app = create_face_app(pots_policy=policy)

    with TestClient(app) as tc:
        # Incoming caller gets voicemail prompt with * DTMF gather
        inc = tc.post("/twilio/pots/incoming", headers={"Host": "pots.zaum.local"})
        assert inc.status_code == 200
        assert 'action="http://pots.zaum.local/twilio/pots/auth"' in inc.text
        assert "press star" in inc.text

        # Star key prompts for PIN
        star = tc.post("/twilio/pots/auth", headers={"Host": "pots.zaum.local"}, data={"Digits": "*"})
        assert star.status_code == 200
        assert "Enter your Zaum PIN" in star.text

        # Wrong PIN refused, valid PIN unlocks Tier 1
        assert tc.post("/twilio/pots/auth", data={"Digits": "111111#"}).status_code == 403
        ok = tc.post("/twilio/pots/auth", data={"Digits": "482913#"})
        assert ok.status_code == 200 and ok.json() == {"authenticated": True, "tier": 1, "mode": "face"}

        # Tier 2 standard action needs Tier 1 + DTMF '1'
        assert tc.post("/twilio/pots/approve", json={"tier": 0, "dtmf_confirm": "1"}).status_code == 403
        std = tc.post("/twilio/pots/approve", json={"tier": 1, "dtmf_confirm": "1", "high_risk": False})
        assert std.status_code == 200 and std.json()["auth_proof"] == "pots:pin+dtmf"

        # High-risk action requires PSTN callback AND single-use ChallengeCard code
        step = policy.request_action_step_up("Send wire transfer", high_risk=True)
        slot = step["challenge_slot"]
        assert step["requires_callback"] is True and step["requires_card"] is True

        no_cb = tc.post("/twilio/pots/approve", json={
            "tier": 1, "dtmf_confirm": "1", "high_risk": True,
            "callback_verified": False, "slot": slot, "code": codes[slot],
        })
        assert no_cb.status_code == 403

        hi_ok = tc.post("/twilio/pots/approve", json={
            "tier": 1, "dtmf_confirm": "1", "high_risk": True,
            "callback_verified": True, "slot": slot, "code": codes[slot],
        })
        assert hi_ok.status_code == 200 and hi_ok.json()["auth_proof"] == f"pots:callback+card:{slot}"

        # Replay of spent ChallengeCard slot fails
        replay = tc.post("/twilio/pots/approve", json={
            "tier": 1, "dtmf_confirm": "1", "high_risk": True,
            "callback_verified": True, "slot": slot, "code": codes[slot],
        })
        assert replay.status_code == 403

        # 5 consecutive bad PIN attempts lock the PIN
        for _ in range(4):
            assert tc.post("/twilio/pots/auth", data={"Digits": "000000"}).status_code == 403
        assert tc.post("/twilio/pots/auth", data={"Digits": "000000"}).status_code == 423
        with pytest.raises(PotsAuthError):
            policy.verify_pin("482913")
