-- Every chat and summary call's words, kept: what was sent (the messages and the tools offered) and what came back.
-- What was sent is kept as parts, each distinct text once by its SHA-256, and each call lists its parts in order, so
-- a context that repeats from call to call costs its new parts only. A call's request is rebuilt exactly by joining
-- models.call_parts to models.text_parts in seq order. The model doctor reads all of it (zaum_models_reader).
-- Applied as zaum_models, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/004_call_text.sql

CREATE TABLE models.text_parts (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    content text NOT NULL,
    chars integer NOT NULL,
    first_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- One row per message sent, in order; seq 0 is the tools offered, when there were any. role is the message's role
-- (system, user, assistant, tool) or 'tools'.
CREATE TABLE models.call_parts (
    call_id bigint NOT NULL REFERENCES models.calls (id),
    seq integer NOT NULL,
    role text NOT NULL,
    sha256 text NOT NULL REFERENCES models.text_parts (sha256),
    PRIMARY KEY (call_id, seq)
);
CREATE INDEX call_parts_by_part ON models.call_parts (sha256);

-- What came back: the reply message as the provider gave it (its content, its tool calls), or nothing when every
-- route failed. options are the other fields of the request (temperature, max_tokens and the like).
CREATE TABLE models.call_replies (
    call_id bigint PRIMARY KEY REFERENCES models.calls (id),
    reply jsonb,
    options jsonb NOT NULL DEFAULT '{}'::jsonb
);

GRANT SELECT, INSERT ON models.text_parts, models.call_parts, models.call_replies TO zaum_model_api;
GRANT SELECT ON models.text_parts, models.call_parts, models.call_replies TO zaum_models_reader;

INSERT INTO models.migrations (name) VALUES ('004_call_text');
