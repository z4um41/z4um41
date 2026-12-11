-- Apply as postgres to zaum_models after backup. No envelope amount is set by this migration.
BEGIN;
ALTER TABLE models.envelopes ADD COLUMN notice_usd numeric(14,6)
    CHECK (notice_usd >= 0 AND notice_usd <> 'NaN'::numeric);
CREATE TABLE models.envelope_notices (
    envelope_id bigint NOT NULL REFERENCES models.envelopes(id),
    notice_usd numeric(14,6) NOT NULL CHECK (notice_usd >= 0 AND notice_usd <> 'NaN'::numeric),
    spend_usd numeric(14,6) NOT NULL CHECK (spend_usd >= notice_usd AND spend_usd <> 'NaN'::numeric),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (envelope_id, notice_usd)
);
ALTER TABLE models.envelope_notices OWNER TO zaum_models;
-- Delivery never locks or updates the event row used by funding transactions.
CREATE TABLE models.envelope_notice_deliveries (
    envelope_id bigint NOT NULL,
    notice_usd numeric(14,6) NOT NULL,
    emitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (envelope_id, notice_usd),
    FOREIGN KEY (envelope_id, notice_usd) REFERENCES models.envelope_notices
);
ALTER TABLE models.envelope_notice_deliveries OWNER TO zaum_models;
CREATE FUNCTION models.record_envelope_notice() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.notice_usd IS NOT NULL
       AND NEW.reserved_usd + NEW.settled_usd + NEW.unknown_usd >= NEW.notice_usd THEN
        INSERT INTO models.envelope_notices(envelope_id, notice_usd, spend_usd)
        VALUES (NEW.id, NEW.notice_usd, NEW.reserved_usd + NEW.settled_usd + NEW.unknown_usd)
        ON CONFLICT (envelope_id, notice_usd) DO NOTHING;
    END IF;
    RETURN NEW;
END $$;
ALTER FUNCTION models.record_envelope_notice() OWNER TO zaum_models;
REVOKE ALL ON FUNCTION models.record_envelope_notice() FROM PUBLIC;
CREATE TRIGGER envelope_notice AFTER INSERT OR UPDATE OF
    notice_usd, reserved_usd, settled_usd, unknown_usd ON models.envelopes
    FOR EACH ROW EXECUTE FUNCTION models.record_envelope_notice();
GRANT UPDATE (notice_usd) ON models.envelopes TO zaum_api;
GRANT SELECT ON models.envelope_notices TO zaum_api;
GRANT SELECT, INSERT ON models.envelope_notice_deliveries TO zaum_api;
INSERT INTO models.migrations(name) VALUES ('008_envelope_spend_notice');
COMMIT;
