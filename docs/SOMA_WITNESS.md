# `soma` & Dual-Anchor 3d (the witness) Contract

> **Why Bitcoin?** `3d` does not use Bitcoin as a currency or store private data on-chain. It uses the chain strictly as a neutral, distributed **public clock**—anchoring compact aggregated Merkle roots (`.ots`) so no single vendor, lab, or state can silently backdate or rewrite history.

`soma` models three distinct quantities over time — **Phone**, **Phone↔Person Coupling**, and **Person + World** — so ZAUM never mistakes a phone sitting on a desk for a motionless person.

## Observation Window Schema (`api/soma.py`)

Each signed window submitted to `POST /v1/soma/observations` contains:

- `device_id`: hardware identifier (`^[A-Za-z0-9._-]{2,64}$`)
- `seq`: monotonically increasing per-device integer (`>= 1`)
- `prev_device_hash`: lowercase 64-hex SHA-256 of the previous observation (`null` only when `seq == 1`)
- `recorded_at`: UTC ISO-8601 timestamp
- `phone_state`: `{lat, lon, altitude_m, motion, orientation, charging, battery_pct, thermal_bias_c}`
- `coupling_state`: `{mode: "in_hand"|"on_body"|"nearby_stationary"|"charging_desk"|"separated"|"unknown", p_attached: 0.0..1.0, distance_m, signals: [...]}`
- `person_state`: `{status: "observed"|"inferred"|"unobserved", activity, location_confidence: 0.0..1.0, unobserved_since}`
- `world_state`: `{pressure_hpa, temp_c, humidity_pct, lux, spl_db, lidar_mesh_sha256}`

## 3-Layer Offline Verification (`witness/device.py` + `witness/verify.py`)

1. **Layer 1 (Hardware Provenance)**: Native client signs `canonical_json(observation)` with its Secure Enclave / StrongBox Ed25519 key (`device_signature_b64`, `observation_hash`) and chains `prev_device_hash`. Works offline indefinitely.
2. **Layer 2 (Constant-Shape Witness)**: Lazy sync submits observation hashes to `WitnessStore`, which seals fixed power-of-two salted Merkle slots padded with indistinguishable fillers and signs the commit root with the installation Ed25519 key.
3. **Layer 3 (Bitcoin OpenTimestamps)**: Witness submits commit hashes to 2+ OTS calendars; `python -m witness.verify <disclosure.json>` verifies all three layers offline.

## OpenTimestamps `.ots` Upgrade Lifecycle (`witness/ots.py` + `witness/daemon.py`)

- `submit_commit(...)` posts the 32-byte commit digest to 2+ calendars and persists proofs with `"status": "pending"` and derived `/timestamp/<commitment_hex>` upgrade URLs.
- `upgrade_proof(...)` and `upgrade_pending_proofs(store, ...)` poll calendar upgrade endpoints:
  - HTTP `404` / `202` (or incomplete/unverified payloads) keep `"status": "pending"` and **never** promote to `"confirmed"`.
  - When a completed Bitcoin attestation payload (JSON or binary OTS BitcoinBlockHeaderAttestation) is returned, it is verified through `confirm_proof(...)` (including optional `btc_headers` verification) before marking `"status": "confirmed"` with `btc_block_height` and `btc_block_hash`, and persisted atomically via `store.save_ots_proofs(...)`.
- The single-writer daemon exposes `upgrade_tick(store, ...)` and runs opportunistic upgrades in `tick_once(..., upgrade_pending=True)` without blocking or failing commit ticks.
- When a Bitcoin header carries `merkle_root`, `confirm_proof(...)` replays the proof's op-tree from the commit hash and refuses the proof unless it ends at that root. `merkle_root` is hex, in either byte order. A verifier that passes headers without `merkle_root` compares only the height and block hash, which does not tie the proof to the commit. The verification summary reports which check ran in `ots_op_tree_verified`.
- A calendar's upgrade starts at the pending commitment. `upgrade_proof(...)` prefixes it with the stored pending path, so a saved proof always starts at the commit hash.

## Who writes the chain (`witness/store.py` + `witness/daemon.py`)

- Each commit holds an exclusive `flock` on `.lock` in the store directory, so concurrent writers extend one chain. Files are replaced whole, and `HEAD` moves last.
- `ZAUM_WITNESS_WRITER` (or `witness_writer` in the API configuration) names the writer of observations:
  - `daemon`, set in `deploy/vps/compose.prod.yaml` and in hosted stacks (`host/provisioner.py`): the API stores observations with `witness_commit_hash` NULL. The daemon commits them on its next tick and writes the commit hash back. One tick holds at most `ZAUM_WITNESS_SLOTS` entries across receipts and observations, oldest first.
  - `api`, the default when the setting is absent, as in the local `compose.yaml`: each ingest commits its observations before it returns.
- The daemon checks each observation's device signature before it commits. It logs an observation that fails and leaves it unanchored.

## Selective disclosure over HTTP (`api/app.py`)

Both routes accept only the owner.

- `GET /v1/witness/records` lists the `kind`, `record_id` and `commit_hash` of each entry you can disclose. It never returns salts or entry bodies.
- `POST /v1/witness/disclose` with `{"kind": ..., "record_id": ...}` returns the disclosure bundle for that one entry, after the API verifies it. Save the response and check it offline with `python -m witness.verify`.

## Provenance Memory (`witness/provenance.py`)

- `ProvenanceMemoryIndex` and `link_memory_to_witness(...)` seal durable memory entries and summaries (`memory_id`, `content_sha256`, `created_at`, `source_kind`) as `memory_provenance` records in `WitnessStore`.
- `verify_memory_provenance(bundle, ...)` verifies any memory claim completely offline via `witness.verify.verify_bundle`, checking both the Witness cryptographic inclusion proof and the expected content digest.

## Inside Auth-Mail Witness Recording (`witness/auth_mail.py`)

- Outsides (`outsides/google`, `outsides/imap`) pass raw unjudged `kind: "mail"` envelopes inward without classification.
- On the inside, `judge_mail(...)` and `record_auth_mail_judgment(store, mail_event)` classify inbound mail into `auth_otp`, `auth_link`, `security_alert`, or `regular_mail`, redact sensitive OTP codes and auth URLs from subjects, hash detected secrets into `secret_sha256` / `secret_hashes` (**never** storing raw plaintext OTPs, login tokens, or raw email bodies in Witness), and commit a verifiable `auth_mail_judgment` selective-disclosure receipt.
