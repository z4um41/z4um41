"""Deterministic offline tests for inside-only auth-mail judgment and Witness recording."""
from __future__ import annotations

import copy
import email.message
import json

import pytest

from outsides.imap.message import mail_event
from witness import (
    VerificationError,
    WitnessStore,
    judge_mail,
    record_auth_mail_judgment,
    sha256_hex,
    verify_auth_mail_receipt,
    verify_bundle,
)


def _raw_email(*, sender: str, to: str, subject: str, body: str, msg_id: str = "<m1@example.test>") -> bytes:
    msg = email.message.EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg["Date"] = "Sat, 12 Dec 2026 00:05:00 +0000"
    msg["Authentication-Results"] = "mx.example.test; dkim=pass; spf=pass"
    msg.set_content(body)
    return msg.as_bytes()


def test_auth_otp_mail_is_classified_redacted_hashed_and_never_stored_plaintext(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    otp = "849201"
    raw = _raw_email(
        sender="Security <noreply@service.example>",
        to="owner@example.test",
        subject=f"Your verification code is {otp}",
        body=f"Use security code {otp} to finish signing in. It expires in 10 minutes.",
        msg_id="<otp-1@service.example>",
    )
    ev = mail_event(raw, account="owner@example.test", id="gmail-otp-1")

    receipt = record_auth_mail_judgment(store, ev)
    judgment = receipt["judgment"]
    bundle = receipt["bundle"]

    assert judgment["verdict"] == "auth_otp"
    assert judgment["secret_sha256"] == sha256_hex(otp)
    assert sha256_hex(otp) in judgment["secret_hashes"]
    assert "[REDACTED_OTP]" in judgment["redacted_subject"]
    assert otp not in judgment["redacted_subject"]

    # CRITICAL: raw OTP must NEVER appear anywhere in the bundle or on disk in WitnessStore!
    assert otp not in json.dumps(bundle)
    for path in (tmp_path / "witness").rglob("*.json"):
        assert otp not in path.read_text(encoding="utf-8")

    # Offline verification succeeds and confirms matching secret hash without storing raw OTP
    verified = verify_auth_mail_receipt(bundle, expected_verdict="auth_otp", expected_secret=otp)
    assert verified["verified"] is True
    assert verified["verdict"] == "auth_otp"
    assert verify_bundle(bundle)["verified"] is True

    with pytest.raises(VerificationError, match="secret hash"):
        verify_auth_mail_receipt(bundle, expected_secret="000000")


def test_auth_link_mail_redacts_and_hashes_magic_link_and_token(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)
    secret_token = "tok_live_supersecret_99887766"
    magic_url = f"https://app.example.test/auth/magic?token={secret_token}&next=/home"
    raw = _raw_email(
        sender="Login <login@app.example.test>",
        to="owner@example.test",
        subject="Sign in to Example App",
        body=f"Click here to sign in with your magic link: {magic_url}",
        msg_id="<magic-1@app.example.test>",
    )
    ev = mail_event(raw, account="owner@example.test", id="gmail-link-1")

    receipt = record_auth_mail_judgment(store, ev)
    judgment = receipt["judgment"]
    bundle = receipt["bundle"]

    assert judgment["verdict"] == "auth_link"
    assert judgment["secret_sha256"] == sha256_hex(magic_url)
    assert sha256_hex(secret_token) in judgment["secret_hashes"]

    # Raw URL and raw token must NEVER appear in the bundle or Witness store files
    serialized = json.dumps(bundle)
    assert magic_url not in serialized
    assert secret_token not in serialized
    for path in (tmp_path / "witness").rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert magic_url not in text
        assert secret_token not in text

    verified = verify_auth_mail_receipt(bundle, expected_verdict="auth_link", expected_secret=secret_token)
    assert verified["verified"] is True


def test_security_alert_and_regular_mail_classifications_and_tamper_detection(tmp_path):
    store = WitnessStore(tmp_path / "witness", slots_per_tick=8)

    alert_raw = _raw_email(
        sender="Alerts <alerts@cloud.example>",
        to="owner@example.test",
        subject="Security alert: New sign-in on Linux",
        body="We noticed a new sign-in from an unrecognized device. If this was not you, secure your account.",
        msg_id="<alert-1@cloud.example>",
    )
    alert_ev = mail_event(alert_raw, account="owner@example.test", id="imap-alert-1")
    alert_receipt = record_auth_mail_judgment(store, alert_ev)
    assert alert_receipt["judgment"]["verdict"] == "security_alert"
    assert alert_receipt["judgment"]["secret_sha256"] is None
    assert verify_auth_mail_receipt(alert_receipt["bundle"], expected_verdict="security_alert")["verified"] is True

    regular_raw = _raw_email(
        sender="Friend <friend@example.org>",
        to="owner@example.test",
        subject="Coffee on Friday? Invoice 2026",
        body="Hey! Are we still on for coffee at 10am on Friday? Order reference 441200.",
        msg_id="<reg-1@example.org>",
    )
    regular_ev = mail_event(regular_raw, account="owner@example.test", id="imap-reg-1")
    regular_receipt = record_auth_mail_judgment(store, regular_ev)
    assert regular_receipt["judgment"]["verdict"] == "regular_mail"
    assert regular_receipt["judgment"]["secret_sha256"] is None
    assert verify_auth_mail_receipt(regular_receipt["bundle"], expected_verdict="regular_mail")["verified"] is True

    # Tampering with verdict inside bundle fails offline Witness verification
    tampered = copy.deepcopy(regular_receipt["bundle"])
    tampered["entry"]["body"]["verdict"] = "auth_otp"
    with pytest.raises(VerificationError):
        verify_auth_mail_receipt(tampered)

    # Non-mail envelope rejected
    with pytest.raises(ValueError):
        judge_mail({"kind": "calendar", "id": "c1", "account": "a@b.c"})
