-- The owner's recovery of a stopped unit of work (#97). Work that stopped on its allowance (allowance_refused) or on a
-- context that would not fit (context_unfit) ends 'failed', which is terminal. Only the owner may put that same work
-- back to 'retrying', by naming the exact stop it lifts: the work keeps its id, messages, steps, events and creation
-- time, so its pending calls resume with their original identities and its history stays as evidence. Each recovery
-- writes an immutable receipt in the same transaction; the work trigger allows failed -> retrying only when such a
-- receipt was written for that work in the current transaction. No other path, flag or setting can do it.
-- Applied as postgres, in one transaction, after the files before it.

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prime_owner') THEN
        CREATE ROLE prime_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO prime_owner', current_database());
END $$;
GRANT USAGE ON SCHEMA being TO prime_owner;
INSERT INTO being.migrations (name) VALUES ('011_owner_recovery');

CREATE TABLE being.work_recoveries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_id bigint NOT NULL REFERENCES being.work (id),
    operation text NOT NULL UNIQUE,           -- the owner command that did it: a Matrix event or a host invocation
    stop_kind text NOT NULL CHECK (stop_kind IN ('allowance_refused', 'context_unfit')),
    stop_sha256 text NOT NULL CHECK (stop_sha256 ~ '^[0-9a-f]{64}$'),
    stop_position integer NOT NULL CHECK (stop_position >= 1),   -- the stop step's 1-based place in work.steps
    actor text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    recovered_txid bigint NOT NULL DEFAULT txid_current(),
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (work_id, stop_sha256)             -- one stop is lifted once; a later stop needs its own confirmation
);
-- Owned by the owner role: no agent role (prime, prime_outside, the API) can write a receipt.
ALTER TABLE being.work_recoveries OWNER TO prime_owner;
CREATE TRIGGER work_recoveries_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.work_recoveries
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();
GRANT SELECT ON being.work_recoveries TO prime, prime_outside, prime_admin;
-- Each side sees only the receipts of its own work, like being.work itself; the owner role sees all.
ALTER TABLE being.work_recoveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.work_recoveries FORCE ROW LEVEL SECURITY;
CREATE POLICY inside_own ON being.work_recoveries FOR SELECT TO prime
    USING (EXISTS (SELECT 1 FROM being.work w WHERE w.id = work_id AND w.side = 'inside'));
CREATE POLICY outside_own ON being.work_recoveries FOR SELECT TO prime_outside
    USING (EXISTS (SELECT 1 FROM being.work w WHERE w.id = work_id AND w.side = 'outside'));
CREATE POLICY owner_all ON being.work_recoveries FOR ALL TO prime_owner USING (true) WITH CHECK (true);

-- The stop a recovery may lift: the work's latest allowance_refused or context_unfit step, fingerprinted by its
-- position and stored JSON, so the same content at another position is a different stop.
CREATE FUNCTION being.latest_stop(steps jsonb) RETURNS TABLE (kind text, sha256 text, step jsonb, place integer)
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN elem ? 'allowance_refused' THEN 'allowance_refused' ELSE 'context_unfit' END,
           encode(sha256(convert_to(ord::text || ':' || elem::text, 'UTF8')), 'hex'), elem, ord::integer
    FROM jsonb_array_elements(steps) WITH ORDINALITY AS t(elem, ord)
    WHERE elem ? 'allowance_refused' OR elem ? 'context_unfit'
    ORDER BY ord DESC LIMIT 1
$$;

CREATE OR REPLACE FUNCTION being.work_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.side, NEW.created_at) IS DISTINCT FROM (OLD.side, OLD.created_at) THEN
        RAISE EXCEPTION 'work % cannot change side or creation time', OLD.id;
    END IF;
    IF OLD.state = 'failed' AND NEW.state = 'retrying' AND EXISTS (
            SELECT 1 FROM being.work_recoveries r WHERE r.work_id = OLD.id AND r.recovered_txid = txid_current()) THEN
        -- The owner's recovery, receipted in this transaction: the same work, history untouched.
        IF (NEW.messages, NEW.steps, NEW.attempt, NEW.session_id) IS DISTINCT FROM
           (OLD.messages, OLD.steps, OLD.attempt, OLD.session_id) THEN
            RAISE EXCEPTION 'a recovery of work % keeps its messages, steps and attempt', OLD.id;
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.state IN ('ended', 'failed') THEN
        RAISE EXCEPTION 'work % is %', OLD.id, OLD.state;
    END IF;
    IF NOT ((OLD.state = 'running' AND NEW.state IN ('running', 'retrying', 'ended', 'failed'))
            OR (OLD.state = 'retrying' AND NEW.state IN ('running', 'failed'))) THEN
        RAISE EXCEPTION 'work % cannot go from % to %', OLD.id, OLD.state, NEW.state;
    END IF;
    RETURN NEW;
