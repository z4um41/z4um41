# POTS-Only Step-Up Authentication Protocol

POTS (`outsides/face/pots.py`) makes a regular landline telephone a complete, zero-screen interface to ZAUM. Because Caller ID can be spoofed and voice can be cloned, privilege escalates in three explicit code-enforced tiers.

## Tiers

| Tier | Trigger | Auth Proof | Allowed Capabilities |
| :--- | :--- | :--- | :--- |
| **Tier 0 (`comms`)** | Any caller dials the ZAUM number | None | Smart voicemail & call screening; leaves transcript/note for owner |
| **Tier 1 (`face` read/talk)** | Owner presses `*` during greeting + enters DTMF PIN | Salted `sha256` DTMF PIN (`>= 6` digits; lockout after 5 bad tries) | Conversational `face`, read mail/calendar/alerts, reminders, put outsides to sleep |
| **Tier 2 (`face` outbound actions)** | Action request on internet/world | Spoken verbatim diff + DTMF confirm; high-risk actions also require **PSTN Outbound Callback** to registered landline + one single-use **Challenge Card** code (`A1`–`D6`) | `gmail.send`, `twilio.send_sms`, payments, contacts/credential changes |

## Threat Mitigations

- **Inbound Caller-ID Spoofing**: High-risk Tier 2 actions hang up and place a fresh PSTN call back to the pre-registered landline number.
- **Voice Cloning Deepfakes**: Voice biometrics are never sole proof. High-risk Tier 2 asks for a random slot (e.g., `B4`) from a printed 24-slot physical Challenge Card kept beside the telephone.
- **Ledger Parity**: Every DTMF / Challenge Card approval writes the same custody action-gate receipt as Web or mobile 1-tap approvals.

## Twilio Webhook Hardening & Routes

- **Signature Verification**: Set `ZAUM_TWILIO_AUTH_TOKEN` to enforce standard Twilio HMAC-SHA1 + base64 `X-Twilio-Signature` verification (`outsides/face/twilio.py:verify_twilio_signature`) on all `/twilio/*` HTTP POST webhooks. Missing or invalid signatures return HTTP `403`. Unsigned POST requests are permitted only when `ZAUM_TWILIO_AUTH_TOKEN` is unset in local development.
- **POTS Endpoints**:
  - `POST /twilio/pots/incoming`: Tier 0 voicemail prompt with `*` DTMF owner handoff.
  - `POST /twilio/pots/pin` (and `/twilio/pots/auth`): Tier 1 DTMF PIN gather and verification with lockout enforcement.
  - `POST /twilio/pots/action-confirm` (and `/twilio/pots/approve`): Tier 2 DTMF + high-risk PSTN callback and single-use Challenge Card verification.

## ElevenLabs Voice Pipeline

Select the explicit ElevenLabs TTS pipeline (`outsides/face/elevenlabs.py`) with `ZAUM_VOICE_PIPELINE=elevenlabs` (never silent fallback; missing `ELEVENLABS_API_KEY` raises `ValueError`):

- `ELEVENLABS_API_KEY` (required): API key sent via `xi-api-key`.
- `ELEVENLABS_VOICE_ID` (optional, default `21m00Tcm4TlvDq8ikWAM`): Target ElevenLabs voice ID.
- `ELEVENLABS_MODEL_ID` (optional, default `eleven_turbo_v2_5`): Target ElevenLabs TTS model ID.
- Output formats: `mp3_44100_128` (`audio/mpeg`) for Web/iOS `/ws/voice`, and `ulaw_8000` (`audio/mulaw`) for `/twilio/media-stream`.
