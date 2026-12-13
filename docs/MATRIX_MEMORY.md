# Matrix Memory Queue & Per-Asker Vector Search

ZAUM uses Matrix as the authoritative store for conversation text and PostgreSQL + `pgvector` as the durable indexing queue and vector search index.

## Core Design Invariants

1. **Matrix owns the text; Postgres owns the index queue.**
   - After Matrix accepts an event, the speaker enqueues a lightweight `MessageRef` (`event`, `room`, `sender`, `recipient`, `room_scope`, `fingerprint`) with `ON CONFLICT (event) DO NOTHING`.
   - If Postgres is temporarily unavailable, the Matrix send still stands and the event reference can be re-enqueued without resending any message.
2. **Dual-scope search isolation (`outside` vs `inside`).**
   - **`outside` scope** (Slack/web/voice door): may search **only** its own `pair` room. It cannot escalate to `inside` scope.
   - **`inside` scope** (Prime): searches its `pair`, `watcher`, and `prime_peer` rooms, verifying both participants' identities.
3. **Live read-as-asker verification.**
   - Vector search checks up to 12 nearest candidates and returns at most 5 hits.
   - Every candidate is verified live on Matrix **as the asking identity** before contributing any text. Redacted, moved, or inaccessible events contribute zero text.
4. **Independent participant forget.**
   - Deleting personal memory removes self-only rows immediately.
   - Shared rows (e.g. Prime-to-Prime rooms) set `hidden_from` for the forgetting participant without erasing the other participant's index; once both forget, the row is deleted.
5. **Cloud-agnostic Postgres (`FOR UPDATE SKIP LOCKED`).**
   - Multiple worker replicas claim up to 8 rows per batch safely without Cloud Tasks or any GCP-specific connector.
   - Transient embedding failures back off exponentially from `90s` up to `1 hour`.
   - Matrix read errors or explicit input rejections stop after 3 attempts; invisible events are skipped cleanly.

## Setup Across Deployment Targets

Apply [matrix_memory.sql](../history/matrix_memory.sql) to any PostgreSQL 15+ database with `pgvector`:

| Target | Postgres + pgvector | Matrix Homeserver | Embedding Server |
| --- | --- | --- | --- |
| **On-Prem / Home (Docker)** | `pgvector/pgvector:pg16` container | Synapse container (`compose.yaml`) | Local HF TEI, Ollama, or deterministic |
| **AWS** | Amazon RDS / Aurora PostgreSQL (`pgvector`) | Synapse on ECS Fargate / EC2 | HF TEI on ECS/EC2 or Bedrock Titan |
| **GCP** | Cloud SQL PostgreSQL (`pgvector`) | Synapse on Cloud Run / GCE | HF TEI on Cloud Run (private IAM) |

## Operational Health Query

```sql
SELECT
  count(*) FILTER (WHERE available_at <= now()) AS ready,
  count(*) FILTER (WHERE failure = 'embedding' AND available_at IS NOT NULL) AS waiting_for_embedder,
  max(now() - queued_at) FILTER (WHERE available_at IS NOT NULL) AS oldest_unfinished,
  count(*) FILTER (WHERE failure IN ('matrix','rejected') AND available_at IS NULL) AS exhausted,
  count(*) FILTER (WHERE failure = 'invisible') AS invisible
FROM zaum_matrix_messages;
```
