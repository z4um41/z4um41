# ZAUM Open — Unified Sovereign Personal AI

**ZAUM** is an open-source, self-sovereign Personal AI architecture built around strict structural separation between reasoning (**Insides**), external agency & interfaces (**Outsides**), and cryptographic accountability (**3d**, the witness).

Rather than trusting one cloud vendor's opaque assistant with your keys, mail, voice, and memory, ZAUM puts **you** in control: every external credential stays encrypted in custody, every world-changing action requires an explicit exact-action gate bound to Matrix dialogue, every model call is explicitly routed & metered without silent fallbacks, and your entire history can be inspected, selectively edited, wiped, exported, and cryptographically verified offline.

---

## Core Architectural Invariants

1. **Insides & Outsides**:
   - **Insides** (`inside/`) reason inside a bounded context window (`inside/gate.py` + `inside/context.py`) using facts and durable dialogue/work stores.
   - **Outsides** (`outsides/`) hold external interfaces (Voice/Web Face, Gmail/Calendar, read-only IMAP, Prime supervisor) and communicate **only** over Zaum API HTTP (`outsides/common/`), never importing `api.*` or `inside.*`.
2. **Matrix as Sole Pair Record**:
   - Every inside/outside pair speaks in one private Matrix room with durable idempotent receipts (`api/dialogue.py` + `api.dialogue_idempotency`).
3. **Zero Silent Fallbacks & Metered Execution**:
   - Explicit routing across OpenAI, Anthropic, Google Gemini, OpenRouter, HuggingFace, Ollama/local chat, Whisper/OpenAI STT, and ElevenLabs/OpenAI/Piper TTS (`apis/model/providers.py`). Missing or failing routes fail loudly with RFC 9457 `application/problem+json`.
4. **Outside Credential Custody & Exact-Action Gates (`api/custody.py`)**:
   - Secrets (`AES-256-GCM` with `(being, name, version)` AAD) are never exposed in list APIs and only released on audited calls with `Cache-Control: no-store`.
   - External side effects (`gmail.send`, `calendar.create_event`, `twilio.send_sms`, `prime.*`) require `/v1/outside/action-requests` bound to a verified pair-room `$event_id`, with owner/Prime approval (`Allow Once`, `Approve Standing`, or `Deny`) and `awake`/`asleep` kill-switches.
