# ZAUM Native Android Client (`clients/android/`)

Native Kotlin / Jetpack Compose Android application and pure-JVM `zaum-core` protocol library for ZAUM (`docs/MOBILE_PROTOCOL.md`, `docs/SOMA_WITNESS.md`).

## Modules

- **`:zaum-core`** (Pure JVM 17 Kotlin library):
  - `CanonicalJSON` — byte-for-byte compatible canonical JSON + SHA-256 matching Python `witness.store.canonical_json` and Swift `CanonicalJSON.swift`
  - `SomaSigner` & `SomaObservationQueue` — JCA Ed25519 signing (X.509 SPKI PEM) with monotonic `seq`, `prev_device_hash` chaining, and durable offline JSON queue
  - `ZaumAPIClient` — Bearer-authenticated OkHttp REST client for `/healthz`, `/v1/console`, `/v1/outside/action-requests/{id}/decision`, `/v1/beings/{being}/outside-state`, `/v1/soma/observations`, and `/v1/soma/state`
  - `VoiceFaceClient` — OkHttp WebSocket client for `/ws/voice` (speaks-first greeting, text/audio turns, barge-in `interrupt` -> `clear`, `audio/mpeg` ElevenLabs and `audio/wav` mock payloads)
- **`:app`** (Jetpack Compose Material 3 Android app, `minSdk = 26`, `compileSdk = 35`):
  - `OnboardingScreen` — pair with ZAUM API + Voice Face using Owner Bearer Token
  - `VoiceFaceScreen` — live speaks-first voice/text session with barge-in interrupt and audio playback
  - `ConsoleScreen` — 1-tap Approve / Standing Grant / Deny for pending actions and Sleep / Wake switches per being
  - `SomaWitnessScreen` & `SomaSensorCollector` — Android `SensorManager` (accelerometer, barometer, ambient temp, humidity, light) + `BatteryManager` feeding explicit Phone / Coupling / Person / World observation windows

## Build & Test

Run pure-JVM `zaum-core` unit tests (requires JDK 17 and Gradle 8.10.2):

```bash
gradle -p clients/android :zaum-core:test
```

Build the Android debug APK from the CLI:

```bash
gradle -p clients/android :app:assembleDebug
```

## Run in Android Studio / Emulator

1. Open `clients/android/` in Android Studio (Ladybug or newer) with JDK 17.
2. Start your local ZAUM stack (API on port `8000`, Voice Face on port `8090`).
3. Launch an Android Emulator (API 33+ recommended for native JCA Ed25519) and run the `:app` configuration.
4. In the pairing screen, use the Android emulator host loopback addresses:
   - API Base URL: `http://10.0.2.2:8000`
   - Voice Face URL: `http://10.0.2.2:8090`
   - Owner Bearer Token: your ZAUM owner token
