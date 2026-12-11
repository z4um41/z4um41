# Mobile Native Client Protocol (`clients/ios` & `clients/android`)

ZAUM ships **independent native clients** — Swift/SwiftUI for iOS (`clients/ios/`) and Kotlin/Compose for Android (`clients/android/`) — rather than a lowest-common-denominator JS wrapper, so each OS's hardware sensors and automation APIs are used to the fullest.

## Authentication & Outside Identity

- Both clients pair via **Claim URL / Owner Token** (from Web/host onboarding) and generate hardware-backed Ed25519 keys in **Secure Enclave** (iOS) or **StrongBox Keystore** (Android).
- Each active mobile outside (`face`, `comms`, `soma`, `vital`, `chronicle`, `capture`, `sentinel`, `hands`) mints short-lived `SPIFFE <local_jwt>` tokens (`ttl_s <= 120s`) scoped strictly to its own registration.

## Endpoints Consumed

| Surface | Transport | Contract |
| :--- | :--- | :--- |
| **`face` live voice** | WebSocket `/ws/voice` (`outsides/face`) | Speaks first on connect; text + binary/base64 audio; barge-in `interrupt` -> `clear` |
| **Action Approvals & Console** | `GET /v1/console`, `POST /v1/outside/action-requests/{id}/decision`, `PUT /v1/beings/{b}/outside-state` | 1-tap Approve / Standing Grant / Deny and Sleep / Wake switches |
| **`soma` instrument sync** | `POST /v1/soma/observations` | Hardware-signed chained `SomaObservationWindow` batches synced opportunistically |
| **Other outside events** | `POST /v1/dialogue` (idempotent `transaction_id`), `POST /v1/outside/action-requests`, `POST /v1/outside/actions` | Durable offline queue with deterministic UUID/sequence transaction keys |
