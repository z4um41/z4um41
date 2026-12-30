"""Minimal Google OIDC Sign-In for the Owner Console (zero static owner tokens in browser).

Uses an ephemeral in-RAM Ed25519 signing key for short-lived owner session cookies
(`zaum_owner_session`). Tokens rotate automatically on server restart.
"""
from __future__ import annotations

import os
import secrets
import time
from typing import Mapping
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from starlette.responses import HTMLResponse

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SESSION_COOKIE = "zaum_owner_session"
STATE_COOKIE = "zaum_sso_state"
SESSION_TTL_S = 86400  # 24 hours


class OwnerSSO:
    """Google OIDC authorization-code + verified ID-token session authority."""

    ISSUER = "zaum-owner-sso"
    AUDIENCE = "zaum-owner-console"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        allowed_emails: set[str],
        origin: str,
        private_key: Ed25519PrivateKey | None = None,
    ) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.allowed_emails = {e.strip().lower() for e in allowed_emails if e.strip()}
        self.origin = origin.rstrip("/")
        self._private_key = private_key or Ed25519PrivateKey.generate()
        self._public_key = self._private_key.public_key()

    @classmethod
    def from_env(cls, *, origin: str, fallback_email: str = "") -> OwnerSSO | None:
        cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
        csec = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        if not cid or not csec:
            return None
        raw_allowed = os.environ.get("ZAUM_OWNER_SSO_EMAILS", "").strip()
        if raw_allowed:
            emails = {e.strip().lower() for e in raw_allowed.split(",") if e.strip()}
        elif fallback_email and "@" in fallback_email:
            emails = {fallback_email.strip().lower()}
        else:
            emails = set()
        if not emails:
            return None
        return cls(
            client_id=cid,
            client_secret=csec,
            allowed_emails=emails,
            origin=origin,
        )

    @property
    def redirect_uri(self) -> str:
        return f"{self.origin}/auth/callback"

    def build_login_url(self, *, state: str) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def new_state(self) -> str:
        return secrets.token_urlsafe(24)

    def mint_session_cookie(self, email: str, *, ttl_s: int = SESSION_TTL_S, now: int | None = None) -> str:
        ts = int(time.time()) if now is None else int(now)
        claims = {
            "iss": self.ISSUER,
            "aud": self.AUDIENCE,
            "sub": email.strip().lower(),
            "iat": ts,
            "exp": ts + max(60, int(ttl_s)),
        }
        return jwt.encode(claims, self._private_key, algorithm="EdDSA")

    def verify_session_cookie(self, token: str | None) -> str | None:
        clean = (token or "").strip()
        if not clean:
            return None
        try:
            claims = jwt.decode(
                clean,
                self._public_key,
                algorithms=["EdDSA"],
                issuer=self.ISSUER,
                audience=self.AUDIENCE,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError:
            return None
        email = str(claims.get("sub") or "").strip().lower()
        if not email or email not in self.allowed_emails:
            return None
        return email

    def verify_request_cookies(self, cookies: Mapping[str, str]) -> str | None:
        return self.verify_session_cookie(cookies.get(SESSION_COOKIE))

    async def exchange_and_verify(self, code: str) -> str:
        """Exchange authorization code with Google and return verified allowed owner email."""
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "redirect_uri": self.redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            resp.raise_for_status()
            id_tok = (resp.json() or {}).get("id_token") or ""
        if not id_tok:
            raise PermissionError("Google token response did not include an id_token")
        id_info = google_id_token.verify_oauth2_token(
            id_tok,
            google_requests.Request(),
            audience=self.client_id,
        )
        if not id_info.get("email_verified"):
            raise PermissionError("Google account email is not verified")
        email = str(id_info.get("email") or "").strip().lower()
        if email not in self.allowed_emails:
            raise PermissionError("This Google account is not authorized as owner for this installation")
        return email


class TokenSignIn:
    """Browser session for an installation whose owner authenticates with the owner token.

    A browser cannot send an `Authorization` header on a page visit. The owner pastes the
    token once, and this class issues a signed session cookie in its place. The signing key
    lives in memory, so every session ends when the API restarts.
    """

    ISSUER = "zaum-owner-token"
    AUDIENCE = "zaum-owner-console"

    def __init__(self, *, owner_login: str, origin: str, private_key: Ed25519PrivateKey | None = None) -> None:
        if not owner_login.strip():
            raise ValueError("token sign-in requires the owner login")
        self.owner_login = owner_login.strip()
        self.origin = origin.rstrip("/")
        self._private_key = private_key or Ed25519PrivateKey.generate()
        self._public_key = self._private_key.public_key()

    def mint_session_cookie(self, *, ttl_s: int = SESSION_TTL_S, now: int | None = None) -> str:
        ts = int(time.time()) if now is None else int(now)
        claims = {"iss": self.ISSUER, "aud": self.AUDIENCE, "sub": self.owner_login,
                  "iat": ts, "exp": ts + max(60, int(ttl_s))}
        return jwt.encode(claims, self._private_key, algorithm="EdDSA")

    def verify_session_cookie(self, token: str | None) -> str | None:
        clean = (token or "").strip()
        if not clean:
            return None
        try:
            claims = jwt.decode(clean, self._public_key, algorithms=["EdDSA"], issuer=self.ISSUER,
                                audience=self.AUDIENCE, options={"require": ["exp", "iat", "sub", "iss", "aud"]})
        except jwt.PyJWTError:
            return None
        return self.owner_login if claims.get("sub") == self.owner_login else None

    def verify_request_cookies(self, cookies: Mapping[str, str]) -> str | None:
        return self.verify_session_cookie(cookies.get(SESSION_COOKIE))


def render_token_login_html(*, error: str | None = None, status_code: int = 200) -> HTMLResponse:
    err_html = ""
    if error:
        safe = error.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        err_html = f'<div class="err">{safe}</div>'
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in</title>
<style>
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0b0e14; color:#e6edf3; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  .card {{ background:#161b22; border:1px solid #30363d; border-radius:12px; padding:32px;
          max-width:380px; width:90%; text-align:center; }}
  h1 {{ font-size:16px; letter-spacing:.08em; margin:0 0 8px; }}
  p {{ color:#8b949e; font-size:13px; margin:0 0 18px; line-height:1.5; }}
  code {{ color:#e6edf3; font-size:12px; }}
  input {{ width:100%; box-sizing:border-box; background:#0b0e14; color:#e6edf3; border:1px solid #30363d;
          border-radius:8px; padding:10px; font-size:14px; margin-bottom:14px; }}
  button {{ background:#1f6feb; color:#fff; border:0; padding:10px 18px; border-radius:8px;
           font-weight:600; font-size:14px; cursor:pointer; }}
  button:hover {{ background:#388bfd; }}
  .err {{ background:#3d1f24; border:1px solid #f85149; color:#ffa198; font-size:12px;
         border-radius:8px; padding:10px; margin-bottom:16px; }}
</style>
</head>
<body>
  <form class="card" method="post" action="/auth/token" autocomplete="off">
    <h1>OWNER CONSOLE</h1>
    <p>Paste the owner token. On a local stack it is in
       <code>.zaum-data/credentials/owner-token</code>.</p>
    {err_html}
    <input type="password" name="token" aria-label="Owner token" required autofocus>
    <button type="submit">Sign in</button>
  </form>
</body>
</html>"""
    return HTMLResponse(
        html,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
        },
    )


def render_login_html(*, error: str | None = None) -> HTMLResponse:
    err_html = ""
    if error:
        safe = error.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        err_html = f'<div class="err">{safe}</div>'
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in</title>
<style>
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0b0e14; color:#e6edf3; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  .card {{ background:#161b22; border:1px solid #30363d; border-radius:12px; padding:32px;
          max-width:340px; width:90%; text-align:center; }}
  h1 {{ font-size:16px; letter-spacing:.08em; margin:0 0 8px; }}
  p {{ color:#8b949e; font-size:13px; margin:0 0 22px; }}
  a.btn {{ display:inline-block; background:#1f6feb; color:#fff; text-decoration:none;
          padding:10px 18px; border-radius:8px; font-weight:600; font-size:14px; }}
  a.btn:hover {{ background:#388bfd; }}
  .err {{ background:#3d1f24; border:1px solid #f85149; color:#ffa198; font-size:12px;
         border-radius:8px; padding:10px; margin-bottom:16px; }}
</style>
</head>
<body>
  <div class="card">
    <h1>OWNER CONSOLE</h1>
    <p>Sign in with your authorized Google account.</p>
    {err_html}
    <a class="btn" href="/auth/login">Sign in with Google</a>
  </div>
</body>
</html>"""
    return HTMLResponse(
        html,
        status_code=200,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'",
        },
    )
