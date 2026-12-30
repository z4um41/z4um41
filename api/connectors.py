"""Generic OAuth & Outside Connector Hub backed by encrypted credential custody."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

import httpx

from .custody import CredentialPut, CustodyStore
from .problems import Failure

STATE_TTL_S = 600


@dataclass(frozen=True)
class ConnectorSpec:
    id: str
    name: str
    description: str
    kind: str  # "oauth" | "credentials"
    being: str
    credential_name: str
    provider: str
    authorize_url: str = ""
    token_url: str = ""
    scopes: tuple[str, ...] = ()
    client_id_env: str = ""
    client_secret_env: str = ""
    extra_auth_params: tuple[tuple[str, str], ...] = ()
    use_pkce: bool = True
    wired: bool = True


CONNECTORS: dict[str, ConnectorSpec] = {
    "google": ConnectorSpec(
        id="google",
        name="Google Workspace",
        description="Gmail & Google Calendar (offline refresh token in encrypted custody)",
        kind="oauth",
        being="google",
        credential_name="google-oauth",
        provider="google",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=(
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/calendar.readonly",
            "https://www.googleapis.com/auth/calendar.events",
        ),
        client_id_env="GOOGLE_OAUTH_CLIENT_ID",
        client_secret_env="GOOGLE_OAUTH_CLIENT_SECRET",
        extra_auth_params=(("access_type", "offline"), ("prompt", "consent")),
        use_pkce=True,
    ),
    "github": ConnectorSpec(
        id="github",
        name="GitHub",
        description="Repositories, issues, and pull requests",
        kind="oauth",
        being="prime",
        credential_name="github-oauth",
        provider="github",
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        scopes=("repo", "read:user"),
        client_id_env="GITHUB_OAUTH_CLIENT_ID",
        client_secret_env="GITHUB_OAUTH_CLIENT_SECRET",
        use_pkce=False,
    ),
    "slack": ConnectorSpec(
        id="slack",
        name="Slack",
        description="Workspace DMs, mentions, and draft approval buttons",
        kind="oauth",
        being="slack",
        credential_name="slack-oauth",
        provider="slack",
        authorize_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",
        scopes=("chat:write", "im:history", "im:read", "im:write"),
        client_id_env="SLACK_OAUTH_CLIENT_ID",
        client_secret_env="SLACK_OAUTH_CLIENT_SECRET",
        use_pkce=False,
    ),
    "notion": ConnectorSpec(
        id="notion",
        name="Notion",
        description="Workspace pages, docs, and databases",
        kind="oauth",
        being="prime",
        credential_name="notion-oauth",
        provider="notion",
        authorize_url="https://api.notion.com/v1/oauth/authorize",
        token_url="https://api.notion.com/v1/oauth/token",
        scopes=(),
        client_id_env="NOTION_OAUTH_CLIENT_ID",
        client_secret_env="NOTION_OAUTH_CLIENT_SECRET",
        extra_auth_params=(("owner", "user"),),
        use_pkce=False,
    ),
    "granola": ConnectorSpec(
        id="granola",
        name="Granola Notes",
        description="Meeting transcripts and notes",
        kind="oauth",
        being="prime",
        credential_name="granola-oauth",
        provider="granola",
        authorize_url="https://mcp.granola.ai/oauth/authorize",
        token_url="https://mcp.granola.ai/oauth/token",
        scopes=("notes:read",),
        client_id_env="GRANOLA_OAUTH_CLIENT_ID",
        client_secret_env="GRANOLA_OAUTH_CLIENT_SECRET",
        use_pkce=True,
    ),
    "mcp": ConnectorSpec(
        id="mcp",
        name="Custom MCP Server",
        description="Connect any internal or third-party Model Context Protocol server",
        kind="credentials",
        being="prime",
        credential_name="mcp-server-config",
        provider="mcp",
    ),
    "imap": ConnectorSpec(
        id="imap",
        name="Email (IMAP / SMTP)",
        description="Standard mailbox credentials stored in encrypted custody",
        kind="credentials",
        being="imap",
        credential_name="imap-credentials",
        provider="imap",
    ),
    "twilio": ConnectorSpec(
        id="twilio",
        name="Twilio (POTS / SMS)",
        description="Phone number & SMS gateway for non-smartphone voice and payphone access",
        kind="credentials",
        being="face",
        credential_name="twilio-credentials",
        provider="twilio",
    ),
    "1password": ConnectorSpec(
        id="1password",
        name="1Password Vault",
        description="Scoped credential broker (not yet wired to a live route; raw secrets never enter LLM context)",
        kind="credentials",
        being="prime",
        credential_name="1password-vault",
        provider="1password",
        wired=False,
    ),
    "bitwarden": ConnectorSpec(
        id="bitwarden",
        name="Bitwarden CLI (bw serve)",
        description="Scoped credential broker for a local `bw serve` API (not yet wired to a live route; raw secrets never enter LLM context)",
        kind="credentials",
        being="prime",
        credential_name="bitwarden-vault",
        provider="bitwarden",
        wired=False,
    ),
    "openrouter": ConnectorSpec(
        id="openrouter",
        name="OpenRouter (OAuth PKCE)",
        description="One-click connect for Gemini, DeepSeek, Kimi, Qwen, Claude, and GPT (no manual API key)",
        kind="oauth",
        being="face",
        credential_name="inference-openrouter-key",
        provider="openrouter",
        authorize_url="https://openrouter.ai/auth",
        token_url="https://openrouter.ai/api/v1/auth/keys",
        scopes=(),
        client_id_env="OPENROUTER_OAUTH_CLIENT_ID",
        client_secret_env="OPENROUTER_OAUTH_CLIENT_SECRET",
        use_pkce=True,
    ),
}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64url(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _pkce_challenge(verifier: str) -> str:
    return _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def sign_state(payload: dict[str, Any], signing_key: bytes) -> str:
    body = _b64url(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    sig = _b64url(hmac.new(signing_key, body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_state(state: str, signing_key: bytes, *, now: float | None = None) -> dict[str, Any]:
    if "." not in state:
        raise Failure(400, "invalid-oauth-state", "Malformed OAuth state parameter")
    body, sig = state.split(".", 1)
    expected = _b64url(hmac.new(signing_key, body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        raise Failure(400, "invalid-oauth-state", "Invalid OAuth state signature")
    try:
        payload = json.loads(_unb64url(body).decode("utf-8"))
    except Exception:
        raise Failure(400, "invalid-oauth-state", "Corrupt OAuth state payload") from None
    ts = now if now is not None else time.time()
    if float(payload.get("exp", 0)) < ts:
        raise Failure(400, "expired-oauth-state", "OAuth sign-in session expired; please try again")
    return payload


def _oauth_env(spec: ConnectorSpec, env: Mapping[str, str] | None = None) -> tuple[str, str, list[str]]:
    src = env if env is not None else os.environ
    missing: list[str] = []
    cid = src.get(spec.client_id_env, "").strip() if spec.client_id_env else ""
    csec = src.get(spec.client_secret_env, "").strip() if spec.client_secret_env else ""
    if spec.kind == "oauth":
        if not cid:
            missing.append(spec.client_id_env)
        if not csec:
            missing.append(spec.client_secret_env)
    return cid, csec, missing


async def list_connectors(
    custody_store: CustodyStore | None,
    *,
    env: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    creds = await custody_store.list_credentials(None) if custody_store is not None else []
    by_key = {(c["being"], c["name"]): c for c in creds}
    items: list[dict[str, Any]] = []
    for spec in CONNECTORS.values():
        _, _, missing = _oauth_env(spec, env)
        cred = by_key.get((spec.being, spec.credential_name))
        items.append({
            "id": spec.id,
            "name": spec.name,
            "description": spec.description,
            "kind": spec.kind,
            "configured": spec.wired and ((spec.kind != "oauth") or (len(missing) == 0)),
            "missing_env": missing,
            "connected": cred is not None,
            "version": cred["version"] if cred else None,
            "updated_at": cred["created_at"] if cred else None,
        })
    return items


def start_connect(
    connector_id: str,
    *,
    callback_url: str,
    signing_key: bytes,
    return_scheme: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    spec = CONNECTORS.get(connector_id)
    if spec is None:
        raise Failure(404, "unknown-connector", f"Unknown connector: {connector_id}")
    if spec.kind != "oauth":
        raise Failure(400, "connector-not-oauth", f"Connector '{connector_id}' uses direct credentials, not OAuth")
    cid, _, missing = _oauth_env(spec, env)
    if missing:
        raise Failure(
            400,
            "connector-unconfigured",
            f"{spec.name} OAuth is not configured on this server (missing {', '.join(missing)})",
        )

    verifier = _b64url(secrets.token_bytes(32)) if spec.use_pkce else ""
    payload: dict[str, Any] = {
        "cid": spec.id,
        "nonce": secrets.token_hex(8),
        "exp": int(time.time()) + STATE_TTL_S,
    }
    if verifier:
        payload["cv"] = verifier
    if return_scheme and return_scheme.replace("-", "").isalnum():
        payload["ret"] = return_scheme

    state = sign_state(payload, signing_key)
    params: list[tuple[str, str]] = [
        ("client_id", cid),
        ("redirect_uri", callback_url),
        ("response_type", "code"),
        ("scope", " ".join(spec.scopes)),
        ("state", state),
    ]
    if verifier:
        params.append(("code_challenge", _pkce_challenge(verifier)))
        params.append(("code_challenge_method", "S256"))
    params.extend(spec.extra_auth_params)

    return {
        "connector_id": spec.id,
        "authorize_url": f"{spec.authorize_url}?{urlencode(params)}",
        "callback_url": callback_url,
    }


async def finish_callback(
    connector_id: str,
    *,
    code: str,
    state: str,
    callback_url: str,
    custody_store: CustodyStore | None,
    signing_key: bytes,
    env: Mapping[str, str] | None = None,
    http_post: Callable[[str, dict[str, str], dict[str, str]], Any] | None = None,
) -> dict[str, Any]:
    spec = CONNECTORS.get(connector_id)
    if spec is None or spec.kind != "oauth":
        raise Failure(404, "unknown-connector", f"Unknown OAuth connector: {connector_id}")
    if custody_store is None:
        raise Failure(503, "custody-unavailable", "Credential custody is not configured on this server")

    state_payload = verify_state(state, signing_key)
    if state_payload.get("cid") != spec.id:
        raise Failure(400, "invalid-oauth-state", "OAuth state does not match connector")

    cid, csec, missing = _oauth_env(spec, env)
    if missing:
        raise Failure(400, "connector-unconfigured", f"Missing OAuth config: {', '.join(missing)}")

    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": callback_url,
        "client_id": cid,
        "client_secret": csec,
    }
    if state_payload.get("cv"):
        form["code_verifier"] = str(state_payload["cv"])

    headers = {"Accept": "application/json"}
    if http_post is not None:
        token_data = await http_post(spec.token_url, form, headers)
    else:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(spec.token_url, data=form, headers=headers)
            if resp.status_code >= 400:
                raise Failure(502, "oauth-exchange-failed", f"Token exchange failed ({resp.status_code})")
            token_data = resp.json()

    if token_data.get("error"):
        raise Failure(400, "oauth-exchange-error", str(token_data.get("error_description") or token_data["error"]))

    access_token = token_data.get("access_token") or (token_data.get("authed_user") or {}).get("access_token")
    refresh_token = token_data.get("refresh_token") or ""
    if not access_token and not refresh_token:
        raise Failure(502, "oauth-exchange-empty", "OAuth provider returned no access or refresh token")

    existing = await custody_store.list_credentials(spec.being)
    cur = next((c for c in existing if c["name"] == spec.credential_name), None)
    expected_version = cur["version"] if cur is not None else None

    secret_value: dict[str, Any] = {
        "client_id": cid,
        "client_secret": csec,
        "access_token": access_token or "",
        "refresh_token": refresh_token,
        "scope": token_data.get("scope", " ".join(spec.scopes)),
    }
    put_res = await custody_store.put_credential(
        spec.being,
        spec.credential_name,
        CredentialPut(
            operation=f"oauth-{spec.id}-{secrets.token_hex(8)}",
            provider=spec.provider,
            kind="oauth_refresh" if refresh_token else "oauth_token",
            value=secret_value,
            authorization=[],
            expected_version=expected_version,
        ),
    )
    return {
        "connector_id": spec.id,
        "name": spec.name,
        "status": "connected",
        "version": put_res["version"],
        "return_scheme": state_payload.get("ret"),
    }


async def disconnect_connector(connector_id: str, custody_store: CustodyStore | None) -> dict[str, Any]:
    spec = CONNECTORS.get(connector_id)
    if spec is None:
        raise Failure(404, "unknown-connector", f"Unknown connector: {connector_id}")
    if custody_store is None:
        raise Failure(503, "custody-unavailable", "Credential custody is not configured on this server")
    removed = await custody_store.delete_credential(spec.being, spec.credential_name)
    return {"connector_id": spec.id, "disconnected": removed}
