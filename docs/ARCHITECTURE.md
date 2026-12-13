# ZAUM architecture

Approved: Owner, 2026-11-26, chat

This document is the shape every part of ZAUM answers to. A change that
contradicts it changes this document first, with Owner's approval.

## ZAUM has one API; outsides are their own applications

ZAUM is the inside: Matrix, Postgres, the indexer, the insides and
exactly one API, the Zaum API. There is no other ZAUM API.

Outsides are not part of ZAUM. Each outside is a free, independent
application with whatever code, services and APIs of its own it needs.
ZAUM knows nothing about them; to ZAUM an outside is only a caller of the
Zaum API. In the codebase each outside is its own application, next to
the other outsides. Whatever has been built for a pair's outside belongs
to that outside's application and stays with it.

This holds for the outsides that ship with ZAUM as core too. An API built
for such an outside may live in the main repository and deploy with an
installation, on its own resources, but it stays distinct and severable
and is never part of the Zaum API. The only coupling between an outside
and its inside is the Zaum API and the outside's virtual Matrix user.

## Goal

ZAUM is a voice-first, natural-language-first intelligence that is
proactive on its person's behalf. It watches the person's electronically
mediated communications and the world for information, events and changes
that affect them. It prioritizes and triages what it finds, and decides
when to reach out and when to keep learning, searching and preparing.

ZAUM gives each person a primary being, Prime, and lets Primes collaborate.
The first product is personal ZAUM: one person, one Prime, and a voice and
chat face, independent of any large provider. The long-term product is
organizational ZAUM: one installation per organization, a Prime per
employee, Primes collaborating along the roles people fill, and outsides
that connect to the organization's systems (HR, ERP, mail, chat, machines
with APIs).

Build personal ZAUM first, in the shape organizational ZAUM needs.

## Deployment unit

One installation serves one person or one organization. It runs in that
owner's environment: on hardware they own (a home machine or an
organization's own racks), in their GCP project, or in their AWS account.
The same container images run everywhere.

### Running disconnected

An installation must run without internet access, because the first
organizational users work in heavy industry at remote sites where
connectivity comes and goes.

- Every core service runs on the owner's hardware. Managed cloud services
  (Cloud SQL, RDS, Cloud Logging, CloudWatch) are deployment choices, never
  dependencies; plain Postgres and local telemetry storage serve as well.
- Local models on the owner's GPUs are the base for inference. Each being
  sees which models are reachable at the moment as a fact; a call to an
  unreachable model fails visibly, like any other failure.
- Real learning is what makes this practical: as work moves down to
  smaller models and to code, more of it runs on local hardware.
- Telemetry is stored locally and exported when a link is up.
- Each site runs its own Matrix homeserver. Sites federate privately with
  each other and catch up on missed events when a link returns.
- Images and updates install from a local registry or an offline bundle.
- Local identity uses SPIRE, which needs no internet.

## Services

An installation runs a fixed set of services. Their number does not grow
with the number of beings.

| Service | Holds | Reachable from |
|---|---|---|
| Matrix homeserver | The record: every message between insides, and every inside–outside exchange | The Zaum API and the insides only; never the internet |
| Postgres | Data derived from the record (embeddings, graph, summaries), plus grants and the funding ledger | The Zaum API and the indexer only |
| Zaum API | Nothing durable | Insides, outsides and the owner |
| Indexer | Nothing durable | Nothing; it reads Matrix and writes Postgres |
| Each inside | Nothing durable | Nothing; it calls Matrix and the Zaum API |

### Matrix is the record

Matrix is the only source of what was said. Nothing duplicates it.
Summaries are the one derived text, and each summary names the Matrix event
ids it covers. Everything in Postgres except grants and the ledger can be
dropped and rebuilt from Matrix by running the indexer again.

### The Zaum API

The Zaum API is the single service every being connects through. It is
stateless and scales by replicas. It:

- authenticates every caller;
- returns an inside's context: the cascade built from Matrix and the
  summaries, as described in `CONTEXT_CASCADE_SPEC.md` in zaumai;
- runs model calls, metered and attributed against the open funding
  envelope;
- answers memory searches;
- brokers tools such as web search and GitHub;
- carries the inside–outside dialogue (see below).

There are no per-being APIs and no per-tool services.

### Insides

