"""Corporate Prime-to-Prime Matrix message approval broker (company-agnostic)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import unicodedata
import uuid
from typing import Any, Callable, Mapping, Sequence


class PrimeMessageApprovalError(ValueError):
    """Raised when a Prime-to-Prime message draft or approval fails policy."""


_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:xox[a-z]-|ghp_|gho_|github_pat_|sk-[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16})"),
    re.compile(r"^[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}$"),
)
_EMAIL_RE = re.compile(r"^[a-z0-9][a-z0-9._+-]*@[a-z0-9][a-z0-9.-]*\.[a-z]{2,24}$")
_FORBIDDEN_CHARS = {"\u200b", "\ufeff", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069"}
MAX_PREVIEW_CHARS = 1500


@dataclass(frozen=True)
class PrimeUser:
    """One employee's corporate Prime identity mapping."""

    key: str
    email: str
    slack_user_id: str
    display_name: str
    matrix_user_id: str = ""

    def normalized_email(self) -> str:
        return self.email.strip().lower()


@dataclass
class PrimeMessageDraft:
    """A pending Prime-to-Prime Matrix message requiring explicit sender owner approval."""

    draft_id: str
    sender_key: str
    sender_email: str
    recipient_key: str
    recipient_email: str
    body: str
    parties_digest: str
    status: str = "pending"  # pending | confirmed | edit_requested | skipped | failed
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    decided_at: str | None = None
    decided_by: str | None = None
    matrix_event_id: str | None = None


def _looks_like_credential(token: str) -> bool:
    return any(p.match(token) is not None for p in _CREDENTIAL_PATTERNS)


def validate_preview_text(body: str) -> str:
    """Reject empty previews, hidden control/bidi characters, and leaked credential tokens."""
    if not body or not body.strip():
        raise PrimeMessageApprovalError("Preview body cannot be empty")
    if len(body) > MAX_PREVIEW_CHARS:
        raise PrimeMessageApprovalError(f"Preview exceeds {MAX_PREVIEW_CHARS} characters")
    for ch in body.replace("\n", ""):
        if ch in _FORBIDDEN_CHARS or unicodedata.category(ch) == "Cc":
            raise PrimeMessageApprovalError("Preview may not contain hidden control or bidi characters")
    normalized = unicodedata.normalize("NFKC", body)
    for token in re.split(r"[\s:,;|=]+", normalized):
        if token and _looks_like_credential(token):
            raise PrimeMessageApprovalError("Preview appears to contain a secret or credential token")
    return body.strip()


def parties_digest(sender: PrimeUser, recipient: PrimeUser) -> str:
    """Deterministic SHA-256 binding both people's identities to a draft."""
    payload = [
        sender.normalized_email(),
        sender.key,
        sender.slack_user_id,
        recipient.normalized_email(),
        recipient.key,
        recipient.slack_user_id,
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


class PrimeMessageBroker:
    """Requires explicit owner approval for every Prime-to-Prime Matrix message."""

    def __init__(
        self,
        users: Sequence[PrimeUser],
        *,
        allowed_domain: str | None = None,
        deliver_fn: Callable[[PrimeMessageDraft, PrimeUser, PrimeUser], str] | None = None,
    ) -> None:
        self.allowed_domain = allowed_domain.strip().lower().lstrip("@") if allowed_domain else None
        self._users_by_email: dict[str, PrimeUser] = {}
        self._users_by_key: dict[str, PrimeUser] = {}
        for u in users:
            email = u.normalized_email()
            if not _EMAIL_RE.match(email):
                raise PrimeMessageApprovalError(f"Invalid Prime user email: {u.email}")
            if self.allowed_domain and not email.endswith(f"@{self.allowed_domain}"):
                raise PrimeMessageApprovalError(
                    f"User {email} does not belong to configured domain @{self.allowed_domain}"
                )
            self._users_by_email[email] = u
            self._users_by_key[u.key] = u
        self._deliver_fn = deliver_fn
        self._drafts: dict[str, PrimeMessageDraft] = {}

    def list_peers(self, sender_email: str) -> list[dict[str, str]]:
        me = self._require_user(sender_email)
        return [
            {"key": u.key, "email": u.normalized_email(), "display_name": u.display_name}
            for u in self._users_by_key.values()
            if u.key != me.key
        ]

    def _require_user(self, email: str) -> PrimeUser:
        cleaned = email.strip().lower()
        user = self._users_by_email.get(cleaned)
        if user is None:
            raise PrimeMessageApprovalError(f"Unknown Prime user: {cleaned}")
        return user

    def propose(self, *, sender_email: str, recipient_email: str, body: str) -> PrimeMessageDraft:
        sender = self._require_user(sender_email)
        recipient = self._require_user(recipient_email)
        if sender.key == recipient.key:
            raise PrimeMessageApprovalError("Choose a different peer Prime; cannot message yourself")
        clean_body = validate_preview_text(body)
        draft = PrimeMessageDraft(
            draft_id=f"pm-{uuid.uuid4().hex[:12]}",
            sender_key=sender.key,
            sender_email=sender.normalized_email(),
            recipient_key=recipient.key,
            recipient_email=recipient.normalized_email(),
            body=clean_body,
            parties_digest=parties_digest(sender, recipient),
        )
        self._drafts[draft.draft_id] = draft
        return draft

    def get(self, draft_id: str) -> PrimeMessageDraft | None:
        return self._drafts.get(draft_id)

    def decide(
        self,
        *,
        draft_id: str,
        actor_slack_user_id: str,
        action: str,
    ) -> PrimeMessageDraft:
        draft = self._drafts.get(draft_id)
        if draft is None:
            raise PrimeMessageApprovalError(f"Unknown draft: {draft_id}")
        if draft.status != "pending":
            raise PrimeMessageApprovalError(f"Draft {draft_id} is already finalized ({draft.status})")
        sender = self._users_by_key.get(draft.sender_key)
        recipient = self._users_by_key.get(draft.recipient_key)
        if sender is None or recipient is None:
            raise PrimeMessageApprovalError("Draft participants no longer exist")
        if sender.slack_user_id != actor_slack_user_id:
            raise PrimeMessageApprovalError("Only the drafting owner may approve or reject this Prime message")
        if parties_digest(sender, recipient) != draft.parties_digest:
            raise PrimeMessageApprovalError("Participant identity binding changed since draft creation")

        now = datetime.now(timezone.utc).isoformat()
        act = action.strip().lower()
        if act in ("skip", "zaum_skip"):
            draft.status = "skipped"
            draft.decided_at = now
            draft.decided_by = actor_slack_user_id
            return draft
        if act in ("edit", "zaum_edit"):
            draft.status = "edit_requested"
            draft.decided_at = now
            draft.decided_by = actor_slack_user_id
            return draft
        if act in ("confirm", "zaum_confirm"):
            event_id = (
                self._deliver_fn(draft, sender, recipient)
                if self._deliver_fn is not None
                else f"$evt-{uuid.uuid4().hex[:12]}"
            )
            draft.status = "confirmed"
            draft.decided_at = now
            draft.decided_by = actor_slack_user_id
            draft.matrix_event_id = event_id
            return draft
        raise PrimeMessageApprovalError(f"Unsupported draft decision action: {action}")
