"""Google OAuth token management backed strictly by Zaum API credential custody."""
from __future__ import annotations

import time
from typing import Any, Callable

from outsides.common import ZaumOutsideClient
from .http import request

TOKEN_URL = "https://oauth2.googleapis.com/token"


class CustodyAccess:
    """Releases Google OAuth secrets on demand from Zaum custody without storing tokens on disk."""

    def __init__(
        self,
        client: ZaumOutsideClient,
        *,
        credential_name: str = "google-oauth",
        timeout_s: float = 15.0,
        http_request: Callable[..., dict[str, Any]] = request,
    ):
        self.client = client
        self.credential_name = credential_name
        self.timeout_s = timeout_s
        self.http_request = http_request
        self._access_token: str | None = None
        self._until: float = 0.0
        self._version: int | None = None

    @property
    def credential_version(self) -> int | None:
        return self._version

    async def store_oauth_credential(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        authorization: list[str] | None = None,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        meta = await self.client.put_credential(
            self.credential_name,
            provider="google",
            kind="oauth_refresh",
            value={"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token},
            authorization=authorization or [],
            expected_version=expected_version,
        )
        self._version = meta["version"]
        return meta

    async def get_access_token(self) -> str:
        if self._access_token is not None and time.time() < self._until:
            return self._access_token
        rel = await self.client.release_credential(self.credential_name)
        self._version = rel["version"]
        secret = rel["value"]
        reply = self.http_request(
            "POST",
            TOKEN_URL,
            timeout=self.timeout_s,
            form={
                "grant_type": "refresh_token",
                "refresh_token": secret["refresh_token"],
                "client_id": secret["client_id"],
                "client_secret": secret["client_secret"],
            },
        )
        self._access_token = reply["access_token"]
        self._until = time.time() + int(reply.get("expires_in", 3600)) - 60
        return self._access_token
