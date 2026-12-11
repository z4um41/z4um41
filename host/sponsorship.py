"""Co-hosted patronage manager (Sponsor != Owner): hard caps with zero guest privacy leakage."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .store import HostStore

UPGRADE_OPTIONS = ["byok", "reimburse_sponsor", "export_self_host"]


class SponsorshipManager:
    """Enforces sponsor spending caps while exposing only aggregate meters."""

    def __init__(self, store: HostStore):
        self.store = store

    def create_or_update(
        self,
        guest_person_id: str,
        *,
        sponsor_id: str,
        monthly_limit_usd: float,
        local_models_only: bool = False,
    ) -> dict[str, Any]:
        if monthly_limit_usd < 0:
            raise ValueError("monthly_limit_usd must be non-negative")
        if self.store.get_person(guest_person_id) is None:
            raise KeyError(f"Unknown guest person {guest_person_id!r}")
        now = datetime.now(timezone.utc).isoformat()
        row = self.store.upsert_sponsorship(
            guest_person_id=guest_person_id,
            sponsor_id=sponsor_id,
            monthly_limit_usd=float(monthly_limit_usd),
            local_models_only=local_models_only,
            updated_at=now,
        )
        return self._public_meter(row)

    def _public_meter(self, row: dict[str, Any]) -> dict[str, Any]:
        limit = round(float(row["monthly_limit_usd"]), 6)
        spent = round(float(row["spent_usd"]), 6)
        rem = round(max(0.0, limit - spent), 6)
        return {
            "guest_person_id": row["guest_person_id"],
            "sponsor_id": row["sponsor_id"],
            "monthly_limit_usd": limit,
            "spent_usd": spent,
            "remaining_usd": rem,
            "local_models_only": bool(row["local_models_only"]),
            "byok_enabled": bool(row["byok_enabled"]),
            "status": row["status"],
        }

    def record_spend(
        self,
        guest_person_id: str,
        usd_delta: float,
        *,
        is_cloud_model: bool = True,
    ) -> dict[str, Any]:
        if usd_delta < 0:
            raise ValueError("usd_delta must be non-negative")
        row = self.store.get_sponsorship(guest_person_id)
        if row is None:
            raise KeyError(f"No sponsorship envelope configured for {guest_person_id!r}")
        byok = bool(row["byok_enabled"])
        local_only = bool(row["local_models_only"])
        if local_only and is_cloud_model and not byok:
            return {
                "allowed": False,
                "reason": "local_models_only_policy",
                "upgrade_options": UPGRADE_OPTIONS,
                "meter": self._public_meter(row),
            }
        spent = float(row["spent_usd"])
        limit = float(row["monthly_limit_usd"])
        if not byok and (spent + usd_delta > limit + 1e-9):
            return {
                "allowed": False,
                "reason": "sponsor_limit_reached",
                "upgrade_options": UPGRADE_OPTIONS,
                "meter": self._public_meter(row),
            }
        now = datetime.now(timezone.utc).isoformat()
        updated = self.store.set_sponsorship_spend(guest_person_id, round(spent + usd_delta, 6), now)
        return {"allowed": True, "billed_to": "guest_byok" if byok else "sponsor", "meter": self._public_meter(updated)}

    def sponsor_summary(self, sponsor_id: str) -> dict[str, Any]:
        rows = self.store.list_sponsorships_by_sponsor(sponsor_id)
        guests = [self._public_meter(r) for r in rows]
        return {
            "sponsor_id": sponsor_id,
            "guest_count": len(guests),
            "total_limit_usd": round(sum(g["monthly_limit_usd"] for g in guests), 6),
            "total_spent_usd": round(sum(g["spent_usd"] for g in guests), 6),
            "guests": guests,
        }

    def enable_guest_byok(self, guest_person_id: str) -> dict[str, Any]:
        row = self.store.get_sponsorship(guest_person_id)
        if row is None:
            raise KeyError(f"No sponsorship envelope configured for {guest_person_id!r}")
        now = datetime.now(timezone.utc).isoformat()
        updated = self.store.set_sponsorship_byok(guest_person_id, True, now)
        return self._public_meter(updated)
