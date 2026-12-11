# ZAUM Specification

**ZAUM** is an open-source, self-sovereign personal AI. It requires **no network effect** to work (`N = 1`): one person with one container stack (or one hosted stack) has a complete system. Social spread is purely additive: an existing user can co-host isolated stacks for others and onboard them live by voice.

## Core Principles

1. **Inside / Outside Split**:
   - **Insides** (`inside/`) reason inside bounded context windows using explicit facts and durable stores.
   - **Outsides** (`outsides/`) touch external APIs, sensors, telephony, and UIs. They hold zero direct database credentials and speak only over Zaum HTTP.
2. **Matrix as Sole Pair Record**:
   - Every inside/outside pair communicates through one private Matrix room with durable idempotency (`api.dialogue_idempotency`).
3. **Zero Silent Fallbacks & Metered Execution**:
   - Model calls declare explicit routes (`apis/model/providers.py`) metered against an open spending envelope. Missing or failing routes fail loudly (`application/problem+json`).
4. **Custody & Exact-Action Gates (`api/custody.py`)**:
   - External credentials stay encrypted at rest (`AES-256-GCM` with `(being, name, version)` AAD).
   - World-changing actions require an exact-action gate bound to an inside pair-room `$event_id`.
5. **Held History Witness (`witness/`)**:
   - Durable observations, receipts, and spatial/biometric anchors are packed into fixed power-of-two salted Merkle slots with indistinguishable fillers, signed with Ed25519, and optionally anchored via OpenTimestamps onto Bitcoin.
6. **Client Continuum (All Backed by One Stack)**:
   - **POTS / Landline** (`outsides/face/pots.py`) → **Web Console & Voice Face** (`api/ui.py`, `outsides/face/`) → **Native iOS & Native Android** (`docs/MOBILE_PROTOCOL.md`).
7. **Co-Hosted Patronage (`Sponsor ≠ Owner`)**:
   - A paying user can sponsor isolated stacks for friends/family with hard spend caps and zero visibility into the guest's memory, dialogue, sensors, or credentials (`host/sponsorship.py`).