An inside is a config (model, tools) plus a Matrix identity. It keeps no
state of its own: its history is Matrix, its memory is the Zaum API. Each
inside runs as its own process and holds its own Matrix token, created
once at its birth and kept in the installation's secret store, where only
that inside can read it. No process holds another being's identity. Linux users
and containers isolate processes; they never carry a being's identity.

### Outsides

An outside is free-form: any runtime, any channels, its own memory if it
keeps one.

The outsides of the beings that ship with an installation are
sophisticated in their own right. Each keeps a memory of its input and
builds expectations from it: for every kind of input, it compares what
arrives from the world with the history of input of that kind. It pushes
inward, without being asked, only what surprises it, and confirms or
denies its expectations when its inside asks. Its inside's standing
requests always reach the inside. So an inside hears little, and what it
hears is news. The only connection an outside requires is to its own inside,
and it reaches its inside only through the Zaum API.

The Zaum API registers with Matrix as an application service. Each outside
has a virtual Matrix user that only the API controls, and that user is a
member of exactly one room: the pair room with its own inside. When an
outside sends dialogue, the API posts it into the pair room as that user;
the inside reads it like any other message. The dialogue therefore lives in
the record, and no outside holds a Matrix credential.

### Watchers

Each primary source in a person's life gets a child being dedicated to it,
running around the clock. The core watchers follow what most people use to
communicate: email (Gmail first, with the rest of the person's Google
services), phone (calls, SMS and voicemail) and social media. Next come
finances (bank accounts), work communication (Slack and other email
accounts), and the world events the person cares about. A watcher is an ordinary pair. Its outside connects to
the source and passes inward what surprises it; its inside judges what
arrives and reports it in Matrix, in a room the beings share or directly
to Prime.

Nothing is assigned the job of deciding what happens next. A being has
two responses to any message: ignore it, or send messages of its own, to
anyone it shares a room with, its own outside included. Acting on the
world is a message to its outside: send a text, ring a telephone, write an
email, switch on the lights. Prime takes part the same way. A report that
moves no one stays in memory, ready when the person engages.

### Prime

Prime is a pair like every other being, but its outside faces inward.
Prime never touches the world: the only thing its outside acts on is this
installation, through the Zaum API's interface for managing beings. Its
inside meets the other beings' insides in Matrix, and the person talks to
it there directly, or through a being that holds a channel to them.

Prime's outside does the parenting. It checks on the children and their
status, tells its inside what surprises it, and carries out births and
changes, on its own judgment or when its inside asks. Prime is the only
being that manages other beings, and it manages structure only: it births
a being, sets its tools and grants, models, run mode, rooms, cadences and
funding, and freezes it. A frozen being does not
run and is not funded. Prime cannot delete a being and cannot read or
change another being's memory, notebook or description of itself.

The person funds the installation. Prime divides that funding among the
beings, so it is the first manager of the budget; no being spends more
than Prime has given it, and Prime gives no more than the person has.

The face is a being of its own: a pair whose outside is the voice and
chat application, talking with anyone by text, browser or telephone. The
person is one of the people it talks with.

### Growing without the person seeing the machinery

The person adds, changes and freezes features and children by talking to
Prime. Prime births, reconfigures and freezes children through the Zaum
API. The person never needs to know or understand this architecture.

### Tools and delegation

Tools are bound to Matrix identities: what a being may do with a tool
follows from the grants on its identity. Prime can grant a tool, with
permissions up to its own, to a child it births: a distinct being that
reports to it directly, like an executive's direct report. Prime delegates
work in its children's areas to them through Matrix rather than holding
their tools itself.

### Managing beings

The Zaum API has one interface for managing beings: birth and freeze a
being, and set its tools and grants, models, context facts, run mode,
cadences, triggers and funding. Nothing in it deletes a being or reaches its memory. Prime uses this interface to birth its children and keep
managing them; the person reaches the same settings through Prime by
talking, or directly as the owner. The beings that ship with an
installation (Gemel, the watchers) are managed through it exactly like
the children Prime births later.

A child and Prime talk in a Matrix room of their own: Prime conveys what
it wants watched or done, and the child reports upward as things arrive.

### The status page

