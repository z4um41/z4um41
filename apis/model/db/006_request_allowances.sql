-- Request allowances are created by the model API for a being's inside, never trusted from an id alone (#96).
-- Before an inside sends its outside an ask, it signs a request for a budget under its own stable operation key
-- (request_ref, from its durable work and invocation) and the exact task; the API creates a request allowance for
-- that being's outside, drawing on the outside's standing allowance (which only the owner sets), expiring. The
-- inside then sends one ask carrying the pair; the outside spends it only by naming both. The Matrix event that
-- carried the ask is recorded afterwards for tracing and authorizes nothing. Applied as zaum_models.

ALTER TABLE models.allowances ADD COLUMN expires_at timestamptz;
ALTER TABLE models.allowances ADD COLUMN lifetime_s integer;
ALTER TABLE models.allowances ADD COLUMN task_sha256 text;
ALTER TABLE models.allowances ADD COLUMN ask_event_id text;
ALTER TABLE models.allowances ADD CONSTRAINT request_allowances_expire
    CHECK ((scope = 'request') = (expires_at IS NOT NULL AND lifetime_s IS NOT NULL AND task_sha256 IS NOT NULL));
-- One request allowance per ask: asking again for the same request returns it, never a second budget.
CREATE UNIQUE INDEX allowances_one_per_request ON models.allowances (being, side, request_ref)
    WHERE scope = 'request';

INSERT INTO models.migrations (name) VALUES ('006_request_allowances');
