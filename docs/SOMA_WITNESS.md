# `soma` & Dual-Anchor Held History Witness Contract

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
