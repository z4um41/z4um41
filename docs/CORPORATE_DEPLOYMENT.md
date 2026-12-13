# Corporate & Cloud-Agnostic Deployment Guide (On-Prem, AWS, GCP)

ZAUM is designed to run identically for an **individual at home** (Docker Compose + Tailscale), a **company on-premises**, or an **enterprise on AWS or GCP** — with zero vendor lock-in.

## 1. Infrastructure Parity Matrix (GCP ↔ AWS ↔ On-Prem / Home)

| Capability | On-Prem / Home (Default) | AWS | GCP |
| --- | --- | --- | --- |
| **Compute / Services** | Docker Compose / `systemd` / k3s | ECS Fargate / App Runner / EKS | Cloud Run / GKE |
| **Relational + Vector DB** | PostgreSQL 16 + `pgvector` container | Amazon RDS / Aurora PostgreSQL (`pgvector`) | Cloud SQL PostgreSQL (`pgvector`) |
| **Document / Config State** | PostgreSQL JSONB / SQLite | DynamoDB or RDS PostgreSQL JSONB | Firestore or Cloud SQL JSONB |
| **Run Records & Spend Audit** | PostgreSQL / DuckDB | S3 Parquet + Athena / RDS PostgreSQL | BigQuery / Cloud SQL |
| **Async Event Queue** | PostgreSQL `FOR UPDATE SKIP LOCKED` | Amazon SQS + ECS worker (or Postgres queue) | Cloud Tasks (or Postgres queue) |
| **Scheduled Jobs** | Built-in dispatcher / `cron` / `systemd` timer | EventBridge Scheduler | Cloud Scheduler |
| **Secrets Management** | `0600` `.env` / HashiCorp Vault / SOPS | AWS Secrets Manager / SSM Parameter Store | GCP Secret Manager |
| **Identity & Admin Auth** | Tailscale / Caddy + OIDC / Authelia | ALB + OIDC / Cognito / Tailscale | Identity-Aware Proxy (IAP) |
| **LLM Inference** | Anthropic / OpenAI / HF / Ollama / vLLM | Amazon Bedrock (Claude) / Anthropic API | Vertex AI (Claude) |
| **Embeddings** | Local HF TEI / Ollama / deterministic | HF TEI on ECS/EC2 or Bedrock Titan | HF TEI on Cloud Run (private IAM) |
| **Matrix Homeserver** | Synapse container + local Postgres (`compose.yaml`) | Synapse on ECS/EC2 + RDS PostgreSQL | Synapse on Cloud Run/GCE + Cloud SQL |

## 2. Corporate Workspace Architecture

Each employee operates their own **Corporate ZAUM Prime** inside company infrastructure:

1. **Slack Outside (`outsides/slack/`):**
   - Deployed from [outsides/slack/manifest.yaml](../outsides/slack/manifest.yaml) using Slack's Agent Messaging Experience (`agent_view`, `assistant:write`, `agent_session_stopped`, message shortcut `"Ask ZAUM about this"`).
   - **Bot-token-only invariant:** Agents post exclusively with `xoxb-` bot tokens, never as a human user token.
   - **Privacy boundary:** Channel `@mentions` answer privately in the person's DM; private turns and documents are never quoted into shared channels.
   - **Release Gate (`ReleaseGate`):** Unreleased agents route all outbound posts to a designated test channel until explicitly promoted in code review.
   - **Trusted Link Rules (`TrustedLinkPolicy`):** Only URLs returned in tool result `url` fields or matching admin-approved, ReDoS-safe bounded regex rules are rendered as clickable links.
2. **Per-Person OAuth Connectors (Read-Only by Default):**
   - Each employee connects their own Slack, GitHub, Notion, Google Workspace, or meeting-notes account read-only as themselves — preserving existing corporate ACLs.
   - Every external write (GitHub issues/comments/reviews, outbound email, CRM updates, Prime-to-Prime messages) renders Block Kit **Confirm / Edit / Skip** buttons in the person's DM and executes only after owner confirmation.
3. **Matrix Backbone + Postgres `pgvector` Queue (`history/matrix_queue.py`):**
   - Matrix holds authoritative room history (pair rooms for outside↔inside, watcher rooms for read-only connectors, peer rooms for Prime-to-Prime coordination).
   - Postgres `FOR UPDATE SKIP LOCKED` replaces cloud-specific task queues for embedding workers, with live read-as-asker Matrix verification and independent per-participant forget.
4. **Personal ↔ Corporate Sovereignty Wall (`outsides/remote_prime/bridge.py`):**
   - An employee's **Personal ZAUM Prime** can operate their **Corporate ZAUM Prime** strictly as a severable Outside across an explicit `RemotePrimeBridge` with signed `SignInReceipt` provenance and instant employer revocation (`RemotePrimeRevokedError`), keeping company data strictly inside company custody.

## 3. Eliminating Cloud Lock-In

Use [host/cloud_adapters.py](../host/cloud_adapters.py) to select the deployment profile via `ZAUM_DEPLOYMENT_TARGET=onprem|aws|gcp`:

- **No Cloud SQL Connector required:** Standard `DATABASE_URL` (`postgresql://...`) works uniformly across local Docker, AWS RDS/Aurora (with TLS or IAM auth token), and GCP Cloud SQL (via sidecar proxy or private IP).
- **No Firestore required:** Draft actions, link rules, and agent definitions store cleanly in PostgreSQL JSONB tables (or DynamoDB on AWS).
- **No BigQuery required:** Run logs, token counts, and spend rollups write to PostgreSQL (and can export Parquet to S3/GCS if desired).
- **No Cloud Tasks required:** PostgreSQL `FOR UPDATE SKIP LOCKED` provides transactional, exactly-once worker claiming with exponential backoff out of the box.

## 4. Rollout Sequence for Any Company

1. **Stand up core stack:** PostgreSQL + `pgvector`, Matrix Synapse, and `zaum-api` (via Docker Compose on-prem, ECS Fargate on AWS, or Cloud Run on GCP).
2. **Configure Slack Outside:** Import `outsides/slack/manifest.yaml`, point `/slack/events` and `/slack/interactivity` at your HTTPS ingress, and set `ZAUM_SLACK_SIGNING_SECRET` + `ZAUM_SLACK_BOT_TOKEN`.
3. **Enable Release Gate & Shadow Mode:** Start every new agent in `shadow` mode routed to `#zaum-test`; graduate to `live` only after owner sign-off.
4. **Add Trusted Link Rules & Connectors:** Configure your company's GitHub org, issue tracker, and Slack workspace hosts in `TrustedLinkPolicy`, then let employees connect per-person read-only OAuth integrations.
