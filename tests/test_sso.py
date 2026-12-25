"""Unit tests for Google OIDC owner session SSO (api/sso.py)."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Authentication
from api.sso import OwnerSSO, SESSION_COOKIE, render_login_html


class _FakeInsides:
    async def identities(self):
        return {}


def _make_sso_test_app():
    @asynccontextmanager
    async def lifespan(app):
        app.state.origin = "https://console.example.com"
        app.state.sso = OwnerSSO(
            client_id="client-123.apps.googleusercontent.com",
            client_secret="secret-xyz",
            allowed_emails={"owner@example.com"},
            origin="https://console.example.com",
        )
        app.state.auth = Authentication(
            matrix_http=None,
            homeserver="https://matrix.example.com",
            insides=_FakeInsides(),
            owner_login="owner@example.com",
            hs_token="hs-test-token",
            timeout_s=5.0,
            owner_auth_mode="bearer_token",
            owner_token="test-owner-token",
            session_verifier=app.state.sso.verify_request_cookies,
        )
        yield

    return create_app(startup=lifespan)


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


def test_sso_routes_bypass_middleware_while_api_stays_closed():
    app = _make_sso_test_app()
    headers_html = {"Host": "console.example.com", "Accept": "text/html"}
    headers_json = {"Host": "console.example.com", "Accept": "application/json"}

    with TestClient(app, base_url="https://console.example.com", client=("127.0.0.1", 50000)) as client:
        r_html = client.get("/", headers=headers_html)
        assert r_html.status_code == 200
        assert "Sign in with Google" in r_html.text

        r_json = client.get("/", headers=headers_json)
        assert r_json.status_code == 401

        r_api = client.get("/v1/console", headers=headers_json)
        assert r_api.status_code == 401

        r_login = client.get("/auth/login", headers=headers_html, follow_redirects=False)
        assert r_login.status_code == 302
        assert "accounts.google.com" in r_login.headers["location"]
        assert "zaum_sso_state" in r_login.cookies

        r_cb = client.get("/auth/callback?code=abc&state=wrong", headers=headers_html)
        assert r_cb.status_code == 200
        assert "Invalid or expired sign-in state" in r_cb.text

        r_logout = client.post("/auth/logout", headers={"Host": "console.example.com", "Origin": "https://console.example.com"})
        assert r_logout.status_code == 200
        assert r_logout.json() == {"status": "signed_out"}

        r_logout_csrf = client.post("/auth/logout", headers={"Host": "console.example.com", "Origin": "https://evil.example"})
        assert r_logout_csrf.status_code == 403

        r_privacy = client.get("/privacy", headers=headers_html)
        assert r_privacy.status_code == 200
        assert "will be sold, rented, or shared" in r_privacy.text and "No mobile information" in r_privacy.text

        r_terms = client.get("/terms", headers=headers_html)
        assert r_terms.status_code == 200
        assert "STOP" in r_terms.text and "0BSD" in r_terms.text

        r_optin = client.get("/sms-opt-in", headers=headers_html)
        assert r_optin.status_code == 200
        assert "opt in" in r_optin.text.lower() and "STOP" in r_optin.text
