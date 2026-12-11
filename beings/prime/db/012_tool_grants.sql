-- Inside tool grants bound to exact proposals (#97). The inside (Prime, or any inside) may propose a tool: an exact
-- envelope naming the installation, this being, the inside side, the tool, its definition's digest, its purpose and
-- its expiry (or, explicitly, none). The proposal's id is the SHA-256 of that envelope, so any change is a different
-- proposal. A proposal authorizes nothing. Only the owner grants it, by naming that id; a grant can expire and the
-- owner can revoke it. Every grant and revocation is an immutable receipt keyed by the owner command's operation.
-- The outside's specialty tools are its own application's business: outside proposals and grants are refused here.
-- Applied as postgres, in one transaction, after 011.

INSERT INTO being.migrations (name) VALUES ('012_tool_grants');

CREATE FUNCTION being.proposal_id(p_installation text, p_being text, p_side text, p_tool text, p_definition text,
                                  p_purpose text, p_expires_in_s integer, p_no_expiry boolean) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT encode(sha256(convert_to(jsonb_build_array(p_installation, p_being, p_side, p_tool, p_definition, p_purpose,
                                                      p_expires_in_s, p_no_expiry)::text, 'UTF8')), 'hex')
$$;

CREATE TABLE being.tool_proposals (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{64}$'),
    installation text NOT NULL CHECK (installation <> ''),
    being text NOT NULL CHECK (being = 'prime'),
    side text NOT NULL CHECK (side = 'inside'),
    tool text NOT NULL CHECK (tool ~ '^[a-z][a-z0-9_]{0,63}$'),
    definition_sha256 text NOT NULL CHECK (definition_sha256 ~ '^[0-9a-f]{64}$'),
    purpose text NOT NULL CHECK (btrim(purpose) <> ''),
    expires_in_s integer CHECK (expires_in_s IS NULL OR expires_in_s > 0),
    no_expiry boolean NOT NULL,
    proposed_by text NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((expires_in_s IS NULL) = no_expiry),
    CHECK (id = being.proposal_id(installation, being, side, tool, definition_sha256, purpose, expires_in_s, no_expiry))
);
ALTER TABLE being.tool_proposals OWNER TO prime_owner;
CREATE TRIGGER tool_proposals_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON being.tool_proposals
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

CREATE TABLE being.tool_grants (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    proposal_id text NOT NULL REFERENCES being.tool_proposals (id),
    tool text NOT NULL,
    definition_sha256 text NOT NULL,
    operation text NOT NULL UNIQUE,
    granted_by text NOT NULL,
    surface text NOT NULL,
    reason text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz,                      -- NULL only for a proposal that explicitly asked for no expiry
    revoked_at timestamptz,
    revoke_operation text UNIQUE,
    revoked_by text,
    revoke_surface text,
    revoke_reason text,
    CHECK ((revoked_at IS NULL) = (revoke_operation IS NULL) AND (revoked_at IS NULL) = (revoked_by IS NULL)
           AND (revoked_at IS NULL) = (revoke_surface IS NULL) AND (revoked_at IS NULL) = (revoke_reason IS NULL))
);
ALTER TABLE being.tool_grants OWNER TO prime_owner;
-- A grant never changes, except that it may be revoked once.
CREATE FUNCTION being.tool_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
       OR (NEW.id, NEW.proposal_id, NEW.tool, NEW.definition_sha256, NEW.operation, NEW.granted_by, NEW.surface,
           NEW.reason, NEW.granted_at, NEW.expires_at)
          IS DISTINCT FROM (OLD.id, OLD.proposal_id, OLD.tool, OLD.definition_sha256, OLD.operation, OLD.granted_by,
                            OLD.surface, OLD.reason, OLD.granted_at, OLD.expires_at) THEN
        RAISE EXCEPTION 'tool grant % is immutable except for one revocation', OLD.id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER tool_grant_change BEFORE UPDATE ON being.tool_grants FOR EACH ROW EXECUTE FUNCTION being.tool_grant_change();
CREATE TRIGGER tool_grants_no_delete BEFORE DELETE OR TRUNCATE ON being.tool_grants
    FOR EACH STATEMENT EXECUTE FUNCTION being.refuse_change();

-- The inside reads proposals and grants (all of them are its own); the outside sees none.
ALTER TABLE being.tool_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.tool_proposals FORCE ROW LEVEL SECURITY;
ALTER TABLE being.tool_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE being.tool_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY inside_reads ON being.tool_proposals FOR SELECT TO prime USING (true);
CREATE POLICY owner_all ON being.tool_proposals FOR ALL TO prime_owner USING (true) WITH CHECK (true);
CREATE POLICY inside_reads ON being.tool_grants FOR SELECT TO prime USING (true);
CREATE POLICY owner_all ON being.tool_grants FOR ALL TO prime_owner USING (true) WITH CHECK (true);
GRANT SELECT ON being.tool_proposals, being.tool_grants TO prime, prime_admin;

CREATE FUNCTION being.propose_tool(p_installation text, p_side text, p_tool text, p_definition text, p_purpose text,
                                   p_expires_in_s integer, p_no_expiry boolean, p_proposed_by text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE pid text;
BEGIN
    IF p_side <> 'inside' THEN
        RAISE EXCEPTION 'only inside tools are proposed here; an outside''s tools are its own application''s';
    END IF;
    IF coalesce(btrim(p_proposed_by), '') = '' THEN
        RAISE EXCEPTION 'a proposal names who proposed it';
    END IF;
    pid := being.proposal_id(p_installation, 'prime', p_side, p_tool, p_definition, p_purpose, p_expires_in_s,
                             p_no_expiry);
    INSERT INTO being.tool_proposals (id, installation, being, side, tool, definition_sha256, purpose, expires_in_s,
                                      no_expiry, proposed_by)
    VALUES (pid, p_installation, 'prime', p_side, p_tool, p_definition, p_purpose, p_expires_in_s, p_no_expiry,
            p_proposed_by)
    ON CONFLICT (id) DO NOTHING;                -- the same exact proposal again is the same proposal
    RETURN pid;
END $$;
ALTER FUNCTION being.propose_tool(text, text, text, text, text, integer, boolean, text) OWNER TO prime_owner;
REVOKE ALL ON FUNCTION being.propose_tool(text, text, text, text, text, integer, boolean, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION being.propose_tool(text, text, text, text, text, integer, boolean, text)
    TO prime, prime_owner;

CREATE FUNCTION being.owner_grant(p_installation text, p_proposal text, p_operation text, p_actor text, p_surface text,
                                  p_reason text) RETURNS being.tool_grants
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE p being.tool_proposals; g being.tool_grants;
BEGIN
    IF coalesce(btrim(p_operation), '') = '' OR coalesce(btrim(p_actor), '') = '' OR coalesce(btrim(p_surface), '') = ''
       OR coalesce(btrim(p_reason), '') = '' THEN
        RAISE EXCEPTION 'a grant names its operation, actor, surface and reason';
    END IF;
    -- One grant operation at a time: an exact concurrent retry waits here and then finds the committed receipt.
    PERFORM pg_advisory_xact_lock(hashtext('being.owner_grant:' || p_operation));
    SELECT * INTO p FROM being.tool_proposals WHERE id = p_proposal FOR SHARE;
    SELECT * INTO g FROM being.tool_grants WHERE operation = p_operation;
    IF FOUND THEN
        IF g.proposal_id <> p_proposal THEN
            RAISE EXCEPTION 'operation % was already used for another grant', p_operation;
        END IF;
        RETURN g;
    END IF;
    IF p.id IS NULL THEN
        RAISE EXCEPTION 'there is no proposal %; a grant names an exact proposal', p_proposal;
    END IF;
    -- The trusted installation (the owner binding's) must be the one the proposal is for.
    IF p.installation IS DISTINCT FROM p_installation THEN
        RAISE EXCEPTION 'proposal % is for installation %, not %', p_proposal, p.installation, p_installation;
    END IF;
    INSERT INTO being.tool_grants (proposal_id, tool, definition_sha256, operation, granted_by, surface, reason, expires_at)
    VALUES (p.id, p.tool, p.definition_sha256, p_operation, p_actor, p_surface, p_reason,
            CASE WHEN p.no_expiry THEN NULL ELSE clock_timestamp() + make_interval(secs => p.expires_in_s) END)
    RETURNING * INTO g;
    RETURN g;
END $$;
ALTER FUNCTION being.owner_grant(text, text, text, text, text, text) OWNER TO prime_owner;
REVOKE ALL ON FUNCTION being.owner_grant(text, text, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION being.owner_grant(text, text, text, text, text, text) TO prime_owner;

CREATE FUNCTION being.owner_revoke(p_grant bigint, p_operation text, p_actor text, p_surface text, p_reason text)
    RETURNS being.tool_grants
LANGUAGE plpgsql SECURITY DEFINER SET search_path = being, pg_temp AS $$
DECLARE g being.tool_grants;
BEGIN
    IF coalesce(btrim(p_operation), '') = '' OR coalesce(btrim(p_actor), '') = '' OR coalesce(btrim(p_surface), '') = ''
       OR coalesce(btrim(p_reason), '') = '' THEN
        RAISE EXCEPTION 'a revocation names its operation, actor, surface and reason';
    END IF;
    SELECT * INTO g FROM being.tool_grants WHERE id = p_grant FOR UPDATE;
    IF g.id IS NULL THEN
        RAISE EXCEPTION 'there is no grant %', p_grant;
    END IF;
    IF g.revoked_at IS NOT NULL THEN
        IF g.revoke_operation = p_operation THEN
            RETURN g;                           -- the same revocation again
        END IF;
        RAISE EXCEPTION 'grant % was already revoked', p_grant;
    END IF;
    UPDATE being.tool_grants SET revoked_at = clock_timestamp(), revoke_operation = p_operation, revoked_by = p_actor,
                                 revoke_surface = p_surface, revoke_reason = p_reason
    WHERE id = p_grant RETURNING * INTO g;
    RETURN g;
END $$;
ALTER FUNCTION being.owner_revoke(bigint, text, text, text, text) OWNER TO prime_owner;
REVOKE ALL ON FUNCTION being.owner_revoke(bigint, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION being.owner_revoke(bigint, text, text, text, text) TO prime_owner;
