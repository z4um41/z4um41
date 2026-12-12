-- Back up prime, e2e_inside and zaum_models; apply with psql -X -v ON_ERROR_STOP=1.
-- Cross-database transactions: the deployment ledger is written last.
\connect prime
BEGIN;
GRANT SELECT ON being.tool_proposals, being.tool_grants TO zaum_api;
CREATE POLICY zaum_tools ON being.tool_proposals FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_tools ON being.tool_grants FOR SELECT TO zaum_api USING (true);
COMMIT;
\connect e2e_inside
BEGIN;
GRANT SELECT ON being.tool_proposals, being.tool_grants TO zaum_api;
CREATE POLICY zaum_tools ON being.tool_proposals FOR SELECT TO zaum_api USING (true);
CREATE POLICY zaum_tools ON being.tool_grants FOR SELECT TO zaum_api USING (true);
COMMIT;
\connect e2e_inside
BEGIN;
SET LOCAL ROLE e2e_inside_owner;
SELECT being.owner_grant('ЗАУМ',
    being.propose_tool('ЗАУМ', 'inside', 'search_memory', '19388cb213e7bb27066b5e390609770bd839c07c07ad54b2da656348d83db95f',
        'Zero-cost brokered tool acceptance turn, zaum-api task 2.3', NULL, true, 'zaum-api migration 003'),
    'e2e-broker-search-memory-003', 'zaum-api migration 003', 'reviewed migration',
    'Approved zaum-api and e2e-inside-turn; acceptance fixture only');
COMMIT;
\connect zaum_models
BEGIN;
INSERT INTO models.pointers (being,side,kind,route,fallbacks,set_by,reason)
SELECT being,side,kind,'mock-tools/openai/gpt-oss-120b',ARRAY[]::text[],
       'zaum-api migration 003','Brokered tool acceptance endpoint'
FROM (SELECT DISTINCT ON (kind) * FROM models.pointers
      WHERE being='e2e_inside' AND side='inside' AND kind IN ('chat','summary')
      ORDER BY kind,id DESC) current
WHERE route='mock/openai/gpt-oss-120b' AND fallbacks=ARRAY[]::text[];
INSERT INTO models.migrations (name) VALUES ('003_brokered_tools');
COMMIT;