The Zaum API serves the owner one plain web page: a developer tool for
the owner, not something a regular user needs. It shows the state of the
installation. For each being it shows whether its inside and outside are
running, its last turn, its recent failures and stops, and the state of
each outside's connections (for example, whether a Gmail authorization is
valid and when its watch expires); for the installation it shows the open
funding envelope and its spend. Where an outside's connection has lapsed,
the page offers a button to sign in again. It also shows every being's settings
(models, tools and grants, context facts, cadences, triggers) and lets the
owner change them by hand through the being-management interface, recorded
as the owner's change. The page reads the same records the observability
telemetry carries.

### Gemel: the installation improves itself

Every installation includes Gemel, a pair of coding beings and one of the
first beings an installation has. Gemel's outside holds the installation's
GitHub Apps. Prime holds no GitHub tools; it asks Gemel for anything on
GitHub, reading included. The person directs
ZAUM's development by talking to Prime; Prime delegates the work to Gemel
through Matrix; Gemel files and triages issues and implements the code
changes they call for, each coding being reviewing the other's work at the
exact head before a merge.

## Identity

An inside authenticates as its Matrix identity. What it can see follows
from its room memberships.

An outside authenticates with a short-lived identity token issued by the
platform it runs on, never a static key. The API maps each trusted
(issuer, subject) pair to one outside.

| Environment | Issuer |
|---|---|
| GCP (Cloud Run) | Metadata-server OIDC token for the service account, audience the API |
| AWS (ECS) | Signed `sts:GetCallerIdentity` request proving the task role |
| Local | SPIRE JWT-SVID |
| Organization Kubernetes | Projected service-account token |

The static credentials are the application-service token the API uses
toward Matrix, which lives only in the API's secret store, and each
inside's own Matrix token, which lives only in the installation's secret
store.

## Memory

An inside has three memory primitives: episodic (the record itself),
semantic (embeddings) and graph (speakers, places and times). The graph
holds exact edges taken from the record and similar edges found by
embedding when a chunk is written. Passive recall is a bounded walk over
the edges a caller can see, and each result carries its path. Code scores
each new chunk for novelty and familiarity; a gate can use those scores to
decide a wake. The indexer
writes semantic and graph entries for each message that lands in Matrix,
keyed by event id. A search returns only what the caller's room
memberships let it see. Outsides may use the same primitives through the
API; they need not.

## Packaging

| Target | Packaging |
|---|---|
| Owner's hardware (home machine or organization racks) | Docker Compose |
| GCP | Terraform: Cloud Run, Cloud SQL, Matrix on a Compute Engine VM with a persistent disk, private network |
| AWS | Terraform: ECS on Fargate, RDS, Matrix on EC2 with EBS, private network |
| Organizations already on Kubernetes | Helm chart, deployed and run by their platform team |

The architecture is identical across targets; only configuration differs.

## What ZAUM offers its users

Predictability, reasonable ongoing cost and trust, for personal and
organizational users alike. Three properties carry them:

- **A deterministic base.** Everything except judgment is ordinary code:
  authentication, routing, delivery, scheduling, storage, indexing,
  metering and gates. Models make judgments (triage, conversation,
  summaries); they never sit in the path of the plumbing, so ZAUM keeps
  working the same way whatever model a being uses.
- **Gates on the real world.** Every output or action that reaches the
  world (a message sent, a call placed, a purchase, a post, a change in
  another system) passes through a permission gate in the Zaum API: a
  standing grant, or the person's approval where no grant covers it. The
  gate records each decision.
- **Observability.** Every service emits structured logs, metrics and
  traces, with each model call, tool call, gate decision and refusal
  attributable to a being, a piece of work and its cost. The same
  telemetry exports locally, to Cloud Logging or to CloudWatch.

## Real learning

Inference instrumentation exists to drive real learning: an expensive
model's work moves to a cheaper model, or to no inference at all, once the
same quality of output can be had that way. People learn like this. A new
skill takes the whole mind at first; once the connection between the mind
and the body's tools is strong, it settles into an automatic function that
no longer needs much thought.

- Prompts carry facts and context and ask for judgment: assessments,
  connections, answers. Rules are never instructions in a prompt; code
  enforces them.
- Every model call is recorded with its being, its kind of work, the shape
  of its input, its model, its cost and its output, so repetition is
  visible.
- When a powerful model is doing repetitive work, or work that follows
  fixed rules, that work is a candidate to move down: a cheaper model run
  alongside it on the same inputs, or a deterministic function that
  reproduces its outputs.
