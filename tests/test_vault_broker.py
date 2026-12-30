"""Tests for scoped vault credential broker and no-secret-in-LLM invariants."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from api.connectors import CONNECTORS
from api.vault_broker import (
    REDACTED,
    OnePasswordConnectBroker,
    SecretValue,
    VaultAccessDenied,
    VaultError,
    VaultGrant,
    VaultGrantStore,
    parse_op_ref,
    redact_secrets,
)


def test_secret_value_redacts_str_and_repr():
    raw = "super-sensitive-demo-value-123"
    secret = SecretValue(raw)
    assert str(secret) == REDACTED
    assert repr(secret) == REDACTED
    assert raw not in f"{secret}"
    assert secret.reveal() == raw


def test_redact_secrets_strips_raw_values():
    raw = "tok-fake-connect-token"
    msg = f"upstream failure with header Bearer {raw}"
    cleaned = redact_secrets(msg, [raw])
    assert raw not in cleaned
    assert REDACTED in cleaned


def test_parse_op_ref_validates_format():
    assert parse_op_ref("op://Personal/bank-item/password") == (
        "Personal",
        "bank-item",
        "password",
    )
    with pytest.raises(VaultError):
        parse_op_ref("Personal/bank-item/password")
    with pytest.raises(VaultError):
        parse_op_ref("op://Personal/only-two")


def test_1password_connector_registered_in_hub():
    spec = CONNECTORS["1password"]
    assert spec.kind == "credentials"
    assert spec.provider == "1password"
    assert spec.credential_name == "1password-vault"


def test_list_items_returns_opaque_metadata_only():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/vaults/vault-1/items"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "item-abc",
                    "title": "Example Bank",
                    "category": "LOGIN",
                    "fields": [{"id": "password", "value": "must-never-appear"}],
                }
            ],
        )

    broker = OnePasswordConnectBroker(
        base_url="https://connect.example.test",
        token="op-fake-token",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )
    items = asyncio.run(broker.list_items("vault-1"))
    assert len(items) == 1
    assert items[0].provider == "1password"
    assert items[0].label == "Example Bank"
    assert items[0].ref == "op://vault-1/item-abc/password"
    assert "must-never-appear" not in repr(items[0])


def test_resolve_secret_fails_closed_without_owner_approval_or_scope():
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500, text="should not be reached")

    broker = OnePasswordConnectBroker(
        base_url="https://connect.example.test",
        token="op-fake-token",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )
    grant = VaultGrant(
        connector_id="example-bank",
        item_ref="op://vault-1/item-abc/password",
        allowed_actions=("read_statements",),
    )

    with pytest.raises(VaultAccessDenied, match="owner approval"):
        asyncio.run(
            broker.resolve_secret(
                grant,
                requested_ref="op://vault-1/item-abc/password",
                action="read_statements",
                owner_approved=False,
            )
        )

    with pytest.raises(VaultAccessDenied, match="action"):
        asyncio.run(
            broker.resolve_secret(
                grant,
                requested_ref="op://vault-1/item-abc/password",
                action="change_password",
                owner_approved=True,
            )
        )

    with pytest.raises(VaultAccessDenied, match="not covered by grant"):
        asyncio.run(
            broker.resolve_secret(
                grant,
                requested_ref="op://vault-1/other-item/password",
                action="read_statements",
                owner_approved=True,
            )
        )

    assert not called


def test_resolve_secret_succeeds_when_approved_and_scoped():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/vaults/vault-1/items/item-abc"
        return httpx.Response(
            200,
            json={
                "id": "item-abc",
                "fields": [
                    {"id": "username", "label": "username", "value": "alice"},
                    {"id": "password", "label": "password", "value": "fake-resolved-pw"},
                ],
            },
        )

    broker = OnePasswordConnectBroker(
        base_url="https://connect.example.test",
        token="op-fake-token",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )
    grant = VaultGrant(
        connector_id="example-bank",
        item_ref="op://vault-1/item-abc/password",
        allowed_actions=("read_statements",),
    )

    secret = asyncio.run(
        broker.resolve_secret(
            grant,
            requested_ref="op://vault-1/item-abc/password",
            action="read_statements",
            owner_approved=True,
        )
    )
    assert isinstance(secret, SecretValue)
    assert str(secret) == REDACTED
    assert secret.reveal() == "fake-resolved-pw"


def test_http_error_does_not_leak_token_or_body():
    fake_token = "op-fake-secret-token-xyz"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"bad token {fake_token}")

    broker = OnePasswordConnectBroker(
        base_url="https://connect.example.test",
        token=fake_token,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(VaultError) as exc_info:
        asyncio.run(broker.list_items("vault-1"))
    assert fake_token not in str(exc_info.value)
    assert "HTTP 401" in str(exc_info.value)


def test_grant_store_persists_grants_enforces_step_up_and_audits_without_secrets(tmp_path):
    store = VaultGrantStore(tmp_path / "vault_grants.db")
    secret_pw = "fake-vault-pw-never-audited"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "item-abc",
                "fields": [{"id": "password", "label": "password", "value": secret_pw}],
            },
        )

    broker = OnePasswordConnectBroker(
        base_url="https://connect.example.test",
        token="op-fake-token",  # hygiene: allow
        transport=httpx.MockTransport(handler),
    )

    grant = store.grant_access(
        connector_id="example-bank",
        item_ref="op://vault-1/item-abc/password",
        allowed_actions=("read_statements", "submit_change"),
        step_up_actions=("submit_change",),
        granted_by="owner",
    )
    assert len(store.list_grants(connector_id="example-bank")) == 1

    # Standard scoped read works without step-up
    secret = asyncio.run(
        store.resolve_with_grant(
            broker,
            grant.grant_id,
            requested_ref="op://vault-1/item-abc/password",
            action="read_statements",
            owner_approved=True,
        )
    )
    assert secret.reveal() == secret_pw

    # High-impact action requires step-up approval
    with pytest.raises(VaultAccessDenied, match="step-up approval"):
        asyncio.run(
            store.resolve_with_grant(
                broker,
                grant.grant_id,
                requested_ref="op://vault-1/item-abc/password",
                action="submit_change",
                owner_approved=True,
                step_up_confirmed=False,
            )
        )

    # High-impact action succeeds once step-up is confirmed
    secret2 = asyncio.run(
        store.resolve_with_grant(
            broker,
            grant.grant_id,
            requested_ref="op://vault-1/item-abc/password",
            action="submit_change",
            owner_approved=True,
            step_up_confirmed=True,
        )
    )
    assert str(secret2) == REDACTED

    # Revoking blocks subsequent resolutions
    assert store.revoke_grant(grant.grant_id) is True
    assert store.list_grants(connector_id="example-bank") == []
    with pytest.raises(VaultAccessDenied, match="revoked"):
        asyncio.run(
            store.resolve_with_grant(
                broker,
                grant.grant_id,
                requested_ref="op://vault-1/item-abc/password",
                action="read_statements",
                owner_approved=True,
            )
        )

    # Audit trail records outcomes without ever storing the secret
    audits = store.list_audit(grant_id=grant.grant_id)
    assert [a.outcome for a in audits] == ["denied", "allowed", "denied", "allowed"]
    assert all(secret_pw not in repr(a) for a in audits)
