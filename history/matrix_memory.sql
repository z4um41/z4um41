-- Cloud-agnostic PostgreSQL + pgvector schema for ZAUM Matrix Memory indexing.
-- Works on self-hosted/Docker Postgres, AWS RDS/Aurora PostgreSQL, and GCP Cloud SQL.

BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS zaum_embedding_profile (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  model text NOT NULL,
  revision text NOT NULL,
  instruction text NOT NULL
);

INSERT INTO zaum_embedding_profile (model, revision, instruction)
VALUES (
  'Qwen/Qwen3-Embedding-0.6B',
  '97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3',
  'Given a question, retrieve the relevant messages from the conversation.'
)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS zaum_matrix_messages (
  event text PRIMARY KEY,
  room text NOT NULL,
  sender text NOT NULL,
  recipient text NOT NULL CHECK (sender <> recipient),
  room_scope text NOT NULL DEFAULT 'pair' CHECK (room_scope IN ('pair', 'watcher', 'prime_peer')),
  fingerprint text NOT NULL,
  queued_at timestamptz NOT NULL DEFAULT now(),
  available_at timestamptz DEFAULT now(),
  attempts integer NOT NULL DEFAULT 0,
  failure text,
  space text,
  embedding vector(1024),
  hidden_from text,
  CHECK ((space IS NULL) = (embedding IS NULL))
);

CREATE INDEX IF NOT EXISTS zaum_matrix_pending
ON zaum_matrix_messages (available_at, queued_at) WHERE available_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS zaum_matrix_speaker ON zaum_matrix_messages (sender);
CREATE INDEX IF NOT EXISTS zaum_matrix_recipient ON zaum_matrix_messages (recipient);

COMMIT;
