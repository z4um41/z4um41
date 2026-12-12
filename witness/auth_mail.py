"""Inside-only authentication mail judgment and Witness recording (never stores raw OTPs or login tokens)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .disclosure import export_disclosure
from .store import WitnessStore, canonical_json, sha256_hex
from .verify import VerificationError, verify_bundle

AUTH_MAIL_JUDGMENT_KIND = "auth_mail_judgment"
VALID_VERDICTS = frozenset({"auth_otp", "auth_link", "security_alert", "regular_mail"})

_OTP_CONTEXT_RE = re.compile(
    r"\b("
    r"verification\s+code|security\s+code|one[- ]time\s+(?:passcode|password|code|pin)"
    r"|otp|2fa\s+code|mfa\s+code|login\s+code|sign[- ]?in\s+code|confirmation\s+code"
    r"|auth(?:entication)?\s+code|passcode|verify\s+your\s+identity"
    r"|your\s+(?:\d-digit\s+)?code\s+is|enter\s+(?:this\s+)?code|use\s+code"
    r")\b",
    re.IGNORECASE,
)

# Matches 4-8 digit codes, hyphenated 3-3 / 4-4 codes, or spaced 3-3 codes (avoiding years like 2026 unless paired)
_OTP_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])("
    r"\d{3}[-\s]\d{3}"
    r"|\d{4}-\d{4}"
    r"|\d{6,8}"
    r"|[A-Z0-9]{4}-[A-Z0-9]{4}"
    r")(?![A-Za-z0-9_/-])"
)
_OTP_SHORT_4_5_RE = re.compile(
    r"(?:code|otp|pin|passcode)\s*(?:is|:|=|-)?\s*(\d{4,5})\b",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)

_AUTH_LINK_CONTEXT_RE = re.compile(
    r"\b("
    r"magic\s+link|sign[- ]?in\s+link|log[- ]?in\s+link|click\s+(?:here\s+)?to\s+(?:sign|log)\s*in"
    r"|reset\s+your\s+password|password\s+reset|verify\s+your\s+email|confirm\s+your\s+email"
    r"|one[- ]click\s+(?:sign|log)\s*in|complete\s+(?:your\s+)?(?:sign|log)\s*in"
    r"|activate\s+your\s+account"
    r")\b",
    re.IGNORECASE,
)

_AUTH_URL_PATH_RE = re.compile(
    r"/(?:auth|login|signin|sign-in|magic|verify|confirm|reset|password|oauth|sso|activate|session|token)\b",
    re.IGNORECASE,
)

_SENSITIVE_QUERY_KEYS = frozenset({
    "token",
    "code",
    "key",
    "secret",
    "ticket",
    "nonce",
    "sig",
    "signature",
    "session",
    "auth",
    "otp",
    "jwt",
    "access_token",
    "id_token",
    "reset_token",
    "verify_token",
    "magic_token",
})

_SECURITY_ALERT_RE = re.compile(
    r"\b("
    r"security\s+alert|new\s+sign[- ]?in|new\s+log[- ]?in|unusual\s+sign[- ]?in"
    r"|unrecognized\s+device|new\s+device\s+signed\s+in|suspicious\s+activity"
    r"|password\s+(?:was\s+)?changed|account\s+recovery|unauthorized\s+access"
    r"|failed\s+log[- ]?in\s+attempt|2fa\s+(?:was\s+)?disabled"
    r"|two[- ]factor\s+authentication\s+(?:was\s+)?disabled"
    r")\b",
    re.IGNORECASE,
)


def _clean_url(raw_url: str) -> str:
    return raw_url.rstrip(".,;:!?")


def _is_auth_url(url: str, *, has_link_context: bool) -> bool:
    parts = urlsplit(url)
    query_keys = {k.lower() for k in parse_qs(parts.query, keep_blank_values=True)}
    if query_keys & _SENSITIVE_QUERY_KEYS:
        return True
    if _AUTH_URL_PATH_RE.search(parts.path or ""):
        return True
    if has_link_context and (parts.query or len((parts.path or "").strip("/")) >= 8):
        return True
    return False


def _extract_otp_codes(text: str) -> list[str]:
    codes: list[str] = []
    seen: set[str] = set()
    for match in _OTP_CODE_RE.finditer(text):
        token = match.group(1).strip()
        if token not in seen:
            seen.add(token)
            codes.append(token)
    for match in _OTP_SHORT_4_5_RE.finditer(text):
        token = match.group(1).strip()
        if token not in seen:
            seen.add(token)
            codes.append(token)
    return codes


def _extract_auth_urls(text: str, *, has_link_context: bool) -> tuple[list[str], list[str]]:
    """Return (auth_urls, sensitive_query_param_values)."""
    auth_urls: list[str] = []
    param_secrets: list[str] = []
    seen_urls: set[str] = set()
    seen_params: set[str] = set()
    for match in _URL_RE.finditer(text):
        url = _clean_url(match.group(0))
        if not _is_auth_url(url, has_link_context=has_link_context):
            continue
        if url not in seen_urls:
            seen_urls.add(url)
            auth_urls.append(url)
        parts = urlsplit(url)
        for key, values in parse_qs(parts.query, keep_blank_values=False).items():
            if key.lower() in _SENSITIVE_QUERY_KEYS:
                for val in values:
                    if val and val not in seen_params:
                        seen_params.add(val)
                        param_secrets.append(val)
    return auth_urls, param_secrets


def _redact_text(text: str, otp_codes: list[str], auth_urls: list[str]) -> str:
    redacted = text
    for url in sorted(auth_urls, key=len, reverse=True):
        redacted = redacted.replace(url, "[REDACTED_AUTH_LINK]")
    for code in sorted(otp_codes, key=len, reverse=True):
        redacted = redacted.replace(code, "[REDACTED_OTP]")
    return redacted


def _extract_sender(mail_event: dict[str, Any]) -> tuple[str, str | None]:
    raw_from = mail_event.get("from")
    if isinstance(raw_from, dict):
        addr = str(raw_from.get("address") or "").strip().lower()
    elif isinstance(raw_from, str):
        addr = raw_from.strip().lower()
    else:
        addr = ""
    domain = addr.split("@", 1)[1] if "@" in addr else None
    return addr, domain


def judge_mail(
    mail_event: dict[str, Any],
    *,
    judged_at: datetime | None = None,
) -> dict[str, Any]:
    """Classify an unjudged inbound mail envelope on the inside and hash/redact any sensitive OTP or login token.

    NEVER includes raw OTP codes, login tokens, or raw email body text in the returned judgment.
    """
    if not isinstance(mail_event, dict):
        raise ValueError("mail_event must be a dict")
    if mail_event.get("kind") not in (None, "mail"):
        raise ValueError(f"Expected unjudged mail envelope (kind='mail'), got {mail_event.get('kind')!r}")

    mail_id = str(mail_event.get("id") or "").strip()
    if not mail_id:
        raise ValueError("mail_event is missing required 'id'")
    account = str(mail_event.get("account") or "").strip()
    if not account:
        raise ValueError("mail_event is missing required 'account'")

    subject = str(mail_event.get("subject") or "")
    body_text = str(mail_event.get("text") or "")
    combined = f"{subject}\n{body_text}"

    has_otp_context = bool(_OTP_CONTEXT_RE.search(combined))
    has_link_context = bool(_AUTH_LINK_CONTEXT_RE.search(combined))
    has_security_alert = bool(_SECURITY_ALERT_RE.search(combined))

    otp_codes = _extract_otp_codes(combined) if has_otp_context else []
    auth_urls, param_secrets = _extract_auth_urls(combined, has_link_context=has_link_context)

    signals: list[str] = []
    if has_otp_context:
        signals.append("otp_context")
    if otp_codes:
        signals.append("otp_code_detected")
    if has_link_context:
        signals.append("auth_link_context")
    if auth_urls:
        signals.append("auth_link_url_detected")
    if has_security_alert:
        signals.append("security_alert_keyword")

    secret_values: list[str] = []
    if otp_codes:
        verdict = "auth_otp"
        secret_values.extend(otp_codes)
        secret_values.extend(auth_urls)
        secret_values.extend(param_secrets)
    elif auth_urls:
        verdict = "auth_link"
        secret_values.extend(auth_urls)
        secret_values.extend(param_secrets)
    elif has_security_alert:
        verdict = "security_alert"
    else:
        verdict = "regular_mail"

    secret_hashes: list[str] = []
    seen_hashes: set[str] = set()
    for val in secret_values:
        h = sha256_hex(val)
        if h not in seen_hashes:
            seen_hashes.add(h)
            secret_hashes.append(h)

    from_address, from_domain = _extract_sender(mail_event)
    to_raw = mail_event.get("to") or []
    to_addresses = [str(a).strip().lower() for a in to_raw if isinstance(a, str) and a.strip()]
    raw_mail_sha256 = str(mail_event.get("sha256") or "").strip().lower() or sha256_hex(canonical_json(mail_event))
    ts = (judged_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()

    redacted_subject = _redact_text(subject, otp_codes, auth_urls)
    judgment_id = f"{account}:{mail_id}"

    return {
        "judgment_id": judgment_id,
        "account": account,
        "mail_id": mail_id,
        "message_id": mail_event.get("message_id"),
        "raw_mail_sha256": raw_mail_sha256,
        "received_at": mail_event.get("received_at"),
        "from_address": from_address,
        "from_domain": from_domain,
        "to_addresses": to_addresses,
        "subject_sha256": sha256_hex(subject),
        "redacted_subject": redacted_subject,
        "authentication_results": mail_event.get("authentication_results"),
        "verdict": verdict,
        "signals": signals,
        "secret_sha256": secret_hashes[0] if secret_hashes else None,
        "secret_hashes": secret_hashes,
        "judged_at": ts,
    }


def record_auth_mail_judgment(
    store: WitnessStore,
    mail_event: dict[str, Any],
    *,
    prev_btc_hash: str | None = None,
    judged_at: datetime | None = None,
) -> dict[str, Any]:
    """Judge an unjudged inbound mail envelope, commit `auth_mail_judgment` to Witness, and return a verifiable receipt."""
    judgment = judge_mail(mail_event, judged_at=judged_at)
    record = {
        "kind": AUTH_MAIL_JUDGMENT_KIND,
        "id": judgment["judgment_id"],
        "body": judgment,
    }
    commit, overflow = store.commit_tick([record], prev_btc_hash=prev_btc_hash)
    if overflow:
        raise RuntimeError("Unexpected overflow committing single auth_mail_judgment record")
    bundle = export_disclosure(store, AUTH_MAIL_JUDGMENT_KIND, judgment["judgment_id"])
    return {
        "judgment": judgment,
        "commit_hash": commit["commit_hash"],
        "seq": commit["commit_body"]["seq"],
        "bundle": bundle,
    }


def verify_auth_mail_receipt(
    bundle: dict[str, Any],
    *,
    expected_verdict: str | None = None,
    expected_secret: str | None = None,
    btc_headers: dict[int, dict[str, Any]] | None = None,
    require_confirmed: bool = False,
) -> dict[str, Any]:
    """Verify an `auth_mail_judgment` selective-disclosure receipt completely offline."""
    summary = verify_bundle(
        bundle,
        btc_headers=btc_headers,
        require_confirmed=require_confirmed,
    )
    entry = bundle.get("entry")
    if not isinstance(entry, dict) or entry.get("kind") != AUTH_MAIL_JUDGMENT_KIND:
        raise VerificationError("Bundle is not an auth_mail_judgment disclosure")
    body = entry.get("body")
    if not isinstance(body, dict):
        raise VerificationError("auth_mail_judgment entry is missing body")
    verdict = body.get("verdict")
    if verdict not in VALID_VERDICTS:
        raise VerificationError(f"Invalid auth_mail_judgment verdict: {verdict!r}")
    if expected_verdict is not None and verdict != expected_verdict:
        raise VerificationError(f"Verdict mismatch: expected {expected_verdict!r}, got {verdict!r}")
    if expected_secret is not None:
        digest = sha256_hex(expected_secret)
        hashes = body.get("secret_hashes") or []
        if body.get("secret_sha256") != digest and digest not in hashes:
            raise VerificationError("Expected secret hash does not match witnessed auth_mail_judgment")
    return {
        **summary,
        "verdict": verdict,
        "mail_id": body.get("mail_id"),
        "account": body.get("account"),
        "secret_sha256": body.get("secret_sha256"),
        "signals": list(body.get("signals") or []),
    }
