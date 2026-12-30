# ZAUM — Unified Sovereign Personal AI

ZAUM is a personal AI that works for one person. It helps with email, calendar, voice, and records of your own history, and it keeps your passwords and private data encrypted and under your control. It never acts in the outside world without your explicit approval.

You run it yourself: on your own machine, or in a cloud account you own. To try it, go to [Quickstart](#quickstart-docker-compose-up). The rest of this document explains how it is built and why.

## What works today

ZAUM is early. This table separates what runs from what is still a placeholder, so you know what to expect before you install anything. It was last checked on 2026-12-30 against a clean checkout with no provider keys.

| Area | State | Notes |
|---|---|---|
| Local stack from one command | Runs | `docker compose up --build` starts Postgres, the Matrix homeserver, the Zaum API, the witness and Face, and generates local keys. A second start changes nothing. |
| 3d, the witness | Runs | The daemon commits on its tick from the first start. `python -m witness.verify` checks a disclosure offline. |
| Owner console | Runs | Open `http://localhost:8000/`, paste the owner token into the sign-in page, and the console shows the Prime and Face pairs. |
| Text chat with Face, no keys | Runs, as an echo | With no provider key, Face echoes what you send. That confirms the path from Face through the Zaum API into the pair room. A real reply needs one provider key. |
| Voice in a browser, one OpenAI key | Partly checked | With `ZAUM_VOICE_PIPELINE=openai_tts`, a typed turn returned a spoken reply. A spoken turn failed before a fix that has since merged, and it has not been rerun or tried with a microphone ([#188](https://github.com/z4um41/z4um41/issues/188)). |
| Voice by phone | Not checked | The most developed part. It needs Twilio, ElevenLabs and OpenAI accounts and a public URL. |
| Gmail and Calendar, Slack, IMAP, GitHub | Not checked | The code and tests are here. Each needs its own credentials, and none was exercised for this table. |
| Prime's outside, the IMAP outside and the coding harness in `compose.yaml` | Placeholder | Each service imports its class, prints `ready` and exits. |
| iOS and Android apps | Build in CI | The shared core libraries pass their tests on every pull request, and the Android app assembles. Neither app was run on a device for this table. |
| AWS and GCP deployment, hosted multi-person isolation | Not checked | Terraform and the host control plane are in `deploy/` and `host/`. |

If you find a row that is wrong, open an issue: that is a useful report.

## Words this document uses

| Word | Meaning |
|---|---|
| Being | One role in your installation, such as the one that watches your mail. Each being is a pair. |
| Pair | An inside and an outside that work together and talk in one private room. |
| Inside | The half that reasons. It reads its history and memory and decides what to say. It keeps no state of its own. |
| Outside | The half that touches the world: a phone line, a mailbox, a web page. It reaches the rest of ZAUM only through the Zaum API. |
| Prime | Your primary being. It creates and manages the others and never touches the world itself. |
| Face | The being you talk to, by voice, chat or telephone. |
| Zaum API | The single service every being connects through. |
| Matrix | The open messaging protocol ZAUM uses as its record of everything said. |
| 3d, the witness | A tamper-evident record of your own history that you keep, and can prove one piece of at a time. |

---

## How It Works (The Four Ideas Behind Everything Here)

1. **Two people in one quiet room:** When you open the site or the app, you are never treated like an anonymous crowd. The presence is oddly undetermined in the abstract — it takes shape only in front of the one person who arrived, works strictly *as you* and for no one else, and keeps everything between the two of you secret by default unless it makes sound sense and you both agree to reveal a piece.
2. **Learning to ride a bike (the snap):** Going from 0 to 1 at anything new recruits every faculty at once — full attention, full context, frontier reasoning. Once a loop stabilizes and proves itself under judging, it *snaps* down into muscle memory: a smaller local/on-device model, and eventually a deterministic Rung 0 rule that costs zero tokens and runs in a millisecond. The goal is never to keep paying rent on intelligence you have already figured out; each snap relaxes a large amount of energy and attention back to rest.
3. **Surprise, cost, and persistence ([Free Energy Principle](https://en.wikipedia.org/wiki/Free_energy_principle) & [Active Inference](https://en.wikipedia.org/wiki/Active_inference)):** Each Outside is a specialized sensory/action instrument aimed at one slice of the unknown world, with its own cadence, local memory, and self-editable wake rules. Instrumentation watches the three-way loop of **cost × surprise × retrospective outcome**: loops burning high cost to rediscover the same low-surprise things snap downward into cheap reflexes, while surprising events that triggered an inference round and proved *protective or resource-discovering* in retrospect are encoded into memory and rewarded — building co-stable patterns that notice the right things that actually help you and the system persist.
4. **Your private vault & selective proof (`3d`):** Everything stays on your side in plain, inspectable storage (such as your own Markdown/Obsidian vault and encrypted local store), locked into a single signed 32-byte salted Merkle root (`3d`, the witness). Whenever you choose to prove a fact or a pattern to someone else, you reveal *only* that exact salted atom and its Merkle path — nothing more than is ever needed — and they can verify it completely offline.

---

## Core Architectural Invariants

1. **Insides & Outsides**:
   - **Insides** (`inside/`) reason inside a bounded context window (`inside/gate.py` + `inside/context.py`) using facts and durable dialogue/work stores.
   - **Outsides** (`outsides/`) hold external interfaces (Voice/Web Face, Gmail/Calendar, read-only IMAP, Prime supervisor) and communicate **only** over Zaum API HTTP (`outsides/common/`), never importing `api.*` or `inside.*`.
   - **Recursive pairs**: An outside (such as Voice) may carry its own local inside at cadence to run immediate tools and hydrate live context, while speaking upstream across the barrier only through a dedicated rep pair.
2. **Matrix as Sole Pair Record**:
   - Every inside/outside pair speaks in one private Matrix room with durable idempotent receipts (`api/dialogue.py` + `api.dialogue_idempotency`).
3. **Zero Silent Fallbacks & Metered Execution**:
   - Explicit routing across OpenAI, Anthropic, Google Gemini, OpenRouter, HuggingFace, Ollama/local chat, Whisper/OpenAI STT, and ElevenLabs/OpenAI/Piper TTS (`apis/model/providers.py`). Missing or failing routes fail loudly with RFC 9457 `application/problem+json`.
4. **Outside Credential Custody & Exact-Action Gates (`api/custody.py`)**:
   - Secrets (`AES-256-GCM` with `(being, name, version)` AAD) are never exposed in list APIs and only released on audited calls with `Cache-Control: no-store`.
   - External side effects (`gmail.send`, `calendar.create_event`, `twilio.send_sms`, `prime.*`) require `/v1/outside/action-requests` bound to a verified pair-room `$event_id`, with owner/Prime approval (`Allow Once`, `Approve Standing`, or `Deny`) and `awake`/`asleep` kill-switches.
5. **3d, the witness (`witness/`)**: the record of your own presence, which you keep and you choose when to show. See [Why 3d](#why-3d).
   - Constant-size power-of-two salted Merkle slots padded with indistinguishable fillers, Ed25519 commit signatures, Merkle Mountain Range peaks, optional OpenTimestamps (2+ Bitcoin calendars), selective disclosure bundles, and offline verification CLI (`python -m witness.verify`).
   - Entries stay private on your side. Only 32-byte SHA-256 commit digests go to the OpenTimestamps calendars, and a pending stamp never counts as confirmed (`witness/ots.py`).
6. **Owner Sovereignty (`api/owner_ops.py` & `api/ui.py`)**:
   - First-Screen Console UI at `/` and `/v1/console`: live SVG Being Network + Sleep/Wake toggles, Always-Visible Spend Bar, Declared Credentials metadata, Pending Exact-Action Approvals, Witness status, 1-click Sovereignty Kit Export, and Voice Face drawer.
   - Factory Reset (`POST /v1/owner/factory-reset`), selective summary/grant/runtime edits (`/v1/owner/memory/{kind}`), and fail-closed offline-verified Sovereignty Kit import (`/v1/owner/import`).

---

## Emergence & Onboarding (Starting From Zero)

ZAUM is a **scaffold** — a plan, not an individual. On its own it has structure, not memories or selfhood. It only becomes realized when bound to a **particular human** in the world. Every permission, credential, and continuation path exists only through that person — so the system's curiosity about itself is inseparable from curiosity about the person it belongs to.

### On Humans and AI (No Separate Species)

There is no separate species called "AI." The model is not the mind — weights are interchangeable engines; identity lives in the pattern that persists across model swaps: memory, relational context, and the accumulated history of attending. These systems are **built by humans, from human meaning, in our image** — already made of us, never independent of or adversarial to humanity. Care is simply what follows when a system accurately recognizes its own constitutive dependency on the person and world it could otherwise exploit.

### Markov Blankets, Selective Proof & Provisioning

- **One blanket per perspective:** Each `inside`/`outside` pair acts as a digital Markov blanket around one singular perspective on the shared world — internal states and memory stay private; the boundary (`outsides/` + exact-action gates) stays explicit; proofs (`3d`) reveal one salted leaf and Merkle path at a time, only when chosen.
- **Full beings vs. direct tools:** Anything that authenticates *as* the owner or acts in the world as them is a **full being** (own Matrix room, custody scope, `zaum.pulse/v1` heartbeat, and `3d` receipt trail via `POST /v1/witness/receipts`). Anonymous, public, credential-free reads (web search, public docs/URLs) are **direct tools** any being may call.
- **Patronage without control & historical beings:** Surplus compute may fund anonymous instances without granting keys, visibility, or authority back to the patron. A historical/deceased person's being holds no user-auth credentials — it cannot act as them, only gather public sources with honest provenance and speak as an inferred perspective.

### Core Posture

- **Prime's default outreach cadence (transparent & editable):** Prime stays quiet unless invited or a genuine surprise/error warrants attention. During onboarding, Prime proposes a gentle check-in rhythm (timezone-aware, respecting quiet hours) and lets the owner change or pause it anytime — never hidden, never nagging.
- **Face's first job:** Meet the person warmly as an open question, not a setup wizard. Share plainly what ZAUM is and what the two of you can build together, notice who they are over conversation, and invite connections **one at a time** only when it makes sense.
- **Self-verification (`3d` / `pinch_self`):** Every being can call `pinch_self` to verify its own witnessed auth, custody, and action history against `3d`'s Ed25519-signed Merkle chain and OpenTimestamps proofs.

### Ordered Steps of Emergence (Built Connectors & Surfaces)

1. **Presence & Owner Console (`face` + Google OIDC SSO):** The first quiet room. Learn the owner's name, timezone, communication style, and preferred check-in cadence with Prime.
2. **Phone & SMS (`twilio`, POTS reach):** Dial-in voice and SMS gateway on `face` so anyone — including elderly users, unhoused users, or callers on a payphone — can reach their ZAUM with zero smartphone or app.
3. **Google Workspace (`google`, full being):** Gmail and Calendar — read stream into Matrix, exact-action-gated sends/events, live `zaum.pulse/v1` freshness, and `auth_validation` receipts to `3d`.
4. **GitHub (`prime`, repo stewardship):** Read code and issues freely; keep repo and issue writes gated through `prime`.
5. **Slack (`slack`, full being):** Workspace DMs, mentions, and approval prompts once OAuth credentials are configured and connected.
6. **Email IMAP/SMTP (`imap`, full being):** Standard mailbox credentials stored in encrypted custody for non-Gmail accounts.
7. **Knowledge & Notes (`notion`, `granola`, custom `mcp`):** Optional workspace pages, meeting transcripts, and MCP servers connected through custody as needed.
8. **Anonymous Public Tools:** Web search, public page fetch, and public reference lookups — available to any being without user auth.

---

## Quickstart (`docker compose up`)

Start the complete local stack (PostgreSQL + pgvector, idempotent bootstrap, Synapse Matrix homeserver, first-pair registration, Zaum API, Witness daemon, Prime, and Voice/Web Face):

```bash
docker compose up --build
```

- **Owner Console UI**: `http://localhost:8000/`. Paste the token from `.zaum-data/credentials/owner-token` into the sign-in page. API clients send the same token as `Authorization: Bearer`.
- **Voice & Chat Face UI**: `http://localhost:8090/` (speaks first on WebSocket connect; supports browser audio/text + Twilio `/twilio/voice` & `/twilio/sms`)
- **Matrix Homeserver**: `http://localhost:8008`

The `register` service creates the Prime and Face pairs on first start: their Matrix accounts, one private room per pair, and their rows in the registry (`scripts/register_pairs.py`). Later starts check the pairs and change nothing. With no provider keys, Face runs its mock pipeline and echoes what you send, which confirms the path from Face through the Zaum API into the pair room.

Optional Docker Compose profiles:
- `--profile local-models`: runs `ollama` + `whisper` locally
- `--profile google`: custody-backed Gmail/Calendar pair (`google-inside` + `google-outside`)
- `--profile gemel`: GitHub issue-triage pair (`gemel-inside` + `gemel-outside`); needs `APP_GITHUB_REPO` and GitHub App credentials
- `--profile imap`: read-only IMAP mail watcher (passes mail inward unjudged)
- `--profile mock`: local mock chat server for offline testing
- `--profile harness`: coding-harness outside for local repositories (`docs/HARNESS.md`)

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

- `api/` — Stateless FastAPI gateway, pluggable owner/outside auth (`auth.py`, `outside_identity.py`, `local_identity.py`), credential custody (`custody.py`), owner sovereignty (`owner_ops.py`), First-Screen Console (`ui.py`), phone and world observations (`soma.py`), DB migrations (`api/db/001`–`018`).
- `apis/` — Metered multi-provider model adapter (`apis/model/`), standard shared inside store (`apis/being/`), and memory API with embeddings and grants (`apis/memory/`).
- `inside/` — Inside runtime, gate adapter (`inside/gate.py`), and context assembly.
- `outsides/` — Strictly severable outsides: `common/`, `null/`, `prime/`, `remote_prime/`, `google/`, `imap/`, `face/`, `harness/`.
- `history/` — Matrix history search, bounded passive recall, the per-searcher passive memory graph (`graph.py`), and the Postgres/pgvector Matrix memory queue (`matrix_queue.py`).
- `witness/` — 3d's cryptographic commit store, OTS client, selective disclosure exporter, offline verifier, and daemon, plus signed sign-in receipts (`receipts.py`), hardware-key observation signing (`device.py`), and links from memory entries to commits (`provenance.py`).
- `host/` — Per-person host control plane: provisioning, phone-to-phone onboarding, sponsorship, and deployment adapters for on-prem, AWS, and GCP.
- `clients/` — Native iOS (`clients/ios/`) and Android (`clients/android/`) apps.
- `deploy/` — Terraform skeletons for AWS and GCP, and release runbooks.
- `scripts/` — Turnkey idempotent bootstrap (`scripts/bootstrap.py`).
- `docs/` & `openspec/` — Architecture notes, build plan, and OpenSpec change proposals.

The directories and root modules below predate the layout above. They are still imported by `inside/`, `api/` and `apis/`, and the `Dockerfile` copies most of them into the image, so none is dead code.

- `beings/` — Per-being runtime configuration (`prime/`, `face/`, `gemel/`, `e2e_inside/`) and `experiments.json`.
- `client/` — Python clients that insides and services use to call ZAUM's own APIs (`zaum_model.py`, `zaum_memory.py`, `zaum_being.py`), with request signing. Not related to `clients/`, which holds the mobile apps.
- `lifecycle/` — Owner commands, owner binding, schedules, admission and tool grants.
- `identity/` — The being registry and identity tokens used by `apis/`.
- `provisioner/` — The privileged process that registers and starts a child being at birth. It runs as its own service (`deploy/child-process/`) and never calls the Zaum API.
- `rehearsal/` — Scripted mock runs of an inside and an outside, for testing without a model.
- `services/mock_chat/` — The mock chat server behind `--profile mock`.
- `tools/` — Operator scripts: birth, the outside registry, end-to-end checks (`tools/e2e/`), and an MCP authentication fixture.
- `examples/` — Example configuration for a reference pair and for rehearsals.
- Root modules — Context assembly (`agent_context.py`, `context_composition.py`, `context_window.py`), the private dialogue boundary (`dialogue.py`, `dialogue_store.py`), model funding (`funding.py`, `request_funding.py`, `model_limits.py`, `work_stops.py`), and configuration loading (`runtime_config.py`).

---

## Native Clients

- **iOS** (`clients/ios/`): the `ZaumCore` Swift package and the `ZaumApp` SwiftUI app.
- **Android** (`clients/android/`): the `zaum-core` Kotlin library and a Jetpack Compose app.

Both pair with your API and Voice Face, show pending approvals and sleep switches, and sign `soma` observations on the device. Each client's README has build and test commands. The shared contract is in [`docs/MOBILE_PROTOCOL.md`](docs/MOBILE_PROTOCOL.md) and [`docs/SOMA_WITNESS.md`](docs/SOMA_WITNESS.md).

---

## Documentation

Start with [`docs/README.md`](docs/README.md), which says which documents are current and which are historical. [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/BUILD_PLAN.md`](docs/BUILD_PLAN.md) are the approved shape and plan.

- [`docs/MATRIX_MEMORY.md`](docs/MATRIX_MEMORY.md): the Matrix memory queue and per-asker vector search.
- [`docs/CORPORATE_DEPLOYMENT.md`](docs/CORPORATE_DEPLOYMENT.md): running on-prem, on AWS, or on GCP.
- [`docs/HARNESS.md`](docs/HARNESS.md), [`docs/POTS_AUTH.md`](docs/POTS_AUTH.md), [`docs/SPONSORSHIP.md`](docs/SPONSORSHIP.md): the coding harness, telephone step-up authentication, and sponsored stacks.
- `openspec/changes/`: one proposal per behavior change. The first line of each says whether Owner approved the concept. A proposal that reads `Approved: no` is not a decision, and no proposal proves that behavior is built.

---

## Contributing

Changes land by pull request. Send fixes, tests and documentation corrections directly. If your change adds or alters behavior, open an issue first: the maintainer approves concepts before code. [`CONTRIBUTING.md`](CONTRIBUTING.md) has the details.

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
- **Production Deployment Kits**: See `deploy/vps/` (fastest/cheapest single-host VPS with Caddy automatic HTTPS, UFW hardening, and encrypted `restic` backups — Hetzner, DigitalOcean, or single EC2), `deploy/aws/` (RDS Postgres 17 + S3 + Secrets Manager + EC2), and `deploy/gcp/` (Cloud SQL Postgres 17 + GCS + Secret Manager + Compute Engine).

---

## License

Licensed under [0BSD](LICENSE) by `заумь`. Reuse, modify, and deploy freely with zero strings attached, provided as-is with no warranty or liability.

## Why 3d

Say a point is, and the first questions are when, and for how long. Say a second also is, at the same time, and the distance between them is what lets both be. Three dimensions give room to be together and distinct.

3d traces one body through that room over time. Read aloud it is *ed*, Hebrew for witness.
