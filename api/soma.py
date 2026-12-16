"""Soma physical body & world observation store with hardware signature + chain verification."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

import asyncpg
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from witness.device import verify_device_observation
from witness.store import WitnessStore
from .problems import Failure, event


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PhoneState(Input):
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    altitude_m: float | None = None
    motion: str | None = None
    orientation: dict[str, float] | None = None
    charging: bool = False
    battery_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    thermal_bias_c: float | None = None


class CouplingState(Input):
    mode: Literal["in_hand", "on_body", "nearby_stationary", "charging_desk", "separated", "unknown"]
    p_attached: float = Field(ge=0.0, le=1.0)
    distance_m: float | None = Field(default=None, ge=0.0)
    signals: list[str] = Field(default_factory=list)


class PersonState(Input):
    status: Literal["observed", "inferred", "unobserved"]
    activity: str | None = None
    location_confidence: float = Field(ge=0.0, le=1.0)
    unobserved_since: datetime | None = None


class WorldState(Input):
    pressure_hpa: float | None = Field(default=None, gt=0.0)
    temp_c: float | None = None
    humidity_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    lux: float | None = Field(default=None, ge=0.0)
    spl_db: float | None = None
    lidar_mesh_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


RadioSignal = Literal["unavailable"] | list[dict[str, Any]] | dict[str, Any]


class RadioState(Input):
    """Observed radio surroundings; platform-withheld signals are recorded as 'unavailable', never absent."""

    cell: RadioSignal = "unavailable"
    wifi: RadioSignal = "unavailable"
    bluetooth: RadioSignal = "unavailable"
    satellite: RadioSignal = "unavailable"


class SomaObservationWindow(Input):
    device_id: str = Field(pattern=r"^[A-Za-z0-9._-]{2,64}$")
    seq: int = Field(gt=0, strict=True)
    prev_device_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    recorded_at: datetime
    phone_state: PhoneState
    coupling_state: CouplingState
    person_state: PersonState
    world_state: WorldState = Field(default_factory=WorldState)
    radio_state: RadioState | None = None


class SignedSomaObservation(Input):
    device_pubkey_pem: str = Field(min_length=1)
    observation: dict[str, Any]
    observation_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    device_signature_b64: str = Field(min_length=1)


class SomaIngestBatch(Input):
    observations: list[SignedSomaObservation] = Field(min_length=1, max_length=256)


class SomaStore:
    """Verified observations in Postgres.

    With a `witness`, each ingest commits its observations before it returns. Without one, rows keep
    `witness_commit_hash` NULL until the witness daemon commits them on its next tick.
    """

    def __init__(self, pool: asyncpg.Pool, witness: WitnessStore | None = None):
        self.pool = pool
        self.witness = witness

    async def ingest_batch(self, actor: str, batch: SomaIngestBatch) -> dict[str, Any]:
        verified_items: list[tuple[SomaObservationWindow, str, str, str, dict[str, Any]]] = []
        for item in batch.observations:
            raw_dict = item.model_dump(mode="json")
            try:
                verify_device_observation(raw_dict)
                obs = SomaObservationWindow.model_validate(item.observation)
            except (ValueError, ValidationError) as exc:
                raise Failure(422, "soma-signature", f"Hardware observation validation failed: {exc}") from None
            verified_items.append((obs, item.observation_hash, item.device_pubkey_pem, item.device_signature_b64, raw_dict))

        # Group/validate chain order per device
        by_device: dict[str, list[tuple[SomaObservationWindow, str, str, str, dict[str, Any]]]] = {}
        for entry in verified_items:
            by_device.setdefault(entry[0].device_id, []).append(entry)

        inserted_for_witness: list[dict[str, Any]] = []
        accepted = 0
        replayed = 0

        async with self.pool.acquire() as conn, conn.transaction():
            for device_id, entries in by_device.items():
                tail = await conn.fetchrow(
                    "SELECT seq, observation_hash FROM api.soma_observations "
                    "WHERE device_id = $1 ORDER BY seq DESC LIMIT 1",
                    device_id,
                )
                expected_seq = (tail["seq"] + 1) if tail is not None else 1
                expected_prev = tail["observation_hash"] if tail is not None else None

                for obs, obs_hash, dev_pub, dev_sig, raw_dict in entries:
                    existing = await conn.fetchrow(
                        "SELECT obs_id, device_id, seq, observation_hash, witness_commit_hash "
                        "FROM api.soma_observations WHERE observation_hash = $1",
                        obs_hash,
                    )
                    if existing is not None:
                        if existing["device_id"] != device_id or existing["seq"] != obs.seq:
                            raise Failure(409, "soma-chain", "Observation hash conflicts with stored device/seq")
                        replayed += 1
                        continue

                    if obs.seq != expected_seq or obs.prev_device_hash != expected_prev:
                        raise Failure(
                            409,
                            "soma-chain",
                            f"Broken device chain for {device_id}: expected seq={expected_seq}, prev={expected_prev}",
                        )

                    await conn.execute(
                        "INSERT INTO api.soma_observations ("
                        "device_id, seq, prev_device_hash, observation_hash, device_pubkey_pem, "
                        "device_signature_b64, recorded_at, payload_json"
                        ") VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)",
                        device_id,
                        obs.seq,
                        obs.prev_device_hash,
                        obs_hash,
                        dev_pub,
                        dev_sig,
                        obs.recorded_at,
                        json.dumps(raw_dict["observation"]),
                    )
                    inserted_for_witness.append({
                        "kind": "soma_observation",
                        "id": obs_hash,
                        "body": raw_dict,
                    })
                    expected_seq += 1
                    expected_prev = obs_hash
                    accepted += 1

            witness_commits: list[str] = []
            if self.witness is not None and inserted_for_witness:
                queue = list(inserted_for_witness)
                while queue:
                    commit, queue = self.witness.commit_tick(queue)
                    witness_commits.append(commit["commit_hash"])
                    committed_ids = [
                        rec["id"]
                        for rec in inserted_for_witness
                        if rec["id"] not in {r["id"] for r in queue}
                    ]
                    if committed_ids:
                        await conn.execute(
                            "UPDATE api.soma_observations SET witness_commit_hash = $2 "
                            "WHERE observation_hash = ANY($1::text[]) AND witness_commit_hash IS NULL",
                            committed_ids,
                            commit["commit_hash"],
                        )

        event("soma-observations-ingested", status=200, actor=actor)
        return {
            "accepted": accepted,
            "replayed": replayed,
            "witness_commits": witness_commits,
            "witness_head": self.witness.head() if self.witness is not None else None,
        }

    async def latest_state(self, device_id: str | None = None) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            if device_id is not None:
                row = await conn.fetchrow(
                    "SELECT device_id, seq, prev_device_hash, observation_hash, recorded_at, "
                    "payload_json, witness_commit_hash FROM api.soma_observations "
                    "WHERE device_id = $1 ORDER BY seq DESC LIMIT 1",
                    device_id,
                )
                counts = await conn.fetchrow(
                    "SELECT COUNT(*) AS total, COUNT(witness_commit_hash) AS anchored "
                    "FROM api.soma_observations WHERE device_id = $1",
                    device_id,
                )
            else:
                row = await conn.fetchrow(
                    "SELECT device_id, seq, prev_device_hash, observation_hash, recorded_at, "
                    "payload_json, witness_commit_hash FROM api.soma_observations "
                    "ORDER BY obs_id DESC LIMIT 1"
                )
                counts = await conn.fetchrow(
                    "SELECT COUNT(*) AS total, COUNT(witness_commit_hash) AS anchored FROM api.soma_observations"
                )

        if row is None:
            return {"latest": None, "total_observations": 0, "anchored_observations": 0}
        payload = json.loads(row["payload_json"]) if isinstance(row["payload_json"], str) else row["payload_json"]
        latest = {
            "device_id": row["device_id"],
            "seq": row["seq"],
            "prev_device_hash": row["prev_device_hash"],
            "observation_hash": row["observation_hash"],
            "recorded_at": jsonable_encoder(row["recorded_at"]),
            "witness_commit_hash": row["witness_commit_hash"],
            **payload,
        }
        return {
            "latest": latest,
            "total_observations": counts["total"],
            "anchored_observations": counts["anchored"],
        }
