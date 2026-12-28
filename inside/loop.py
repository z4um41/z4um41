"""Live Matrix-backed inside cadence loop for Docker Compose deployments.

Runs as a persistent background loop for a registered being (e.g. `face` or `prime`):
  - Looks up the being's pair registration (`inside`, `outside`, `room`, `indexer`)
    from `api.beings` in Postgres.
  - Polls the pair's private Synapse Matrix room as `inside` using the installation
    application service token (`/data/credentials/as-token`).
  - Persists sync cursor, heartbeat, and counters in `/data/inside_state/<being>.json`
    so the Owner Console and upstream Prime can observe real liveness.
  - For `face`: watches `face-outside` dialogue events and `/data/face_memory/traces.jsonl`,
    surfacing recurring errors / slow turns as structured proposals in the `prime` pair
    room when `prime` is registered.
  - For `prime`: polls incoming proposals & directives in the `prime` pair room and
    records durable acknowledgement receipts.

Usage:
  python -m inside.loop --being face
  python -m inside.loop --being prime
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import asyncpg
import httpx

from outsides.common.pulse import make_pulse, save_pulse_atomic
from outsides.common import activity
from .prime_activity import answer

log = logging.getLogger("zaum.inside.loop")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else dict(default)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("failed reading %s: %s", path, exc)
        return dict(default)


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    save_pulse_atomic(path, payload)


class InsideLoop:
    """Persistent, resumable inside loop bound to one Matrix pair room."""

    def __init__(
        self,
        *,
        being: str,
        dsn: str,
        homeserver: str,
        as_token: str,
        state_path: Path,
        face_memory_dir: Path,
        tick_s: float = 10.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.being = being
        self.dsn = dsn
        self.homeserver = homeserver.rstrip("/")
        self.as_token = as_token.strip()
        self.state_path = state_path
        self.face_memory_dir = face_memory_dir
        self.tick_s = max(1.0, float(tick_s))
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(timeout=15.0)
        self.state: dict[str, Any] = _load_json(
            state_path,
            {
                "being": being,
                "status": "starting",
                "started_at": _utc_now(),
                "last_tick_at": None,
                "ticks": 0,
                "events_seen": 0,
                "proposals_sent": 0,
                "proposals_received": 0,
                "last_event_id": None,
                "last_trace_count": 0,
                "seen_event_ids": [],
                "room": None,
                "inside": None,
            },
        )

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.as_token}"}

    async def _fetch_pair(self, being_name: str) -> dict[str, str] | None:
        conn = await asyncpg.connect(self.dsn)
        try:
            row = await conn.fetchrow(
                "SELECT being, inside, outside, room, indexer FROM api.beings WHERE being = $1",
                being_name,
            )
            return dict(row) if row is not None else None
        finally:
            await conn.close()

    async def _poll_room_messages(self, room_id: str, as_user: str, *, limit: int = 30) -> list[dict[str, Any]]:
        res = await self._http.get(
            f"{self.homeserver}/_matrix/client/v3/rooms/{room_id}/messages",
            headers=self._headers(),
            params={"user_id": as_user, "dir": "b", "limit": str(limit)},
        )
        res.raise_for_status()
        chunk = (res.json() or {}).get("chunk") or []
        return [ev for ev in reversed(chunk) if ev.get("type") == "m.room.message"]

    async def _send_room_message(self, room_id: str, as_user: str, body: str, *, txn_id: str | None = None) -> str:
        tid = txn_id or f"inside-{self.being}-{uuid.uuid4().hex}"
        res = await self._http.put(
            f"{self.homeserver}/_matrix/client/v3/rooms/{room_id}/send/m.room.message/{tid}",
            headers=self._headers(),
            params={"user_id": as_user},
            json={"msgtype": "m.text", "body": body},
        )
        res.raise_for_status()
        return str((res.json() or {}).get("event_id") or "")

    async def _registered_names(self):
        conn = await asyncpg.connect(self.dsn)
        try:
            return {row["being"] for row in await conn.fetch("SELECT being FROM api.beings")}
        finally:
            await conn.close()

    async def _answer_activity(self, pair, events, new_events, settings):
        inbox = [decoded for event in events if (decoded := activity.decode(
            event, pair["room"], pair["inside"], pair["outside"])) is not None]
        new_ids = {event.get("event_id") for event in new_events}
        questions = [item for item in inbox if item["kind"] == activity.QUESTION and item["id"] in new_ids]
        if not questions:
            return
        # The room may have changed since the API delivered the owner's question.
        members = await self._http.get(
            f"{self.homeserver}/_matrix/client/v3/rooms/{pair['room']}/joined_members",
            headers=self._headers(), params={"user_id": pair["inside"]})
        members.raise_for_status()
        if set(members.json()["joined"]) != {pair["inside"], pair["outside"], pair["indexer"]}:
            raise RuntimeError("Prime pair membership changed before answering")
        names = await self._registered_names()
        sides = activity.components(self.state_path.parent, names, datetime.now(timezone.utc))
        # This tick has already read the room. The previous on-disk pulse is
        # normally overdue while we answer, before _persist_state runs.
        for row in sides:
            if row["being"] == "prime" and row["side"] == "inside":
                row.update(state="current", last_tick_at=self.state["last_tick_at"],
                           reported_error=bool(self.state.get("last_error")))
        for question in questions:
            reply = answer(question, inbox, sides, settings)
            if reply is None:
                continue
            txn = "prime-activity-" + uuid.uuid5(uuid.NAMESPACE_URL, question["id"]).hex
            receipt = await self._send_room_message(pair["room"], pair["inside"], json.dumps(reply), txn_id=txn)
            if not receipt:
                raise RuntimeError("Missing Matrix receipt for Prime's answer")

    def _inspect_new_face_traces(self) -> list[dict[str, Any]]:
        traces_path = self.face_memory_dir / "traces.jsonl"
        if not traces_path.is_file():
            return []
        lines = [ln for ln in traces_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        prev_count = int(self.state.get("last_trace_count") or 0)
        if len(lines) <= prev_count:
            return []
        new_lines = lines[prev_count:]
        self.state["last_trace_count"] = len(lines)

        findings: list[dict[str, Any]] = []
        for raw in new_lines:
            try:
                env = json.loads(raw)
                span = env["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
                attrs: dict[str, Any] = {}
                for item in span.get("attributes") or []:
                    key = item.get("key")
                    val_dict = item.get("value") or {}
                    if key and val_dict:
                        attrs[key] = next(iter(val_dict.values()))
                latency_ms = float(attrs.get("llm.latency_ms") or 0.0)
                output_text = str(attrs.get("output.value") or "")
                tool_notes_raw = attrs.get("llm.tool_notes")
                tool_notes: list[str] = []
                if isinstance(tool_notes_raw, str) and tool_notes_raw.strip():
                    try:
                        parsed = json.loads(tool_notes_raw)
                        if isinstance(parsed, list):
                            tool_notes = [str(n) for n in parsed]
                    except json.JSONDecodeError:
                        tool_notes = [tool_notes_raw]
                if not output_text.strip():
                    findings.append({"kind": "empty_output", "latency_ms": latency_ms, "model": attrs.get("llm.model_name", "")})
                elif latency_ms >= 4000.0:
                    findings.append({"kind": "slow_turn", "latency_ms": latency_ms, "model": attrs.get("llm.model_name", "")})
                for note in tool_notes:
                    low = note.lower()
                    if "error" in low or "403" in note or "failed" in low:
                        findings.append({"kind": "tool_error", "detail": note})
            except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
                log.warning("skipping unreadable trace line: %s", exc)
        return findings

    def _persist_state(self) -> dict[str, Any]:
        pulse = make_pulse(
            being=self.being,
            side="inside",
            status=str(self.state.get("status") or "unknown"),
            cadence_s=self.tick_s,
            ticks=int(self.state.get("ticks") or 0),
            started_at=str(self.state.get("started_at") or _utc_now()),
            last_tick_at=self.state.get("last_tick_at"),
            last_sync_at=self.state.get("last_tick_at") if self.state.get("status") == "awake" else self.state.get("last_sync_at"),
            last_event_at=self.state.get("last_event_at"),
            cursor=self.state.get("last_event_id"),
            summary=self.state.get("room"),
            reports_since_wake=int(self.state.get("events_seen") or 0),
            last_error=self.state.get("last_error"),
            consecutive_errors=1 if self.state.get("last_error") else 0,
        )
        merged = {**self.state, **pulse}
        _save_json_atomic(self.state_path, merged)
        return merged

    async def tick(
        self,
        *,
        pair: dict[str, str] | None = None,
        prime_pair: dict[str, str] | None = None,
        face_pair: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run one cadence tick: poll pair room, inspect face traces if applicable, persist state."""
        active_pair = pair if pair is not None else await self._fetch_pair(self.being)
        self.state["last_tick_at"] = _utc_now()
        self.state["ticks"] = int(self.state.get("ticks") or 0) + 1

        if active_pair is None:
            self.state["status"] = "waiting_for_registration"
            return self._persist_state()

        room_id = active_pair["room"]
        inside_id = active_pair["inside"]
        outside_id = active_pair["outside"]
        self.state["status"] = "awake"
        self.state["room"] = room_id
        self.state["inside"] = inside_id

        seen_list = list(self.state.get("seen_event_ids") or [])
        seen_set = set(seen_list)

        if self.being == "prime":
            settings = activity.limits()
            events = await self._poll_room_messages(room_id, inside_id, limit=settings["room_events"])
        else:
            events = await self._poll_room_messages(room_id, inside_id)
        new_events = []
        for ev in events:
            eid = str(ev.get("event_id") or "")
            if not eid or eid in seen_set:
                continue
            seen_set.add(eid)
            seen_list.append(eid)
            new_events.append(ev)
            self.state["last_event_id"] = eid

        # Send before advancing the cursor. A retry uses the same Matrix transaction.
        if self.being == "prime" and new_events:
            await self._answer_activity(active_pair, events, new_events, settings)
        if new_events:
            self.state["events_seen"] = int(self.state.get("events_seen") or 0) + len(new_events)
            # Keep a bounded rolling window of processed event IDs for idempotency.
            if len(seen_list) > 500:
                seen_list = seen_list[-500:]
            self.state["seen_event_ids"] = seen_list

        if self.being == "face":
            findings = self._inspect_new_face_traces()
            if findings:
                target_prime = prime_pair if prime_pair is not None else await self._fetch_pair("prime")
                proposal = {
                    "kind": "inside_proposal",
                    "from_being": "face",
                    "at": _utc_now(),
                    "findings": findings,
                }
                if target_prime is not None:
                    await self._send_room_message(
                        target_prime["room"],
                        target_prime["inside"],
                        json.dumps(proposal, ensure_ascii=False),
                    )
                    self.state["proposals_sent"] = int(self.state.get("proposals_sent") or 0) + 1
                else:
                    # Record locally in face's pair room so nothing is silently lost.
                    await self._send_room_message(
                        room_id,
                        inside_id,
                        json.dumps(proposal, ensure_ascii=False),
                    )
                    self.state["proposals_sent"] = int(self.state.get("proposals_sent") or 0) + 1
        elif self.being == "prime":
            for ev in new_events:
                if ev.get("sender") == outside_id or ev.get("sender") == inside_id:
                    body = str((ev.get("content") or {}).get("body") or "").strip()
                    if '"inside_proposal"' in body or '"being_report"' in body:
                        self.state["proposals_received"] = int(self.state.get("proposals_received") or 0) + 1
        else:
            # Dedicated sensory beings (e.g. `google`) forward new outside events to `prime` and `face`
            # in compact batches so Matrix event size limits never drop a whole backlog.
            def _compact_event_body(raw_body: str) -> dict[str, Any] | str:
                try:
                    parsed = json.loads(raw_body)
                except json.JSONDecodeError:
                    return raw_body
                items = parsed.get("events") if isinstance(parsed, dict) else None
                if not isinstance(items, list):
                    return parsed
                compact: list[dict[str, Any]] = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    compact.append({
                        k: it.get(k)
                        for k in ("kind", "id", "account", "subject", "summary", "from", "organizer", "date", "start", "end", "link")
                        if it.get(k) not in (None, "", [])
                    })
                return {"events": compact}

            outside_msgs = [
                {
                    "event_id": str(ev.get("event_id") or ""),
                    "body": _compact_event_body(str((ev.get("content") or {}).get("body") or "")),
                }
                for ev in new_events
                if ev.get("sender") == outside_id and str((ev.get("content") or {}).get("body") or "").strip()
            ]
            if outside_msgs:
                target_prime = prime_pair if prime_pair is not None else await self._fetch_pair("prime")
                target_face = face_pair if face_pair is not None else await self._fetch_pair("face")
                delivered_batches = 0
                batch_size = 10
                for i in range(0, len(outside_msgs), batch_size):
                    batch = outside_msgs[i : i + batch_size]
                    report = {
                        "kind": "being_report",
                        "from_being": self.being,
                        "at": _utc_now(),
                        "events": batch,
                    }
                    encoded = json.dumps(report, ensure_ascii=False)
                    sent_any = False
                    for target in (target_prime, target_face):
                        if target is not None:
                            await self._send_room_message(target["room"], target["inside"], encoded)
                            sent_any = True
                    if sent_any:
                        delivered_batches += 1
                        feed_path = self.state_path.parent / "reports_feed.jsonl"
                        feed_path.parent.mkdir(parents=True, exist_ok=True)
                        with feed_path.open("a", encoding="utf-8") as fh:
                            fh.write(encoded + "\n")
                if delivered_batches:
                    self.state["proposals_sent"] = int(self.state.get("proposals_sent") or 0) + delivered_batches

        return self._persist_state()

    async def run_forever(self) -> None:
        log.info("starting %s-inside loop (tick=%ss)", self.being, self.tick_s)
        while True:
            try:
                snap = await self.tick()
                log.info(
                    "%s-inside tick=%s status=%s events_seen=%s proposals_sent=%s proposals_received=%s",
                    self.being,
                    snap.get("ticks"),
                    snap.get("status"),
                    snap.get("events_seen"),
                    snap.get("proposals_sent"),
                    snap.get("proposals_received"),
                )
            except Exception as exc:
                self.state["status"] = "error"
                self.state["last_error"] = str(exc)
                _save_json_atomic(self.state_path, self.state)
                log.exception("%s-inside tick failed: %s", self.being, exc)
            await asyncio.sleep(self.tick_s)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a live ZAUM inside cadence loop.")
    parser.add_argument("--being", required=True, help="Registered being name (e.g. face, prime)")
    parser.add_argument("--tick-s", type=float, default=float(os.environ.get("ZAUM_INSIDE_TICK_S", "10")))
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    data_dir = Path(os.environ.get("ZAUM_DATA_DIR_CONTAINER", "/data"))
    cfg_path = data_dir / "zaum-api-config.json"
    api_cfg = _load_json(cfg_path, {})
    dsn = os.environ.get("ZAUM_MODELS_DSN") or str(api_cfg.get("models_dsn") or "postgresql://zaum_api@postgres:5432/zaum")
    homeserver = os.environ.get("ZAUM_HOMESERVER") or str(api_cfg.get("homeserver") or "http://synapse:8008")
    as_token_path = Path(os.environ.get("ZAUM_AS_TOKEN_PATH") or str(data_dir / "credentials" / "as-token"))
    if not as_token_path.is_file():
        raise FileNotFoundError(f"Synapse appservice token not found at {as_token_path}")
    as_token = as_token_path.read_text(encoding="utf-8").strip()

    state_path = data_dir / "inside_state" / f"{args.being}.json"
    face_memory_dir = Path(os.environ.get("ZAUM_FACE_MEMORY_DIR") or str(data_dir / "face_memory"))

    loop = InsideLoop(
        being=args.being,
        dsn=dsn,
        homeserver=homeserver,
        as_token=as_token,
        state_path=state_path,
        face_memory_dir=face_memory_dir,
        tick_s=args.tick_s,
    )

    async def _run() -> None:
        try:
            await loop.run_forever()
        finally:
            await loop.close()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
