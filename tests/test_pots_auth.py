"""Tests for POTS-only step-up authentication, single-use Challenge Cards, and TwiML routes."""
import pytest
from fastapi.testclient import TestClient

from outsides.face import ChallengeCard, PotsAuthError, PotsAuthPolicy, compute_twilio_signature, create_face_app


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


def test_pots_pin_and_action_confirm_routes_with_twilio_signature(monkeypatch):
    card, codes = ChallengeCard.generate()
    policy = PotsAuthPolicy(pin="482913", callback_number="+15550101", card=card, max_attempts=5)
    secret = "pots-twilio-secret"
    monkeypatch.setenv("ZAUM_TWILIO_AUTH_TOKEN", secret)
    app = create_face_app(pots_policy=policy)

    with TestClient(app) as tc:
        # Unsigned POTS requests rejected with 403
        assert tc.post("/twilio/pots/incoming", headers={"Host": "pots.zaum.local"}).status_code == 403
        assert tc.post("/twilio/pots/pin", headers={"Host": "pots.zaum.local"}, data={"Digits": "482913#"}).status_code == 403
        assert tc.post(
            "/twilio/pots/action-confirm",
            headers={"Host": "pots.zaum.local"},
            data={"tier": "1", "dtmf_confirm": "1"},
        ).status_code == 403

        # Signed /twilio/pots/incoming -> 200
        inc_sig = compute_twilio_signature("http://pots.zaum.local/twilio/pots/incoming", {}, secret)
        inc = tc.post(
            "/twilio/pots/incoming",
            headers={"Host": "pots.zaum.local", "X-Twilio-Signature": inc_sig},
        )
        assert inc.status_code == 200

        # Signed /twilio/pots/pin with * -> returns PIN gather TwiML pointing to /twilio/pots/pin
        star_params = {"Digits": "*"}
        star_sig = compute_twilio_signature("http://pots.zaum.local/twilio/pots/pin", star_params, secret)
        star = tc.post(
            "/twilio/pots/pin",
            headers={"Host": "pots.zaum.local", "X-Twilio-Signature": star_sig},
            data=star_params,
        )
        assert star.status_code == 200
        assert 'action="http://pots.zaum.local/twilio/pots/pin"' in star.text

        # Signed /twilio/pots/pin with valid PIN -> Tier 1
        pin_params = {"Digits": "482913#"}
        pin_sig = compute_twilio_signature("http://pots.zaum.local/twilio/pots/pin", pin_params, secret)
        pin_ok = tc.post(
            "/twilio/pots/pin",
            headers={"Host": "pots.zaum.local", "X-Twilio-Signature": pin_sig},
            data=pin_params,
        )
        assert pin_ok.status_code == 200
        assert pin_ok.json() == {"authenticated": True, "tier": 1, "mode": "face"}

        # Signed /twilio/pots/action-confirm for high-risk action via form params
        step = policy.request_action_step_up("Transfer funds", high_risk=True)
        slot = step["challenge_slot"]
        confirm_params = {
            "tier": "1",
            "dtmf_confirm": "1",
            "high_risk": "true",
            "callback_verified": "true",
            "slot": slot,
            "code": codes[slot],
        }
        confirm_sig = compute_twilio_signature("http://pots.zaum.local/twilio/pots/action-confirm", confirm_params, secret)
        ok_confirm = tc.post(
            "/twilio/pots/action-confirm",
            headers={"Host": "pots.zaum.local", "X-Twilio-Signature": confirm_sig},
            data=confirm_params,
        )
        assert ok_confirm.status_code == 200
        assert ok_confirm.json()["auth_proof"] == f"pots:callback+card:{slot}"
