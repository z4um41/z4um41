"""Import installed registrations, exactly, before the first management release."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def statement(config, actor):
    from api.dialogue import Settings
    if not actor.strip():
        raise ValueError('Import needs an explicit actor')
    pairs = Settings.model_validate(config['dialogue']).pairs
    if not pairs or {p.inside: b for b, p in pairs.items()} != config['insides']:
        raise ValueError('Every configured inside must have exactly its own pair registration')
    rows = [{'being': being, **pair.model_dump()} for being, pair in pairs.items()]
    def literal(value):
        return "'" + value.replace("'", "''") + "'"
    payload = literal(json.dumps(rows))
    return f"""BEGIN;
CREATE TEMP TABLE imported AS
SELECT * FROM jsonb_to_recordset({payload}::jsonb)
AS r(being text, inside text, outside text, room text, indexer text);
INSERT INTO api.beings (being,inside,outside,room,indexer,registered_by)
SELECT being,inside,outside,room,indexer,{literal(actor)} FROM imported
ON CONFLICT (being) DO NOTHING;
DO $$ BEGIN
IF EXISTS (SELECT 1 FROM imported i JOIN api.beings b USING (being)
 WHERE (i.inside,i.outside,i.room,i.indexer) IS DISTINCT FROM (b.inside,b.outside,b.room,b.indexer))
THEN RAISE EXCEPTION 'Installed registration differs from the recorded registration'; END IF;
END $$;
COMMIT;
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--actor', required=True)
    args = parser.parse_args()
    sql = statement(json.loads(args.config.read_text()), args.actor)
    subprocess.run(['sudo', '-u', 'postgres', 'psql', '-X', '-v', 'ON_ERROR_STOP=1',
                    '-d', 'zaum_models'], input=sql, text=True, check=True)
    print('Installed registrations imported; config and credentials not printed')


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    main()
