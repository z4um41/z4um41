-- The inside's own read of its store: read-only, everything but the private archive, which the inside reaches
-- only through its reported search (docs/BEINGS.md, "The internal dialogue").
-- Applied as postgres (it creates a role), in one transaction.


SET ROLE prime;
INSERT INTO being.migrations (name) VALUES ('003_reader');

GRANT USAGE ON SCHEMA being TO prime_reader;
GRANT SELECT ON being.sessions, being.dialogue, being.migrations TO prime_reader;
ALTER POLICY read_all ON being.dialogue TO prime, prime_outside, prime_reader;
-- being.archive: nothing granted to prime_reader.
