-- Owner sovereignty controls: factory reset, selective memory overrides, audit log, and import/export helpers.
BEGIN;

CREATE TABLE api.owner_audit (
    audit_id bigserial PRIMARY KEY,
    action text NOT NULL CHECK (action <> ''),
    actor text NOT NULL CHECK (actor <> ''),
    reason text NOT NULL,
    details_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE api.owner_memory_overrides (
    override_id bigserial PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('summaries', 'outside_receipts')),
    item_id text NOT NULL CHECK (item_id <> ''),
    action text NOT NULL CHECK (action IN ('edit', 'hide')),
    replacement_json jsonb,
    reason text NOT NULL,
    actor text NOT NULL CHECK (actor <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (kind, item_id)
);

CREATE FUNCTION api.owner_list_summaries()
RETURNS TABLE (
    being text,
    id bigint,
    side text,
    scope text,
    level integer,
    covers jsonb,
    text text,
    route text,
    call_id bigint,
    created_at timestamptz
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = api, being, pg_catalog
AS $$
    SELECT s.being, s.id, s.side, s.scope, s.level, s.covers, s.text, s.route, s.call_id, s.created_at
    FROM being.summaries s
    ORDER BY s.being, s.id;
$$;

CREATE FUNCTION api.owner_list_runtime_state()
RETURNS TABLE (
    being text,
    revision bigint,
    state jsonb,
    self_text text,
    dialogue_stop jsonb,
    updated_at timestamptz
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = api, being, pg_catalog
AS $$
    SELECT r.being, r.revision, r.state, r.self_text, r.dialogue_stop, r.updated_at
    FROM being.runtime_state r
    ORDER BY r.being;
$$;

CREATE FUNCTION api.owner_update_runtime_state(p_being text, p_state jsonb, p_self_text text DEFAULT NULL)
RETURNS TABLE (
    being text,
    revision bigint,
    state jsonb,
    self_text text,
    dialogue_stop jsonb,
    updated_at timestamptz
)
LANGUAGE sql
SECURITY DEFINER
SET search_path = api, being, pg_catalog
AS $$
    UPDATE being.runtime_state
    SET state = p_state,
        self_text = COALESCE(p_self_text, self_text),
        dialogue_stop = NULL,
        revision = revision + 1,
        updated_at = clock_timestamp()
    WHERE being.runtime_state.being = p_being
    RETURNING being.runtime_state.being, being.runtime_state.revision, being.runtime_state.state,
              being.runtime_state.self_text, being.runtime_state.dialogue_stop, being.runtime_state.updated_at;
$$;

CREATE FUNCTION api.owner_factory_reset(p_actor text, p_reason text)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = api, being, pg_catalog
AS $$
DECLARE
    v_req integer;
    v_grants integer;
    v_creds integer;
    v_state integer;
    v_idem integer;
    v_receipts integer;
    v_overrides integer;
    v_runtime integer;
    v_counts jsonb;
BEGIN
    DELETE FROM api.outside_action_requests;
    GET DIAGNOSTICS v_req = ROW_COUNT;

    DELETE FROM api.outside_standing_grants;
    GET DIAGNOSTICS v_grants = ROW_COUNT;

    DELETE FROM api.outside_credentials;
    GET DIAGNOSTICS v_creds = ROW_COUNT;

    DELETE FROM api.outside_state;
    GET DIAGNOSTICS v_state = ROW_COUNT;

    DELETE FROM api.dialogue_idempotency;
    GET DIAGNOSTICS v_idem = ROW_COUNT;

    DELETE FROM api.outside_receipts;
    GET DIAGNOSTICS v_receipts = ROW_COUNT;

    DELETE FROM api.owner_memory_overrides;
    GET DIAGNOSTICS v_overrides = ROW_COUNT;

    UPDATE being.runtime_state
    SET state = '{}'::jsonb,
        dialogue_stop = NULL,
        revision = revision + 1,
        updated_at = clock_timestamp();
    GET DIAGNOSTICS v_runtime = ROW_COUNT;

    v_counts := jsonb_build_object(
        'outside_action_requests', v_req,
        'outside_standing_grants', v_grants,
        'outside_credentials', v_creds,
        'outside_state', v_state,
        'dialogue_idempotency', v_idem,
        'outside_receipts', v_receipts,
        'owner_memory_overrides', v_overrides,
        'runtime_state_reset', v_runtime
    );

    INSERT INTO api.owner_audit (action, actor, reason, details_json)
    VALUES ('factory_reset', p_actor, p_reason, v_counts);

    RETURN v_counts;
END $$;

GRANT SELECT, INSERT, UPDATE, DELETE ON api.owner_memory_overrides TO zaum_api;
GRANT SELECT, INSERT ON api.owner_audit TO zaum_api;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA api TO zaum_api;
GRANT EXECUTE ON FUNCTION
    api.owner_list_summaries(),
    api.owner_list_runtime_state(),
    api.owner_update_runtime_state(text, jsonb, text),
    api.owner_factory_reset(text, text)
TO zaum_api;

INSERT INTO models.migrations(name) VALUES ('017_owner_sovereignty');

COMMIT;
