"""Unit tests for Google OIDC owner session SSO (api/sso.py)."""
from __future__ import annotations

import time

from api.sso import OwnerSSO, SESSION_COOKIE, render_login_html


def test_owner_sso_session_cookie_sign_verify_and_allowlist():
    sso = OwnerSSO(
        client_id="client-123.apps.googleusercontent.com",
        client_secret="secret-xyz",
        allowed_emails={"owner@example.com"},
        origin="https://console.example.com",
    )
    now = int(time.time())
    tok = sso.mint_session_cookie("OWNER@example.com", ttl_s=3600, now=now)
    assert sso.verify_session_cookie(tok) == "owner@example.com"
    assert sso.verify_request_cookies({SESSION_COOKIE: tok}) == "owner@example.com"
    assert sso.verify_session_cookie(tok + "tampered") is None

    expired = sso.mint_session_cookie("owner@example.com", ttl_s=60, now=now - 120)
    assert sso.verify_session_cookie(expired) is None

    other = sso.mint_session_cookie("stranger@example.com", ttl_s=3600, now=now)
    assert sso.verify_session_cookie(other) is None


def test_owner_sso_login_url_and_html():
    sso = OwnerSSO(
        client_id="client-123.apps.googleusercontent.com",
        client_secret="secret-xyz",
        allowed_emails={"owner@example.com"},
        origin="https://console.example.com",
    )
    url = sso.build_login_url(state="csrf-state-123")
    assert "accounts.google.com" in url
    assert "redirect_uri=https%3A%2F%2Fconsole.example.com%2Fauth%2Fcallback" in url
    assert "state=csrf-state-123" in url

    page = render_login_html(error="bad <state>")
    assert page.status_code == 200
    body = page.body.decode("utf-8")
    assert "Sign in with Google" in body
    assert "bad &lt;state&gt;" in body