- A candidate moves down only when its outputs match the original's
  quality on recorded inputs. The comparison and the move are both
  recorded, and the move is reversible.

The Model Doctor being does this work: it reads the call records, finds
candidates, runs the comparisons and proposes the moves.

## Rules that hold everywhere

- No fallbacks. A failure stops visibly and is recorded; nothing
  substitutes a default, a guess, a retry on another route or a canned
  reply.
- Every model call is metered and attributed; nothing is capped below the
  funding envelope.
- Contexts hold facts, never rules, persona or purpose text.

## Known scale questions

- Matrix: thousands of Primes with children and virtual outside users may
  outgrow one Tuwunel process. Private federation across several
  homeservers is the path; test it before promising it.
- Semantic index: keep it behind an interface so pgvector serves personal
  ZAUM and OpenSearch can serve organizations.

## Personal ZAUM MVP

The work now is Prime and its first child, the face. The face's outside
is the existing voice project (zaumai, with Twilio for the telephone),
mapped into this shape as an outside application.

The MVP is one person's installation, running locally under Docker
Compose:

- Matrix, Postgres, the Zaum API and the indexer as above;
- Prime as a pair: its inside as its own process, and an outside that
  acts only on the installation;
- the face as a pair: voice and chat in the browser and by telephone,
  its outside reaching its inside through the API's pair-room dialogue;
- the context cascade and the three memory primitives;
- envelope-only funding;
- the core watchers (email with the person's Google services, phone, and
  social media), each reporting in Matrix;
- proactive outreach when a being decides the person needs to know;
- adding, changing and freezing features and children through
  conversation with Prime.
- Gemel, taking development work Prime delegates to it through Matrix.
- the status page.


---

## Milestone 1 Unified Open-Source Architecture (Implemented)

The unified open-source codebase extends the architecture above with:

- **Pluggable Identity (`api/auth.py`, `api/outside_identity.py`, `api/local_identity.py`)**: Owner authentication supports `tailscale` or `bearer_token`; outside workload authentication supports `spire`, `local_jwt` (Ed25519), or `oidc` without fallbacks.
- **Outside Custody & Exact-Action Gates (`api/custody.py`, `api/db/016_outside_custody.sql`)**: Encrypts external secrets with AES-256-GCM AAD `(being, name, version)`, releases only via audited `no-store` endpoints, binds world-changing actions to pair-room `$event_id`, and enforces `awake`/`asleep` sleep states.
- **Held History Witness (`witness/`) & Owner Sovereignty (`api/owner_ops.py`, `api/db/017_owner_sovereignty.sql`)**: Fixed power-of-two salted Merkle commits + Ed25519 signatures + optional OpenTimestamps + standalone offline verifier (`witness/verify.py`), paired with factory reset, selective memory overrides, and cryptographic kit export/import.
- **First-Screen Console (`api/ui.py`) & Severable Outsides (`outsides/`)**: Interactive dashboard at `/` & `/v1/console` and HTTP-only decoupled `outsides/{common,null,prime,google,imap,face}`.
- **Turnkey Packaging (`scripts/bootstrap.py`, `compose.yaml`)**: Single-command `docker compose up` bootstrap with 2 PostgreSQL DBs (`synapse` + `zaum`) and optional `local-models`, `google`, `imap`, `mock` profiles.


---

## Milestone 2 Multi-Person Hosting & Phone Onboarding (Implemented)

- **Host Control Plane (`host/store.py`, `host/provisioner.py`, `host/onboarding.py`, `host/app.py`)**: Runs per-person isolation via `PersonProvisioner` (dedicated `synapse_<id>` and `zaum_<id>` databases/roles, isolated keys, dedicated Docker network and host ports, zero shared tables).
- **Face Onboarding Hook (`outsides/face/handoff.py`)**: `HostControlPlaneHandoff` bridges `POST /v1/face/handoff` to `POST /v1/host/onboarding/sessions` strictly over HTTP without coupling `outsides/` to `host/`.
- **1-Click Self-Host Export**: `export_self_host_bundle` packages one person's complete runnable stack (`compose.yaml`, SQL init, Synapse configs, credentials, and Witness store) with zero cross-tenant files.
- **Portable Terraform (`deploy/gcp/`, `deploy/aws/`)**: Clean VPC + managed Postgres 17 + encrypted object backup + Secret Manager + host compute skeletons.
