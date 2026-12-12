# ZAUM Native iOS Client (`clients/ios/`)

Native Swift 6 / SwiftUI iPhone application and reusable `ZaumCore` Swift Package for ZAUM (`docs/MOBILE_PROTOCOL.md`, `docs/SOMA_WITNESS.md`).

## Components

- **`ZaumCore/`**: Zero-dependency Swift 6 SwiftPM package:
  - `CanonicalJSON` — byte-for-byte compatible canonical JSON + SHA-256 matching Python `witness.store.canonical_json`
  - `SomaSigner` & `SomaObservationQueue` — Keychain-backed Ed25519 signing + persistent monotonic `seq` / `prev_device_hash` offline queue
  - `ZaumAPIClient` — `/healthz`, `/v1/console`, `/v1/outside/action-requests/{id}/decision`, `/v1/beings/{being}/outside-state`, `/v1/soma/observations`, `/v1/soma/state`
  - `VoiceFaceClient` — live speaks-first WebSocket (`/ws/voice`) client
  - `SomaSensorCollector` — explicit separation of `PhoneState`, `CouplingState`, `PersonState` (never inventing certainty when `unobserved`), and `WorldState`
- **`ZaumApp/` & `ZaumApp.xcodeproj`**: SwiftUI iOS 17+ app featuring Onboarding/Pairing, Voice & Chat Face (`AVAudioRecorder` + TTS), Owner Console approvals & sleep switches, and live `soma` observation signing & Witness sync.

## Verify & Build

Run unit tests for `ZaumCore`:

```bash
cd clients/ios/ZaumCore
swift test --disable-sandbox
```

Build `ZaumApp` for iOS Simulator (zero signing required):

```bash
xcodebuild \
  -project clients/ios/ZaumApp.xcodeproj \
  -scheme ZaumApp \
  -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO \
  build
```

To run on a physical iPhone in Xcode, open `clients/ios/ZaumApp.xcodeproj`, pick your Apple Developer Team under **Signing & Capabilities**, and press **Run**.