END $$;

-- The owner role sees and updates work only through being.owner_recover.
CREATE POLICY owner_reads ON being.work FOR SELECT TO prime_owner USING (true);
CREATE POLICY owner_recovers ON being.work FOR UPDATE TO prime_owner USING (true) WITH CHECK (true);
GRANT SELECT, UPDATE ON being.work TO prime_owner;

CREATE FUNCTION being.owner_recover(p_work bigint, p_side text, p_stop_sha256 text, p_operation text, p_actor text,
                                    p_surface text, p_reason text) RETURNS being.work_recoveries
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE
    w being.work;
    stop record;
    receipt being.work_recoveries;
BEGIN
    IF coalesce(btrim(p_operation), '') = '' OR coalesce(btrim(p_actor), '') = '' OR coalesce(btrim(p_surface), '') = ''
       OR coalesce(btrim(p_reason), '') = '' THEN
        RAISE EXCEPTION 'a recovery names its operation, actor, surface and reason';
    END IF;
    -- Lock first, then look for this operation's receipt: a concurrent replay waits and returns it.
    SELECT * INTO w FROM being.work WHERE id = p_work FOR UPDATE;
    SELECT * INTO receipt FROM being.work_recoveries WHERE operation = p_operation;
    IF FOUND THEN
        IF receipt.work_id <> p_work OR receipt.stop_sha256 <> p_stop_sha256 THEN
            RAISE EXCEPTION 'operation % was already used for another recovery', p_operation;
        END IF;
        RETURN receipt;
    END IF;
    IF w.id IS NULL OR w.side <> p_side THEN
        RAISE EXCEPTION 'there is no % work %', p_side, p_work;
    END IF;
    IF w.state <> 'failed' THEN
        RAISE EXCEPTION 'work % is %, not stopped', p_work, w.state;
    END IF;
    SELECT * INTO stop FROM being.latest_stop(w.steps);
    IF stop.sha256 IS NULL THEN
        RAISE EXCEPTION 'work % did not stop on its allowance or context fit', p_work;
    END IF;
    IF stop.sha256 <> p_stop_sha256 THEN
        RAISE EXCEPTION 'work %''s latest stop is %, not %; inspect it again', p_work, stop.sha256, p_stop_sha256;
    END IF;
    IF EXISTS (SELECT 1 FROM being.work_recoveries WHERE work_id = p_work AND stop_sha256 = p_stop_sha256) THEN
        RAISE EXCEPTION 'that stop of work % was already recovered', p_work;
    END IF;
    INSERT INTO being.work_recoveries (work_id, operation, stop_kind, stop_sha256, stop_position, actor, surface, reason)
    VALUES (p_work, p_operation, stop.kind, p_stop_sha256, stop.place, p_actor, p_surface, p_reason)
    RETURNING * INTO receipt;
    BEGIN
        UPDATE being.work SET state = 'retrying', owner = NULL, lease_until = NULL, finished_at = NULL,
                              next_try_at = clock_timestamp()
        WHERE id = p_work;
    EXCEPTION WHEN unique_violation THEN
        RAISE EXCEPTION 'the % side already has active work; recovering work % would make two', p_side, p_work;
    END;
    RETURN receipt;
END $$;
ALTER FUNCTION being.owner_recover(bigint, text, text, text, text, text, text) OWNER TO prime_owner;
REVOKE ALL ON FUNCTION being.owner_recover(bigint, text, text, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION being.owner_recover(bigint, text, text, text, text, text, text) TO prime_owner;
