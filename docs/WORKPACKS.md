# Parallel Multi-Agent Workpacks (`z4um41`)

All workpacks target `z4um41` anchored on branch `main`. Each session should create its own branch off `main`, stick strictly to its owned files/directories, keep documentation leading and up to date, and never introduce private host names or personal identifiers or cross-import `api.*`/`inside.*`/`host.*` into `outsides/`.

---

## Workpack A — Native iOS & Native Android Mobile Outside Hosts
- **Branch**: `feat/mobile-native-clients` (branched from `main`)
- **Owned Directories**: `clients/ios/`, `clients/android/`
- **Specs to Read First**: `docs/SPEC.md`, `docs/BEINGS.md`, `docs/SOMA_WITNESS.md`, `docs/MOBILE_PROTOCOL.md`
- **Mission**:
  1. Scaffold `clients/ios/` (Swift 6 / SwiftUI / XcodeGen `project.yml`) and `clients/android/` (Kotlin / Jetpack Compose / Gradle):
     - Login/Claim flow + WebSocket Voice Face client (`/ws/voice`, speaks-first UI + CallKit/Telecom audio + 1-tap `/v1/console` approval cards & sleep switches).
     - Hardware keypair generation & observation signer (Secure Enclave / StrongBox) matching `witness/device.py` Ed25519 signature + `prev_device_hash` chaining + local SQLite/Room offline queue syncing opportunistically to `POST /v1/soma/observations`.
     - Deterministic `soma` sensor aggregators (iOS: CoreMotion, CMAltimeter barometer, UWB `NearbyInteraction`, ARKit LiDAR `RoomPlan` mesh digest; Android: SensorManager IMU/barometer/temp/humidity/lux, UWB/BLE distance, ARCore depth digest, non-recording SPL FFT features).
     - Separate scoped modules & OS permission prompts for `vital` (HealthKit / Health Connect), `capture` (Camera/Share Sheet), `sentinel` (alerts), and platform-specific `comms`/`hands` (Android NotificationListener/SMS/Accessibility; iOS App Intents/Shortcuts).
- **Verify**: Swift & Gradle unit tests covering `SomaObservationWindow` serialization, offline chain continuity, and `coupling_state` separation.

---

## Workpack B — Production POTS / Twilio PSTN & Sponsor Billing Portal
- **Branch**: `feat/pots-pstn-and-sponsorship-ui` (branched from `main`)
- **Owned Files**: `outsides/face/pots.py`, `outsides/face/twilio.py`, `host/sponsorship.py`, `host/app.py`, `tests/test_pots_auth.py`, `tests/test_sponsorship.py`
- **Specs to Read First**: `docs/POTS_AUTH.md`, `docs/SPONSORSHIP.md`, `docs/SPEC.md`
- **Mission**:
  1. Add Twilio request signature validation (`X-Twilio-Signature` via `twilio` credential in custody) and real Twilio REST outbound callback trigger (`twilio_callback`) for Tier 2 POTS high-risk verification (`outsides/face/pots.py`).
  2. Add printable HTML/PDF Challenge Card sheet renderer (`GET /v1/pots/challenge-card/print`) alongside `render_printable_text()`.
  3. Add interactive Sponsor Portal HTML (`/sponsor`) in `host/app.py` backed by `/v1/host/sponsors/{sponsor_id}/summary` & `/v1/host/sponsorships/{guest}` showing ONLY aggregate spend/caps with 1-click limit updates (never exposing guest memory/secrets).
- **Verify**: `.venv/bin/python -m pytest tests/test_pots_auth.py tests/test_sponsorship.py tests/test_face_outside.py tests/test_host_control_plane.py -q`.

---

## Workpack C — Dual-Anchor Held History Witness & Bitcoin OTS Upgrade Daemon
- **Branch**: `feat/witness-ots-spv` (branched from `main`)
- **Owned Files**: `witness/ots.py`, `witness/verify.py`, `witness/daemon.py`, `witness/device.py`, `tests/test_witness.py`, `tests/test_soma_witness.py`
- **Specs to Read First**: `docs/SOMA_WITNESS.md`, `docs/SPEC.md`
- **Mission**:
  1. Implement real OTS `.ots` binary proof upgrading & compact Bitcoin block header SPV Merkle-root verification inside `witness/ots.py` and `witness/verify.py`.
  2. Wire automatic `witness/daemon.py` periodic upgrade passes for pending OTS proofs + optional hardware attestation verification hook.
  3. Keep constant power-of-two slot indistinguishability and zero external network dependencies in `witness/verify.py` (offline verification stays 100% air-gap capable).
- **Verify**: `.venv/bin/python -m pytest tests/test_witness.py tests/test_soma_witness.py -q`.
