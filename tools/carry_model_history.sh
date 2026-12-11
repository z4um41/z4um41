#!/bin/bash
# Carry the model doctor's record from the twitterbot database into zaum_models (docs/BEINGS.md, "Models").
# Copies; the twitterbot database is not changed. The catalog keeps its schema name, model_catalog, and stays
# the model doctor's to maintain; the rest lands read-only in the schema `history`.
# Run on the database host as a user who can sudo to postgres:  tools/carry_model_history.sh
set -euo pipefail
DUMP=/var/lib/postgresql/pre-migration-2026-11-08/model-history-$(date -u +%Y%m%dT%H%M%SZ).dump
TABLES=(model_assignments model_fallbacks model_proposals model_trials model_selection_history
        model_selection_summary agent_model_preferences model_pricing ai_models model_picker_bios
        llm_calls spend_snapshots)
# pg_dump ignores -n when -t is given, so the catalog schema is dumped on its own.
CATALOG=${DUMP%.dump}-catalog.dump
args=()
for t in "${TABLES[@]}"; do args+=(-t "public.$t"); done
sudo -u postgres pg_dump -Fc -d twitterbot "${args[@]}" -f "$DUMP"
sudo -u postgres pg_dump -Fc -d twitterbot -n model_catalog -f "$CATALOG"
sudo -u postgres sha256sum "$DUMP" "$CATALOG"
echo "entries: $(sudo -u postgres pg_restore -l "$DUMP" | grep -vc '^;')"
# The history is a read-only record: the old program's foreign keys are left out, since some point at
# twitterbot tables not carried here (agent_bios). Every row and column is carried, and counted below.
LIST=$(sudo -u postgres mktemp); sudo -u postgres pg_restore -l "$DUMP" | grep -v ' FK CONSTRAINT ' | sudo -u postgres tee "$LIST" >/dev/null
echo "foreign keys left out: $(sudo -u postgres pg_restore -l "$DUMP" | grep -c ' FK CONSTRAINT ')"
sudo -u postgres pg_restore --no-owner --no-privileges --role=zaum_models --exit-on-error --single-transaction \
    -L "$LIST" -d zaum_models "$DUMP"
sudo -u postgres rm -f "$LIST"
sudo -u postgres pg_restore --no-owner --no-privileges --role=zaum_models --exit-on-error --single-transaction \
    -d zaum_models "$CATALOG"
sudo -u postgres psql -v ON_ERROR_STOP=1 -q -d zaum_models <<SQL
SET ROLE zaum_models;
CREATE SCHEMA history;
$(for t in "${TABLES[@]}"; do echo "ALTER TABLE public.$t SET SCHEMA history;"; done)
GRANT USAGE ON SCHEMA model_catalog, history TO zaum_model_api;
GRANT SELECT ON ALL TABLES IN SCHEMA model_catalog, history TO zaum_model_api;
SQL
for t in "${TABLES[@]}"; do
    a=$(sudo -u postgres psql -At -d twitterbot -c "SELECT count(*) FROM public.$t")
    b=$(sudo -u postgres psql -At -d zaum_models -c "SELECT count(*) FROM history.$t")
    [ "$a" = "$b" ] || { echo "MISMATCH $t: twitterbot $a, zaum_models $b"; exit 1; }
    echo "$t $a rows"
done
for t in catalog_models catalog_pricing catalog_routes catalog_runs catalog_sources provider_accounts; do
    a=$(sudo -u postgres psql -At -d twitterbot -c "SELECT count(*) FROM model_catalog.$t")
    b=$(sudo -u postgres psql -At -d zaum_models -c "SELECT count(*) FROM model_catalog.$t")
    [ "$a" = "$b" ] || { echo "MISMATCH model_catalog.$t: $a vs $b"; exit 1; }
    echo "model_catalog.$t $a rows"
done
echo "carried"
