"""POTS-only step-up authentication, printed single-use Challenge Cards, and TwiML flows."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any
from xml.sax.saxutils import escape

CARD_ROWS = ("A", "B", "C", "D")
CARD_COLS = (1, 2, 3, 4, 5, 6)
CARD_SLOTS = tuple(f"{r}{c}" for r in CARD_ROWS for c in CARD_COLS)


class PotsAuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _hash_with_salt(salt: str, value: str) -> str:
    return hashlib.sha256(f"{salt}:{value}".encode("utf-8")).hexdigest()


class ChallengeCard:
    """24-slot (A1..D6) single-use physical challenge card; stores SHA-256 hashes only."""

    def __init__(self, slot_records: dict[str, dict[str, Any]]):
        self._slots = slot_records

    @classmethod
    def generate(cls) -> tuple[ChallengeCard, dict[str, str]]:
        records: dict[str, dict[str, Any]] = {}
        plaintext: dict[str, str] = {}
        for slot in CARD_SLOTS:
            code = f"{secrets.randbelow(1_000_000):06d}"
            salt = secrets.token_hex(16)
            records[slot] = {"salt": salt, "hash": _hash_with_salt(salt, code), "used": False}
            plaintext[slot] = code
        return cls(records), plaintext

    def remaining_slots(self) -> list[str]:
        return [s for s in CARD_SLOTS if not self._slots[s]["used"]]

    def issue_challenge(self) -> str:
        avail = self.remaining_slots()
        if not avail:
            raise PotsAuthError(409, "Challenge card exhausted; print and bind a new card")
        return avail[secrets.randbelow(len(avail))]

    def verify_code(self, slot: str, code: str) -> bool:
        rec = self._slots.get(slot)
        if rec is None or rec["used"]:
            return False
        candidate = _hash_with_salt(rec["salt"], code.strip())
        if not hmac.compare_digest(candidate, rec["hash"]):
            return False
        rec["used"] = True
        return True

    def render_printable_text(
        self,
        codes: dict[str, str] | None = None,
        *,
        owner_label: str = "ZAUM POTS OWNER CARD",
    ) -> str:
        lines = [f"=== {owner_label} (keep beside landline; single-use codes) ==="]
        for r in CARD_ROWS:
            cells = []
            for c in CARD_COLS:
                slot = f"{r}{c}"
                if codes is not None:
                    val = codes.get(slot, "------")
                else:
                    val = "[USED]" if self._slots[slot]["used"] else "[ACTV]"
                cells.append(f"{slot}: {val}")
            lines.append("  ".join(cells))
        return "\n".join(lines)


class PotsAuthPolicy:
    """Enforces Tier 0 (voicemail) -> Tier 1 (DTMF PIN) -> Tier 2 (callback + Challenge Card)."""

    def __init__(
        self,
        *,
        pin: str,
        callback_number: str,
        card: ChallengeCard,
        max_attempts: int = 5,
    ):
        if not pin.isdigit() or len(pin) < 4:
            raise ValueError("POTS PIN must be at least 4 digits")
        self._pin_salt = secrets.token_hex(16)
        self._pin_hash = _hash_with_salt(self._pin_salt, pin)
        self.callback_number = callback_number
        self.card = card
        self.max_attempts = max_attempts
        self.failed_attempts = 0
        self.locked = False

    def verify_pin(self, candidate_pin: str) -> dict[str, Any]:
        if self.locked:
            raise PotsAuthError(423, "POTS PIN is locked after repeated failures; reset via owner console")
        digits = candidate_pin.strip().rstrip("#")
        ok = hmac.compare_digest(_hash_with_salt(self._pin_salt, digits), self._pin_hash)
        if not ok:
            self.failed_attempts += 1
            if self.failed_attempts >= self.max_attempts:
                self.locked = True
                raise PotsAuthError(423, "POTS PIN locked after max failed attempts")
            return {
                "authenticated": False,
                "tier": 0,
                "remaining_attempts": self.max_attempts - self.failed_attempts,
            }
        self.failed_attempts = 0
        return {"authenticated": True, "tier": 1, "mode": "face"}

    def request_action_step_up(self, action_summary: str, *, high_risk: bool = False) -> dict[str, Any]:
        slot = self.card.issue_challenge() if high_risk else None
        if high_risk:
            prompt = (
                f"To authorize high-risk action: {action_summary}. "
                f"Press 1 to start callback to your registered phone {self.callback_number}, "
                f"then enter single-use card code {slot}."
            )
        else:
            prompt = f"To confirm action: {action_summary}. Press 1 followed by pound to approve, or 9 to cancel."
        return {
            "action_summary": action_summary,
            "high_risk": high_risk,
            "challenge_slot": slot,
            "requires_callback": high_risk,
            "requires_card": high_risk,
            "callback_number": self.callback_number if high_risk else None,
            "spoken_prompt": prompt,
        }

    def verify_action_step_up(
        self,
        *,
        tier: int,
        dtmf_confirm: str,
        high_risk: bool = False,
        callback_verified: bool = False,
        slot: str | None = None,
        code: str | None = None,
    ) -> dict[str, Any]:
        if tier < 1:
            raise PotsAuthError(403, "Tier 1 POTS PIN authentication required before action confirmation")
        if dtmf_confirm.strip().rstrip("#") != "1":
            raise PotsAuthError(403, "Action declined or invalid DTMF confirmation digit")
        if high_risk:
            if not callback_verified:
                raise PotsAuthError(403, "High-risk POTS action requires PSTN callback verification to registered landline")
            if not slot or not code or not self.card.verify_code(slot, code):
                raise PotsAuthError(403, "Invalid or already-used Challenge Card code")
            return {"approved": True, "tier": 2, "auth_proof": f"pots:callback+card:{slot}"}
        return {"approved": True, "tier": 2, "auth_proof": "pots:pin+dtmf"}


def build_pots_incoming_twiml(admin_gather_url: str, *, owner_name: str = "the owner") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Gather action="{escape(admin_gather_url)}" method="POST" numDigits="1" timeout="5">'
        f"<Say>Hello, you have reached {escape(owner_name)}. Please leave a message after the tone, or press star if you are the owner.</Say>"
        "</Gather>"
        "<Say>No message recorded. Goodbye.</Say>"
        "</Response>"
    )


def build_pots_pin_twiml(verify_url: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Gather action="{escape(verify_url)}" method="POST" finishOnKey="#" timeout="10">'
        "<Say>Enter your Zaum PIN followed by pound.</Say>"
        "</Gather>"
        "</Response>"
    )
