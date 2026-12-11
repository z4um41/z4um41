-- Durable provisioning of beings (#97): an exact plan, the owner's confirmation of that plan, and one receipt per
-- step, so births and rebirths are idempotent, recoverable after a crash at any step, and race-safe. One Prime per
-- installation. Applied as zaum_models, in one transaction, in the model database.

CREATE SCHEMA lifecycle;

CREATE TABLE lifecycle.plans (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    plan jsonb NOT NULL,
    kind text NOT NULL CHECK (kind IN ('bootstrap_prime', 'rebirth')),
    installation text NOT NULL,
    being text NOT NULL,
    role text NOT NULL CHECK (role IN ('prime', 'being')),
    proposed_by text NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((kind = 'bootstrap_prime') = (role = 'prime'))
);

-- The owner's confirmation binds the exact plan by its hash; nothing else authorizes applying it.
CREATE TABLE lifecycle.confirmations (
    plan_sha256 text PRIMARY KEY REFERENCES lifecycle.plans (sha256),
    operation text NOT NULL UNIQUE,
    actor text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE lifecycle.operations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    plan_sha256 text NOT NULL UNIQUE REFERENCES lifecycle.confirmations (plan_sha256),
    state text NOT NULL CHECK (state IN ('applying', 'done', 'superseded')),
    superseded_by_operation text UNIQUE,         -- the owner command that superseded it, if it was
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    CHECK ((state IN ('done', 'superseded')) = (finished_at IS NOT NULL)),
    CHECK ((state = 'superseded') = (superseded_by_operation IS NOT NULL))
);

CREATE TABLE lifecycle.steps (
    operation_id bigint NOT NULL REFERENCES lifecycle.operations (id),
    position integer NOT NULL CHECK (position >= 1),
    key text NOT NULL,
    receipt jsonb NOT NULL,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operation_id, position),
    UNIQUE (operation_id, key)
);

-- A being being provisioned or provisioned: registered when its operation starts, so the installation's one Prime
-- slot is taken before any effect, and a racing second bootstrap is refused before it does anything.
CREATE TABLE lifecycle.beings (
    installation text NOT NULL,
    being text NOT NULL,
    role text NOT NULL CHECK (role IN ('prime', 'being')),
    operation_id bigint NOT NULL REFERENCES lifecycle.operations (id),
    PRIMARY KEY (installation, being)
);
CREATE UNIQUE INDEX one_prime_per_installation ON lifecycle.beings (installation) WHERE role = 'prime';
-- The owner's command retiring an unfinished operation: who, from where and why, kept after the being moves on.
CREATE TABLE lifecycle.supersessions (
    operation text PRIMARY KEY,                  -- the owner command's own identity
    operation_id bigint NOT NULL UNIQUE REFERENCES lifecycle.operations (id),
    actor text NOT NULL CHECK (btrim(actor) <> ''),
    surface text NOT NULL CHECK (btrim(surface) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    superseded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER supersessions_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.supersessions
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER confirmations_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.confirmations
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER steps_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.steps
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER plans_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.plans
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();

-- Prime's outside reads its installation's record and may only add proposals (outsides/prime/tools.py). The role
-- itself is created by the installer, as postgres; this file only grants to it.
GRANT USAGE ON SCHEMA lifecycle TO zaum_prime_outside;
GRANT SELECT ON lifecycle.plans, lifecycle.confirmations, lifecycle.operations, lifecycle.steps, lifecycle.beings,
    lifecycle.supersessions TO zaum_prime_outside;
GRANT INSERT ON lifecycle.plans TO zaum_prime_outside;

-- Outside admission (#97): conformance evidence computed from observed Matrix events (lifecycle/admission.py), kept
-- apart from the owner's trust decision, which binds that exact evidence and grants nothing. A plan step
-- 'outside-admission:<being>' names the evidence it relies on; apply refuses it until the decision exists.
CREATE TABLE lifecycle.admission_evidence (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    installation text NOT NULL,
    being text NOT NULL,
    record jsonb NOT NULL,
    passed boolean NOT NULL,
    recorded_by text NOT NULL CHECK (btrim(recorded_by) <> ''),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE lifecycle.admission_decisions (
    operation text PRIMARY KEY,
    evidence_sha256 text NOT NULL UNIQUE REFERENCES lifecycle.admission_evidence (sha256),
    actor text NOT NULL CHECK (btrim(actor) <> ''),
    surface text NOT NULL CHECK (btrim(surface) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER admission_evidence_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.admission_evidence
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER admission_decisions_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON lifecycle.admission_decisions
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
GRANT SELECT ON lifecycle.admission_evidence, lifecycle.admission_decisions TO zaum_prime_outside;
