"""Voice onboarding handoff protocol (standalone 501 vs Milestone 2 host control plane)."""
from __future__ import annotations

from typing import Any, Protocol

import httpx


class HandoffNotConfiguredError(RuntimeError):
    """Raised when phone-to-phone person provisioning is called in standalone single-user mode."""


class OnboardingHandoffHook(Protocol):
    async def request_new_person_stack(
        self,
        *,
        caller_name: str,
        caller_phone: str | None = None,
        invited_by: str,
    ) -> dict[str, Any]:
        ...


class StandaloneHandoff:
    """Default hook in single-user mode; fails loudly instead of inventing host infrastructure."""

    async def request_new_person_stack(
        self,
        *,
        caller_name: str,
        caller_phone: str | None = None,
        invited_by: str,
    ) -> dict[str, Any]:
        raise HandoffNotConfiguredError(
            "Multi-person host provisioning is not enabled on this standalone Face instance"
        )


class HostControlPlaneHandoff:
    """HTTP client calling the remote ZAUM Host Control Plane (zero local host imports)."""

    def __init__(
        self,
        host_url: str,
        admin_token: str,
        *,
        http: httpx.AsyncClient | None = None,
        timeout_s: float = 30.0,
    ):
        self.host_url = host_url.rstrip("/")
        self.admin_token = admin_token
        self._http = http
        self.timeout_s = timeout_s

    async def request_new_person_stack(
        self,
        *,
        caller_name: str,
        caller_phone: str | None = None,
        invited_by: str,
    ) -> dict[str, Any]:
        payload = {"caller_name": caller_name, "caller_phone": caller_phone, "invited_by": invited_by}
        headers = {"Authorization": f"Bearer {self.admin_token}"}
        if self._http is not None:
            res = await self._http.post(
                f"{self.host_url}/v1/host/onboarding/sessions",
                headers=headers,
                json=payload,
                timeout=self.timeout_s,
            )
        else:
            async with httpx.AsyncClient(trust_env=False, timeout=self.timeout_s) as client:
                res = await client.post(
                    f"{self.host_url}/v1/host/onboarding/sessions",
                    headers=headers,
                    json=payload,
                )
        if res.status_code >= 400:
            raise RuntimeError(f"Host onboarding handoff failed ({res.status_code}): {res.text}")
        return res.json()

