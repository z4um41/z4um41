"""Browser sign-in with the owner token, for installations without Google sign-in."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import Authentication
from api.sso import SESSION_COOKIE, TokenSignIn

ORIGIN = "http://localhost:8000"
OWNER_TOKEN = "test-owner-token"  # hygiene: allow
HTML = {"Host": "localhost:8000", "Accept": "text/html"}
JSON = {"Host": "localhost:8000", "Accept": "application/json"}
FORM = {"Host": "localhost:8000", "Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN}


class _FakeInsides:
    async def identities(self):
        return {}


def _app(*, token_signin: bool = True):
    @asynccontextmanager
    async def lifespan(app):
        app.state.origin = ORIGIN
        app.state.sso = None
        app.state.token_signin = TokenSignIn(owner_login="owner@zaum.local", origin=ORIGIN) if token_signin else None
        app.state.auth = Authentication(
            matrix_http=None, homeserver="https://matrix.example.com", insides=_FakeInsides(),
            owner_login="owner@zaum.local", hs_token="hs-test-token", timeout_s=5.0,
            owner_auth_mode="bearer_token", owner_token=OWNER_TOKEN,
            session_verifier=(app.state.token_signin.verify_request_cookies if token_signin else None),
        )
        yield

    return create_app(startup=lifespan)


def _client(app):
    return TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000))


def test_session_cookie_verifies_only_for_this_owner_and_key():
    signin = TokenSignIn(owner_login="owner@zaum.local", origin=ORIGIN)
    now = int(time.time())
    cookie = signin.mint_session_cookie(now=now)
    assert signin.verify_request_cookies({SESSION_COOKIE: cookie}) == "owner@zaum.local"
    assert signin.verify_session_cookie(cookie + "x") is None
    assert signin.verify_session_cookie(signin.mint_session_cookie(ttl_s=60, now=now - 120)) is None
    # Another process has another key, so a restart ends every session.
    assert TokenSignIn(owner_login="owner@zaum.local", origin=ORIGIN).verify_session_cookie(cookie) is None
    assert TokenSignIn(owner_login="other@zaum.local", origin=ORIGIN,
                       private_key=signin._private_key).verify_session_cookie(cookie) is None


def test_html_visit_shows_the_token_page_and_api_requests_stay_closed():
    with _client(_app()) as client:
        page = client.get("/", headers=HTML)
        assert page.status_code == 200
        assert 'action="/auth/token"' in page.text and "owner-token" in page.text
        assert page.headers["cache-control"] == "no-store"

        assert client.get("/", headers=JSON).status_code == 401
        assert client.get("/v1/console", headers=JSON).status_code == 401
        assert client.get("/v1/console", headers=HTML).status_code == 401


def test_wrong_token_is_refused_without_a_cookie():
    with _client(_app()) as client:
        for body in ("token=not-the-token", "token=", "other=1", "token=%FF"):
            refused = client.post("/auth/token", headers=FORM, content=body)
            assert refused.status_code == 401, body
            assert "not the owner token" in refused.text
            assert SESSION_COOKIE not in refused.cookies
        assert OWNER_TOKEN not in refused.text


def test_correct_token_starts_a_session_that_the_api_accepts():
    with _client(_app()) as client:
        signed_in = client.post("/auth/token", headers=FORM, content="token=" + OWNER_TOKEN, follow_redirects=False)
        assert signed_in.status_code == 303 and signed_in.headers["location"] == "/"
        set_cookie = signed_in.headers["set-cookie"]
        assert "HttpOnly" in set_cookie and "SameSite=lax" in set_cookie
        assert OWNER_TOKEN not in set_cookie

        cookie = signed_in.cookies[SESSION_COOKIE]
        assert client.app.state.token_signin.verify_session_cookie(cookie) == "owner@zaum.local"
        # The cookie authenticates: the pairing route answers where it refused before.
        client.cookies.set(SESSION_COOKIE, cookie)
        assert client.get("/v1/owner/pairing-qr", headers=JSON).status_code == 200

        signed_out = client.post("/auth/logout", headers={"Host": "localhost:8000", "Origin": ORIGIN})
        assert signed_out.status_code == 200
        assert SESSION_COOKIE in signed_out.headers["set-cookie"]


def test_sign_in_from_a_foreign_origin_is_refused():
    with _client(_app()) as client:
        foreign = client.post("/auth/token", headers={**FORM, "Origin": "https://evil.example"},
                              content="token=" + OWNER_TOKEN)
        assert foreign.status_code == 403
        assert SESSION_COOKIE not in foreign.cookies


def test_oversized_body_is_refused():
    with _client(_app()) as client:
        assert client.post("/auth/token", headers=FORM, content="token=" + "a" * 5000).status_code == 413


def test_route_is_absent_when_token_sign_in_is_off():
    with _client(_app(token_signin=False)) as client:
        assert client.post("/auth/token", headers=FORM, content="token=" + OWNER_TOKEN).status_code == 404
        assert client.get("/", headers=HTML).status_code == 401
