"""Live daemon runner for the dedicated `google` outside.

Uses the installation's ephemeral outside JWT signing key to authenticate to `zaum-api`
as `spiffe://<trust_domain>/outside/google`, releases the encrypted `google-oauth`
refresh token strictly on demand from custody (zero tokens on disk), polls Gmail and
Calendar on a cadence, posts new events into the `google` Matrix pair room, and writes
a live heartbeat snapshot to `/data/inside_state/google_outside.json`.

Usage:
  python -m outsides.google --tick-s 60
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from outsides.common import ZaumAPIError, ZaumOutsideClient
from outsides.common.pulse import make_pulse, save_pulse_atomic
from outsides.imap.store import Store
from .oauth import CustodyAccess
from .run import GoogleOutside

log = logging.getLogger("zaum.outsides.google")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def build_outside_client(
    *,
    api_url: str | None = None,
    key_path: Path | None = None,
    cfg_path: Path | None = None,
    being: str = "google",
) -> ZaumOutsideClient:
    url = (api_url or os.environ.get("ZAUM_API_URL") or "http://zaum-api:8000").strip()
    kpath = key_path or Path(os.environ.get("ZAUM_OUTSIDE_JWT_KEY", "/data/credentials/outside-jwt.key"))
    cpath = cfg_path or Path(os.environ.get("ZAUM_API_CONFIG", "/data/zaum-api-config.json"))
    pem = kpath.read_text(encoding="utf-8")
    cfg = json.loads(cpath.read_text(encoding="utf-8"))
    oi = cfg.get("outside_identity") or {}
    issuer = str(oi.get("issuer") or "").strip()
    trust_domain = str(oi.get("trust_domain") or issuer).strip()
    audience = str(oi.get("audience") or "zaum-api").strip()
    if not issuer or not trust_domain:
        raise ValueError("zaum-api-config.json missing outside_identity issuer/trust_domain")
    origin_host = urlsplit(str(cfg.get("origin") or "")).netloc or issuer
    http = httpx.AsyncClient(
        base_url=url,
        trust_env=False,
        timeout=35.0,
        headers={"Host": origin_host},
    )
    return ZaumOutsideClient(
        url,
        private_key_pem=pem,
        issuer=issuer,
        subject=f"spiffe://{trust_domain}/outside/{being}",
        audience=audience,
        http=http,
    )


class GoogleOutsideService:
    """Persistent polling service for the dedicated `google` outside."""

    def __init__(
        self,
        outside: GoogleOutside,
        *,
        state_path: Path,
        calendar_id: str = "primary",
        tick_s: float = 60.0,
    ) -> None:
        self.outside = outside
        self.state_path = state_path
        self.calendar_id = calendar_id
        self.tick_s = max(10.0, float(tick_s))
        self.state: dict[str, Any] = {
            "being": "google",
            "side": "outside",
            "status": "starting",
            "started_at": _utc_now(),
            "last_tick_at": None,
            "ticks": 0,
            "account": outside.account or None,
            "mail_events_sent": 0,
            "calendar_events_sent": 0,
            "last_error": None,
        }

    def _write_pulse(self) -> dict[str, Any]:
        pulse = make_pulse(
            being="google",
            side="outside",
            status=str(self.state.get("status") or "unknown"),
            cadence_s=self.tick_s,
            ticks=int(self.state.get("ticks") or 0),
            started_at=str(self.state.get("started_at") or _utc_now()),
            last_tick_at=self.state.get("last_tick_at"),
            last_sync_at=self.state.get("last_sync_at"),
            last_event_at=self.state.get("last_event_at"),
            summary=self.state.get("account"),
            reports_since_wake=int(self.state.get("mail_events_sent") or 0) + int(self.state.get("calendar_events_sent") or 0),
            last_error=self.state.get("last_error"),
            consecutive_errors=int(self.state.get("consecutive_errors") or 0),
        )
        # Preserve top-level legacy counters alongside `zaum.pulse/v1` blocks.
        merged = {**self.state, **pulse}
        save_pulse_atomic(self.state_path, merged)
        return merged

    async def tick(self) -> dict[str, Any]:
        now_iso = _utc_now()
        self.state["last_tick_at"] = now_iso
        self.state["ticks"] = int(self.state.get("ticks") or 0) + 1
        try:
            # Verify custody credential & refresh token before polling APIs.
            prev_tok = getattr(getattr(self.outside, "access", None), "_access_token", None)
            google = await self.outside._google()
            cur_tok = getattr(getattr(self.outside, "access", None), "_access_token", None)
            if cur_tok and cur_tok != prev_tok and hasattr(getattr(self.outside, "client", None), "record_witness_receipt"):
                try:
                    await self.outside.client.record_witness_receipt(
                        kind="auth_validation",
                        outcome="ok",
                        provider="google",
                        detail="OAuth refresh succeeded via custody",
                        occurred_at=now_iso,
                    )
                except Exception as exc:
                    log.warning("failed recording auth validation receipt: %s", type(exc).__name__)
            if not self.outside.account:
                prof = google.profile()
                addr = str(prof.get("emailAddress") or "").strip()
                if addr:
                    self.outside.account = addr
                    self.state["account"] = addr

            mail_count = await self.outside.poll_mail()
            cal_count = await self.outside.poll_calendar(self.calendar_id)
            self.state["mail_events_sent"] = int(self.state.get("mail_events_sent") or 0) + mail_count
            self.state["calendar_events_sent"] = int(self.state.get("calendar_events_sent") or 0) + cal_count
            self.state["last_sync_at"] = now_iso
            if mail_count > 0 or cal_count > 0:
                self.state["last_event_at"] = now_iso
            self.state["status"] = "awake"
            self.state["last_error"] = None
            self.state["consecutive_errors"] = 0
        except ZaumAPIError as exc:
            self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
            if exc.status == 404:
                self.state["status"] = "waiting_for_credential"
                self.state["last_error"] = None
            elif exc.status in (401, 403):
                self.state["status"] = "waiting_for_registration"
                self.state["last_error"] = f"{exc.status}: {exc.code}"
            else:
                self.state["status"] = "error"
                self.state["last_error"] = f"{exc.status}: {exc.code}"
                log.warning("google-outside API error: %s", exc)
        except Exception as exc:
            self.state["consecutive_errors"] = int(self.state.get("consecutive_errors") or 0) + 1
            self.state["status"] = "error"
            self.state["last_error"] = type(exc).__name__
            log.warning("google-outside tick failed (%s): %s", type(exc).__name__, exc)
        return self._write_pulse()

    async def run_forever(self) -> None:
        log.info("google-outside starting (tick_s=%.1f, state=%s)", self.tick_s, self.state_path)
        while True:
            await self.tick()
            await asyncio.sleep(self.tick_s)


async def _amain(args: argparse.Namespace) -> None:
    data_dir = Path(os.environ.get("ZAUM_GOOGLE_STATE_DIR", "/data/google_outside"))
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "state.sqlite")
    client = build_outside_client(being="google")
    access = CustodyAccess(client, credential_name=args.credential_name)
    outside = GoogleOutside(client, store, access, account=args.account)
    state_path = Path(os.environ.get("ZAUM_INSIDE_STATE_DIR", "/data/inside_state")) / "google_outside.json"
    svc = GoogleOutsideService(outside, state_path=state_path, calendar_id=args.calendar_id, tick_s=args.tick_s)
    try:
        if args.once:
            res = await svc.tick()
            print(json.dumps(res, ensure_ascii=False))
        else:
            await svc.run_forever()
    finally:
        store.close()
        await client.close()
        await client._http.aclose()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Run the dedicated Google Workspace outside daemon.")
    parser.add_argument("--tick-s", type=float, default=float(os.environ.get("ZAUM_GOOGLE_TICK_S", "60")))
    parser.add_argument("--calendar-id", default=os.environ.get("ZAUM_GOOGLE_CALENDAR_ID", "primary"))
    parser.add_argument("--credential-name", default=os.environ.get("ZAUM_GOOGLE_CREDENTIAL_NAME", "google-oauth"))
    parser.add_argument("--account", default=os.environ.get("ZAUM_GOOGLE_ACCOUNT", ""))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
