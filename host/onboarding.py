"""Live phone-to-phone onboarding coordinator for isolated personal ZAUM stacks."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from xml.sax.saxutils import escape

from .provisioner import PersonProvisioner
from .store import HostStore


class OnboardingError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _derive_person_id(caller_name: str, store: HostStore) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", caller_name.lower()).strip("_") or "friend"
    if not slug[0].isalpha():
        slug = "p_" + slug
    base = slug[:16].rstrip("_")
    for _ in range(16):
        candidate = f"{base}_{secrets.token_hex(3)}"[:24]
        if store.get_person(candidate) is None:
            return candidate
    raise RuntimeError("Failed to allocate unique person_id")


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class OnboardingCoordinator:
    """Orchestrates live voice call handoffs into freshly provisioned personal ZAUM stacks."""

    def __init__(
        self,
        store: HostStore,
        provisioner: PersonProvisioner,
        *,
        public_host_url: str = "https://host.zaum.local",
        ttl_s: int = 900,
    ):
        self.store = store
        self.provisioner = provisioner
        self.public_host_url = public_host_url.rstrip("/")
        self.ttl_s = ttl_s

    def start_phone_onboarding(
        self,
        *,
        caller_name: str,
        caller_phone: str | None = None,
        invited_by: str,
    ) -> dict[str, Any]:
        person_id = _derive_person_id(caller_name, self.store)
        person = self.provisioner.provision_person(
            person_id,
            display_name=caller_name,
            invited_by=invited_by,
        )
        session_id = f"onb_{secrets.token_hex(8)}"
        onboarding_token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(seconds=self.ttl_s)).isoformat()

        self.store.create_session(
            session_id=session_id,
            person_id=person_id,
            caller_name=caller_name,
            caller_phone=caller_phone,
            invited_by=invited_by,
            token_sha256=_sha256_hex(onboarding_token),
            expires_at=expires_at,
            created_at=now.isoformat(),
        )

        face_url = f"http://localhost:{person['face_port']}"
        api_url = f"http://localhost:{person['api_port']}"
        ws_scheme = "wss" if self.public_host_url.startswith("https://") else "ws"
        stream_url = f"{ws_scheme}://localhost:{person['face_port']}/twilio/media-stream"
        greeting = (
            f"Hi {caller_name}, welcome to your own private ZAUM. "
            f"This assistant and database are completely separate and isolated from {invited_by}'s ZAUM. "
            "Say what you'd like to set up first."
        )
        transfer_twiml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f"<Response><Say>{escape(greeting)}</Say>"
            f"<Connect><Stream url=\"{escape(stream_url)}\"/></Connect></Response>"
        )
        return {
            "session_id": session_id,
            "person_id": person_id,
            "face_url": face_url,
            "api_url": api_url,
            "web_claim_url": f"{self.public_host_url}/v1/host/onboarding/sessions/{session_id}/claim",
            "transfer_twiml_url": f"{self.public_host_url}/v1/host/onboarding/sessions/{session_id}/twiml",
            "transfer_twiml": transfer_twiml,
            "onboarding_token": onboarding_token,
            "face_greeting": greeting,
            "expires_at": expires_at,
        }

    def _validate_open_session(self, session_id: str) -> dict[str, Any]:
        sess = self.store.get_session(session_id)
        if sess is None:
            raise OnboardingError(404, f"Onboarding session {session_id!r} not found")
        if sess["claimed_at"] is not None:
            raise OnboardingError(409, f"Onboarding session {session_id!r} has already been claimed")
        exp = datetime.fromisoformat(sess["expires_at"])
        if datetime.now(timezone.utc) >= exp:
            raise OnboardingError(410, f"Onboarding session {session_id!r} has expired")
        return sess

    def render_transfer_twiml(self, session_id: str) -> str:
        sess = self._validate_open_session(session_id)
        person = self.store.get_person(sess["person_id"])
        assert person is not None
        ws_scheme = "wss" if self.public_host_url.startswith("https://") else "ws"
        stream_url = f"{ws_scheme}://localhost:{person['face_port']}/twilio/media-stream"
        greeting = (
            f"Hi {sess['caller_name']}, welcome to your own private ZAUM. "
            f"This stack is isolated from {sess['invited_by']}."
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f"<Response><Say>{escape(greeting)}</Say>"
            f"<Connect><Stream url=\"{escape(stream_url)}\"/></Connect></Response>"
        )

    def claim_session(self, session_id: str, onboarding_token: str) -> dict[str, Any]:
        sess = self._validate_open_session(session_id)
        if not hmac.compare_digest(_sha256_hex(onboarding_token), sess["token_sha256"]):
            raise OnboardingError(403, "Invalid onboarding token")
        now_iso = datetime.now(timezone.utc).isoformat()
        if not self.store.mark_session_claimed(session_id, now_iso):
            raise OnboardingError(409, f"Onboarding session {session_id!r} has already been claimed")

        person_id = sess["person_id"]
        self.store.mark_person_claimed(person_id, now_iso)
        owner_token = self.provisioner.rotate_owner_token(person_id)
        person = self.store.get_person(person_id)
        assert person is not None
        return {
            "claimed": True,
            "person_id": person_id,
            "owner_token": owner_token,
            "console_url": f"http://localhost:{person['api_port']}/",
            "face_url": f"http://localhost:{person['face_port']}/",
            "export_url": f"{self.public_host_url}/v1/host/people/{person_id}/export-bundle",
        }
