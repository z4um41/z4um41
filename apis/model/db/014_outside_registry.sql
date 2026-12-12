-- The outside registry (internal-dialogue, ratified by the human 2026-11-15, task 3.1): each outside ЗАУМ runs, known by
-- its workload identity, and the grants its tokens may carry. The host token broker identifies a caller by the
-- kernel (SO_PEERCRED: uid, pid, and the pid's systemd unit) and looks it up here; an unregistered caller gets no
-- token. External platforms are not accepted yet (decision 4), so every outside is a host outside. The owner
-- (zaum_models) registers, deregisters and grants; the token broker and token service may only read.
-- Applied as postgres, in one transaction:  psql -v ON_ERROR_STOP=1 -d zaum_models -f apis/model/db/014_outside_registry.sql

-- The token service only reads. A role of that name that already exists must already be exactly that: no elevated
-- attribute and no membership in another role. Anything else stops the migration; it is never altered silently.
DO $$
DECLARE
    r pg_roles;
    member_of text;
BEGIN
    SELECT * INTO r FROM pg_roles WHERE rolname = 'zaum_token_service';
    IF NOT FOUND THEN
        CREATE ROLE zaum_token_service LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
        RETURN;
    END IF;
    IF r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls THEN
        RAISE EXCEPTION 'zaum_token_service already exists with elevated attributes (superuser %, createdb %, '
                        'createrole %, replication %, bypassrls %); it must only read',
                        r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolbypassrls;
    END IF;
    IF NOT r.rolcanlogin THEN
        RAISE EXCEPTION 'zaum_token_service already exists without LOGIN; the broker could not connect as it';
    END IF;
    SELECT string_agg(g.rolname, ', ' ORDER BY g.rolname) INTO member_of
    FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid WHERE m.member = r.oid;
    IF member_of IS NOT NULL THEN
        RAISE EXCEPTION 'zaum_token_service already exists as a member of %; it must hold only this migration''s grants',
                        member_of;
    END IF;
END $$;
GRANT CONNECT ON DATABASE zaum_models TO zaum_token_service;

SET ROLE zaum_models;

CREATE TABLE models.outsides (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    being text NOT NULL CHECK (being ~ '^[a-z][a-z0-9-]{0,62}$'),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),       -- what the outside is, e.g. skywatch-planes
    host text NOT NULL CHECK (host ~ '^[a-z0-9][a-z0-9.-]{0,252}$'), -- the machine whose broker vouches for it
    unit text NOT NULL CHECK (unit ~ '^[A-Za-z0-9:_.@-]+\.service$'),  -- its systemd unit there
    unix_user text NOT NULL CHECK (unix_user ~ '^[a-z_][a-z0-9_-]{0,31}$'),
    registered_by text NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL,
    deregistered_by text,
    deregistered_at timestamptz,
    deregistered_reason text,
    CHECK ((deregistered_at IS NULL) = (deregistered_by IS NULL) AND (deregistered_at IS NULL) = (deregistered_reason IS NULL))
);
-- One registered outside per host and unit at a time; a being may have several outsides.
CREATE UNIQUE INDEX outsides_one_per_unit ON models.outsides (host, unit) WHERE deregistered_at IS NULL;

-- Only deregistration changes a registration, once; nothing is ever deleted.
CREATE FUNCTION models.outside_deregister_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'UPDATE' THEN
        RAISE EXCEPTION 'outside registrations are never deleted';
    END IF;
    IF OLD.deregistered_at IS NOT NULL THEN
        RAISE EXCEPTION 'outside % is already deregistered', OLD.id;
    END IF;
    IF (NEW.id, NEW.being, NEW.name, NEW.host, NEW.unit, NEW.unix_user, NEW.registered_by, NEW.registered_at, NEW.reason)
            IS DISTINCT FROM
       (OLD.id, OLD.being, OLD.name, OLD.host, OLD.unit, OLD.unix_user, OLD.registered_by, OLD.registered_at, OLD.reason) THEN
        RAISE EXCEPTION 'only deregistration changes an outside registration';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER outsides_deregister_once BEFORE UPDATE OR DELETE ON models.outsides
    FOR EACH ROW EXECUTE FUNCTION models.outside_deregister_once();

-- What an outside's tokens may carry: a service, the operations on it, and optionally the data they reach. A grant
-- is explicit, per outside; revoking it is the only change.
CREATE TABLE models.outside_grants (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    outside_id bigint NOT NULL REFERENCES models.outsides (id),
    service text NOT NULL CHECK (service IN ('being', 'model', 'memory')),
    operations text[] NOT NULL CHECK (cardinality(operations) > 0),
    data jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(data) = 'object'),
    granted_by text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text NOT NULL,
    expires_at timestamptz,
    revoked_by text,
    revoked_at timestamptz,
    revoked_reason text,
    CHECK ((revoked_at IS NULL) = (revoked_by IS NULL) AND (revoked_at IS NULL) = (revoked_reason IS NULL))
);

CREATE FUNCTION models.outside_grant_revoke_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'UPDATE' THEN
        RAISE EXCEPTION 'outside grants are never deleted';
    END IF;
    IF OLD.revoked_at IS NOT NULL THEN
        RAISE EXCEPTION 'outside grant % is already revoked', OLD.id;
    END IF;
    IF (NEW.id, NEW.outside_id, NEW.service, NEW.operations, NEW.data, NEW.granted_by, NEW.granted_at, NEW.reason,
        NEW.expires_at) IS DISTINCT FROM
       (OLD.id, OLD.outside_id, OLD.service, OLD.operations, OLD.data, OLD.granted_by, OLD.granted_at, OLD.reason,
        OLD.expires_at) THEN
        RAISE EXCEPTION 'only revocation changes an outside grant';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER outside_grants_revoke_once BEFORE UPDATE OR DELETE ON models.outside_grants
    FOR EACH ROW EXECUTE FUNCTION models.outside_grant_revoke_once();

CREATE TRIGGER outsides_never_truncated BEFORE TRUNCATE ON models.outsides
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();
CREATE TRIGGER outside_grants_never_truncated BEFORE TRUNCATE ON models.outside_grants
    FOR EACH STATEMENT EXECUTE FUNCTION models.refuse_change();

-- What a broker may vouch for right now: a registered outside on this host and unit, as this Unix user, with its
-- grants that are unrevoked and unexpired. One statement, so a revocation and a lookup never interleave.
CREATE VIEW models.vouchable_outsides AS
SELECT o.id AS outside_id, o.being, o.name, o.host, o.unit, o.unix_user,
       coalesce((SELECT jsonb_agg(jsonb_build_object('grant_id', g.id, 'service', g.service,
                                                      'operations', to_jsonb(g.operations), 'data', g.data,
                                                      'expires_at', g.expires_at) ORDER BY g.id)
                 FROM models.outside_grants g
                 WHERE g.outside_id = o.id AND g.revoked_at IS NULL
                   AND (g.expires_at IS NULL OR g.expires_at > clock_timestamp())), '[]'::jsonb) AS grants
FROM models.outsides o
WHERE o.deregistered_at IS NULL;

GRANT USAGE ON SCHEMA models TO zaum_token_service;
GRANT SELECT ON models.outsides, models.outside_grants, models.vouchable_outsides TO zaum_token_service;

INSERT INTO models.migrations (name) VALUES ('014_outside_registry');
RESET ROLE;
