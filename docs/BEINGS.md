# Canonical Being Topology

Each capability domain runs as an isolated **Inside / Outside pair** with its own Matrix room, memory grants, spend envelope share, exact-action gate, and independent `awake`/`asleep` switch.

| Being | Scope | Runs Where | Sleep / Privacy Boundary |
| :--- | :--- | :--- | :--- |
| **`prime`** | Installation supervisor, child birth, memory synthesis, policy coordination | Core node (`outsides/prime/`) | Coordinates children; gated on system mutations |
| **`face`** | **You ↔ Your ZAUM** — direct voice, chat, 1-tap approvals, phone-to-phone onboarding | Web + POTS + Native iOS + Native Android | Strictly 1:1 with the owner; never receives third-party inbound mail/messages |
| **`comms`** | **Other People ↔ Your ZAUM** — third-party calls, SMS, Android NotificationListener (WhatsApp/Signal), Gmail/IMAP | Phone outside + server connectors (`outsides/google`, `outsides/imap`) | Outbound messages strictly exact-action gated |
| **`soma`** | **Physical Body & World Model** — IMU kinematics, barometer, ambient temp/humidity, lux, SPL (features only), GNSS, UWB/BLE phone-to-person coupling/distance, intentional LiDAR/ToF geometry | Native iOS + Native Android (`api/soma.py`, `witness/device.py`) | Never streams 100 Hz telemetry; emits compact hardware-signed observation windows with explicit uncertainty |
| **`vital`** | **Biological State** — HealthKit / Health Connect (sleep, HRV, heart rate, workouts) | Native iOS + Native Android | Independent kill-switch & local-model preference; cross-validates `soma` coupling |
| **`chronicle`** | **Intentional Time & Contacts** — Calendar, Reminders, Contacts, geofenced places | Phone + Google Calendar sync | One-tap sleep for location/schedule isolation |
| **`capture`** | **Intentional User Artifacts** — Camera captures, screenshots, voice memos, Share Sheet links/PDFs, manual room scans | Native iOS + Native Android | Triggered only by explicit user action |
| **`sentinel`** | **Integrity & Security Alerts** — 2FA/OTP mail notices, login alerts, bank spend alerts, Witness anchoring | Phone + `outsides/imap` | Read-only alerting + Witness sealing; stays awake independently |
| **`hands`** | **Scoped App Automation** — iOS App Intents/Shortcuts; Android Intents & scoped Accessibility | Native iOS + Native Android | Strict per-app allowlist + per-step approval |
