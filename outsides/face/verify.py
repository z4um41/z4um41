"""Thin async adapter for Twilio Verify v2 (turnkey SMS/voice/email/WhatsApp OTP checks).

Delegates OTP generation, expiry, rate limiting, fraud guard, and carrier delivery
to Twilio Verify instead of reimplementing verification codes locally. Errors never
echo Twilio credentials or upstream response bodies.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Mapping

import httpx

TWILIO_VERIFY_BASE_URL = "https://verify.twilio.com/v2/Services"
ALLOWED_CHANNELS = frozenset({"sms", "call", "email", "whatsapp"})


class VerifyError(RuntimeError):
    """Raised when a Twilio Verify request fails or receives invalid input."""


@dataclass(frozen=True)
class VerifyResult:
    """Normalized response from Twilio Verify v2."""

    to: str
    channel: str
    status: str
    sid: str = ""
    approved: bool = False


def _normalize_code(code: str) -> str:
    """Strip surrounding/inter-digit whitespace and dashes from a verification code."""
    return "".join(ch for ch in (code or "").strip() if ch not in " \t\n\r-")


class TwilioVerifyClient:
    """Minimal async REST client for Twilio Verify v2 (`Verifications` / `VerificationCheck`)."""

    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str,
        service_sid: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self._account_sid = (account_sid or "").strip()
        self._auth_token = (auth_token or "").strip()
        self._service_sid = (service_sid or "").strip()
        if not self._account_sid or not self._auth_token or not self._service_sid:
            raise ValueError(
                "TwilioVerifyClient requires account_sid, auth_token, and service_sid"
            )
        self._transport = transport
        self._timeout_s = timeout_s

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> TwilioVerifyClient | None:
        src = env if env is not None else os.environ
        account_sid = src.get("TWILIO_ACCOUNT_SID", "").strip()
        auth_token = src.get("TWILIO_AUTH_TOKEN", "").strip()
        service_sid = src.get("TWILIO_VERIFY_SERVICE_SID", "").strip()
        if not (account_sid and auth_token and service_sid):
            return None
        return cls(
            account_sid=account_sid,
            auth_token=auth_token,
            service_sid=service_sid,
            transport=transport,
        )

    async def _post_form(self, endpoint: str, data: dict[str, str]) -> dict[str, object]:
        url = f"{TWILIO_VERIFY_BASE_URL}/{self._service_sid}/{endpoint}"
        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=self._timeout_s,
                auth=(self._account_sid, self._auth_token),
            ) as client:
                resp = await client.post(url, data=data)
        except httpx.HTTPError as exc:
            raise VerifyError(f"Twilio Verify request failed ({type(exc).__name__})") from None
        if resp.status_code >= 400:
            raise VerifyError(f"Twilio Verify returned HTTP {resp.status_code}")
        try:
            payload = resp.json()
        except ValueError:
            raise VerifyError("Twilio Verify returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise VerifyError("Twilio Verify returned unexpected payload")
        return payload

    async def start_verification(
        self,
        to: str,
        *,
        channel: str = "sms",
        locale: str | None = None,
    ) -> VerifyResult:
        """Initiate a verification challenge via SMS, call, email, or WhatsApp."""
        target = (to or "").strip()
        chan = (channel or "").strip().lower()
        if not target:
            raise VerifyError("Verification target 'to' is required")
        if chan not in ALLOWED_CHANNELS:
            raise VerifyError(f"Unsupported verification channel '{chan}'")
        data: dict[str, str] = {"To": target, "Channel": chan}
        if locale and locale.strip():
            data["Locale"] = locale.strip()
        payload = await self._post_form("Verifications", data)
        status = str(payload.get("status") or "").strip().lower()
        return VerifyResult(
            to=str(payload.get("to") or target),
            channel=str(payload.get("channel") or chan),
            status=status,
            sid=str(payload.get("sid") or ""),
            approved=(status == "approved"),
        )

    async def check_verification(self, to: str, code: str) -> VerifyResult:
        """Validate a user-provided verification code against Twilio Verify."""
        target = (to or "").strip()
        normalized = _normalize_code(code)
        if not target:
            raise VerifyError("Verification target 'to' is required")
        if not normalized:
            raise VerifyError("Verification code is required")
        payload = await self._post_form(
            "VerificationCheck",
            {"To": target, "Code": normalized},
        )
        status = str(payload.get("status") or "").strip().lower()
        return VerifyResult(
            to=str(payload.get("to") or target),
            channel=str(payload.get("channel") or ""),
            status=status,
            sid=str(payload.get("sid") or ""),
            approved=(status == "approved"),
        )
