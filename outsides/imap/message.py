"""Turn one raw mail message into a provider-neutral event of its structural facts. Judges nothing."""
from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import re
from datetime import timezone
from typing import Any


def text_of(parsed: email.message.EmailMessage, limit: int) -> str:
    part = parsed.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        payload = part.get_payload(decode=True)
        content = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload or "")
    if part.get_content_type() == "text/html":
        content = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", content)
        content = re.sub(r"(?s)<[^>]+>", " ", content)
    return re.sub(r"\s+", " ", content).strip()[:limit]


def mail_event(raw: bytes, *, account: str, id: str, text_chars: int = 4000) -> dict[str, Any]:
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    sender = email.utils.parseaddr(str(parsed.get("From", "")))
    date = parsed.get("Date")
    received = None
    if date:
        try:
            received = email.utils.parsedate_to_datetime(str(date)).astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            received = None
    subject = re.sub(r"\s+", " ", str(parsed.get("Subject", ""))).strip()
    auth_results = re.sub(r"\s+", " ", str(parsed.get("Authentication-Results", ""))).strip() or None
    return {
        "kind": "mail",
        "account": account,
        "id": id,
        "message_id": str(parsed.get("Message-ID", "")).strip() or None,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "received_at": received,
        "from": {"name": sender[0], "address": sender[1].lower()},
        "to": [a.lower() for _, a in email.utils.getaddresses([str(v) for v in parsed.get_all("To", [])])],
        "subject": subject,
        "text": text_of(parsed, text_chars),
        "authentication_results": auth_results,
    }
