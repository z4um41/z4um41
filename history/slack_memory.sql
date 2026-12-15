-- Cloud-agnostic PostgreSQL + pgvector schema for index-once, verify-as-person Slack memory.
-- Works identically on self-hosted pgvector, AWS RDS/Aurora PostgreSQL, and GCP Cloud SQL.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS slack_memory_messages (
    workspace_id    TEXT NOT NULL,
    channel_id      TEXT NOT NULL,
    message_ts      TEXT NOT NULL,
    thread_ts       TEXT,
    author_user_id  TEXT NOT NULL,
    text_digest     TEXT NOT NULL,
    embedding       vector(1536),
    indexed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted         BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (workspace_id, channel_id, message_ts)
);

CREATE INDEX IF NOT EXISTS idx_slack_memory_embedding_hnsw
    ON slack_memory_messages USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS slack_memory_forgotten (
    workspace_id    TEXT NOT NULL,
    person_id       TEXT NOT NULL,
    channel_id      TEXT NOT NULL,
    message_ts      TEXT NOT NULL,
    forgotten_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, person_id, channel_id, message_ts)
);