5. **3d, the witness (`witness/`)**: the record of your own presence that you keep and you choose when to show. Read it as *ed* (עֵד), the Hebrew for witness: what stands so that it can be called on later. Read it also as three dimensions; see [Why 3d](#why-3d).
   - Constant-size power-of-two salted Merkle slots padded with indistinguishable fillers, Ed25519 commit signatures, Merkle Mountain Range peaks, optional OpenTimestamps (2+ Bitcoin calendars), selective disclosure bundles, and offline verification CLI (`python -m witness.verify`).
6. **Owner Sovereignty (`api/owner_ops.py` & `api/ui.py`)**:
   - First-Screen Console UI at `/` and `/v1/console`: live SVG Being Network + Sleep/Wake toggles, Always-Visible Spend Bar, Declared Credentials metadata, Pending Exact-Action Approvals, Witness status, 1-click Sovereignty Kit Export, and Voice Face drawer.
   - Factory Reset (`POST /v1/owner/factory-reset`), selective summary/grant/runtime edits (`/v1/owner/memory/{kind}`), and fail-closed offline-verified Sovereignty Kit import (`/v1/owner/import`).

---

## Quickstart (`docker compose up`)

Start the complete local stack (PostgreSQL + pgvector, idempotent bootstrap, Synapse Matrix homeserver, Zaum API, Witness daemon, Prime, and Voice/Web Face):

```bash
docker compose up --build
```

- **Owner Console UI**: `http://localhost:8000/` (authenticate with Bearer token generated in `.zaum-data/credentials/owner-token`)
- **Voice & Chat Face UI**: `http://localhost:8090/` (speaks first on WebSocket connect; supports browser audio/text + Twilio `/twilio/voice` & `/twilio/sms`)
- **Matrix Homeserver**: `http://localhost:8008`

Optional Docker Compose profiles:
- `--profile local-models`: runs `ollama` + `whisper` locally
- `--profile google`: custody-backed Gmail/Calendar outside
- `--profile imap`: read-only IMAP mail watcher (passes mail inward unjudged)
- `--profile mock`: local mock chat server for offline testing

Generate or inspect local keys & configs standalone:

```bash
python -m scripts.bootstrap --data-dir ./.zaum-data
```

Verify a selective disclosure bundle completely offline:

```bash
python -m witness.verify path/to/disclosure.json
```

---

## Project Layout

- `api/` — Stateless FastAPI gateway, pluggable owner/outside auth (`auth.py`, `outside_identity.py`, `local_identity.py`), credential custody (`custody.py`), owner sovereignty (`owner_ops.py`), First-Screen Console (`ui.py`), DB migrations (`api/db/001`–`017`).
- `apis/` — Metered multi-provider model adapter (`apis/model/`) and standard shared inside store (`apis/being/`).
- `inside/` — Inside runtime, gate adapter (`inside/gate.py`), and context assembly.
- `outsides/` — Strictly severable outsides: `common/`, `null/`, `prime/`, `google/`, `imap/`, `face/`.
- `witness/` — 3d's cryptographic commit store, OTS client, selective disclosure exporter, offline verifier, and daemon.
- `scripts/` — Turnkey idempotent bootstrap (`scripts/bootstrap.py`).
- `docs/` & `openspec/` — Architecture notes, build plan, and OpenSpec change proposals.

---

## Running Tests

Install dependencies into `.venv` and run the suite (Postgres tests require local PostgreSQL 14+/17 binaries such as Homebrew `postgresql@17` + `pgvector` in `PATH`):

```bash
.venv/bin/python -m pytest tests -q
```


---

## Hosted Multi-Person Isolation & Live Phone-to-Phone Onboarding

- **Isolated Host Control Plane (`host/`)**: Provisions one dedicated PostgreSQL DB pair (`synapse_<person_id>` + `zaum_<person_id>`), dedicated DB roles, dedicated Ed25519/custody/Synapse/owner keys, and an isolated Docker Compose stack & bridge network per person (`ZAUM_HOST_CONTROL_URL` + `ZAUM_HOST_ADMIN_TOKEN` on `outsides/face/`).
- **Phone-to-Phone Voice Handoff (`POST /v1/face/handoff`)**: During a live call with someone else's ZAUM, Owner A's Face triggers `POST /v1/host/onboarding/sessions` to spin up Friend B's isolated stack immediately and returns TwiML transfer + single-use claim token (`POST /v1/host/onboarding/sessions/{id}/claim`).
- **1-Click Self-Host Export (`POST /v1/host/people/{id}/export-bundle`)**: Downloads a standalone `.tar.gz` bundle containing only that person's `compose.yaml`, `postgres/init-dbs.sql`, `synapse/`, `credentials/`, `witness/`, and `README-SELFHOST.md` to move off hosted infrastructure in one command (`docker compose up -d`).
- **Cloud Deployment Skeletons**: See `deploy/gcp/` (Cloud SQL Postgres 17 + GCS + Secret Manager + Compute Engine) and `deploy/aws/` (RDS Postgres 17 + S3 + Secrets Manager + EC2).

---

## License

Licensed under [0BSD](LICENSE) by `заумь`. Reuse, modify, and deploy freely with zero strings attached, provided as-is with no warranty or liability.

## Why 3d

Start with the binary proposal: something, or nothing. One, or zero. Geometrically that is the point, or no point: the zeroth dimension, counting the way computers count.

Now say a point is here, and another point exists, not there but here, a certain distance away. That is a line. The number line is born: you go from zero to one again, in a new dimension, and you can speak of the space between, in units. Time is one of them: how long to get there.

When there is distance, the something else must exist, or the distance is meaningless. You cannot check it from where you stand. You must believe in it: that it fits your model of the world, and that it explains how things are, to you, about the world you inhabit. And it must, apparently, continue to continue, in order for you to keep continuing, being in it.

Turn ninety degrees off the line and there is a new direction to go as well. That is the plane, and now it is how long that way, but also that way.

Turn once more and there is volume: enough space for us to float around in relative to one another, and enough to keep ourselves together and distinct, and not alone.

3d traces the body in space over time.

One point proves nothing. The line of them, still being drawn, is the witness. In Hebrew *ed* shares its root with *od*: still, again.
