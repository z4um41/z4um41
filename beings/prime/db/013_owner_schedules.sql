-- The owner reads prime's scheduled messages and cancels one, without the model (#97). A cancellation keeps the
-- row (008's trigger allows only delivery or cancelling) and writes an immutable receipt keyed by the owner command,
-- so a replayed command returns its receipt and changes nothing.
-- Applied as postgres, in one transaction, after the files before it.

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prime_owner') THEN
        CREATE ROLE prime_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO prime_owner', current_database());
END $$;
GRANT USAGE ON SCHEMA being TO prime_owner;
INSERT INTO being.migrations (name) VALUES ('013_owner_schedules');

CREATE TABLE being.schedule_cancellations (
    operation text PRIMARY KEY,
    schedule_id bigint NOT NULL UNIQUE REFERENCES being.schedule (id),
    actor text NOT NULL CHECK (btrim(actor) <> ''),
    surface text NOT NULL CHECK (btrim(surface) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    cancelled_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cancelled_txid bigint NOT NULL DEFAULT txid_current()
);
CREATE TRIGGER schedule_cancellations_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.schedule_cancellations
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

-- The owner role's cancellation counts only with a receipt written in the same transaction; the database enforces
-- it, so the column grant below cannot cancel without one. The inside's own cancel path is unchanged.
CREATE FUNCTION being.owner_cancel_needs_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM being.schedule_cancellations c
            WHERE c.schedule_id = OLD.id AND c.cancelled_txid = txid_current()) THEN
        RAISE EXCEPTION 'the owner cancels scheduled message % only with a receipt in the same transaction', OLD.id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER schedule_owner_cancel_receipt BEFORE UPDATE ON being.schedule FOR EACH ROW
    WHEN (current_user = 'prime_owner') EXECUTE FUNCTION being.owner_cancel_needs_receipt();

GRANT SELECT ON being.schedule TO prime_owner;
GRANT UPDATE (cancelled_at, why) ON being.schedule TO prime_owner;
GRANT SELECT, INSERT ON being.schedule_cancellations TO prime_owner;
GRANT SELECT ON being.schedule_cancellations TO prime, prime_reader, prime_admin;
