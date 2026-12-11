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
