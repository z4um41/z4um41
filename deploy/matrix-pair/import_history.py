"""Import a frozen, backed-up Prime dialogue. Run from the reviewed export as root.

The caller stops both runtimes before this operation and leaves them stopped
until the reviewed transport cutover. This script never starts or stops them.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from api.pair_import import content, fingerprint
import httpx


def command(args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, **kwargs).stdout


def sql(database, statement):
    return command(['sudo', '-u', 'postgres', 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-d', database],
                   input=statement.encode()).decode().strip()


def save(path, value):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as file:
        os.chmod(temporary, 0o600)
        json.dump(value, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


async def import_rows(http, origin, pair, as_token, inside_token, rows, mapping, persist):
    async def matrix(method, path, side, body=None):
        response = await http.request(method, origin.rstrip('/') + '/_matrix/client/v3' + path,
            headers={'Authorization': 'Bearer ' + (inside_token if side == 'inside' else as_token)},
            params={} if side == 'inside' else {'user_id': pair['outside']}, json=body)
        if response.status_code != 200:
            raise RuntimeError(f'Import Matrix {method}: HTTP {response.status_code}')
        return response.json()
    path = '/rooms/' + quote(pair['room'], safe='')
    members = await matrix('GET', path + '/joined_members', 'inside')
    if set(members['joined']) != {pair['inside'], pair['outside'], pair['indexer']}:
        raise ValueError('Pair membership differs')
    for row in rows:
        old = '$dialogue-' + str(row['id'])
        expected = content(row, 'prime', pair['room'], mapping)
        # Retry the same transaction even when the previous process lost the receipt.
        event = (await matrix('PUT', path + '/send/m.room.message/zaum-import-prime-' + str(row['id']),
                              row['speaker'], expected))['event_id']
        actual = await matrix('GET', path + '/event/' + quote(event, safe=''), 'inside')
        if actual['content'] != expected or actual['sender'] != pair[row['speaker']]:
            raise ValueError('Existing import receipt differs from the frozen source')
        if old in mapping and mapping[old] != event:
            raise ValueError('Existing old-to-new mapping differs')
        mapping[old] = event
        persist(mapping)
    # A Matrix state event is the authoritative ID-only import manifest. Runtimes
    # skip precisely these historical events during sync, without advancing past
    # unrelated messages that arrived in other rooms while they were stopped.
    await matrix('PUT', path + '/state/zaum.history_import/prime', 'outside',
                 {'being': 'prime', 'events': mapping})
    return mapping


def migrate_summaries(root, room, mapping):
    old_scope = 'matrix:room:!dialogue:prime.zaum'
    new_scope = 'matrix:room:' + room
    def literal(value):
        return "'" + value.replace("'", "''") + "'"
    summaries = json.loads(sql('prime', "SELECT coalesce(json_agg(s ORDER BY level,id),'[]') "
        "FROM being.summaries s WHERE scope=" + literal(old_scope)))
    outside = []
    summary_ids = {}
    for item in summaries:
        if item['side'] == 'outside':
            copied = {**item, 'scope': new_scope}
            if item['level'] == 0:
                copied['covers'] = [mapping[key] for key in item['covers']]
            outside.append(copied)
            continue
        covers = [mapping[key] if item['level'] == 0 else summary_ids[str(key)] for key in item['covers']]
        payload = {**item, 'scope': new_scope, 'covers': covers}
        source = literal(json.dumps(payload)) + '::jsonb'
        # New derived rows preserve append-only legacy records and summary hierarchy.
        row = json.loads(sql('prime', "WITH source AS (SELECT * FROM jsonb_populate_record(NULL::being.summaries," + source + ")) "
            "INSERT INTO being.summaries(side,scope,level,covers,text,route,call_id,created_at) "
            "SELECT side,scope,level,covers,text,route,call_id,created_at FROM source ON CONFLICT DO NOTHING "
            "RETURNING row_to_json(summaries)") or 'null')
        if row is None:
            row = json.loads(sql('prime', "SELECT row_to_json(s) FROM being.summaries s WHERE side='inside' AND scope=" +
                literal(new_scope) + " AND level=" + str(item['level']) + " AND covers=" + literal(json.dumps(covers)) + '::jsonb'))
        if any(row[key] != payload[key] for key in ('side', 'scope', 'level', 'covers', 'text', 'route', 'call_id')):
            raise ValueError('Existing migrated summary differs')
        summary_ids[str(item['id'])] = str(row['id'])
    save(root / 'outside-summaries.json', outside)
    save(root / 'inside-summary-mapping.json', summary_ids)


def migrate_memory(root, pair, mapping, rows, chunk_chars):
    """Move existing embeddings in place: audit chunk IDs and vectors do not change."""
    from apis.memory.app import pieces, own_dialogue_event_id, own_dialogue_scope
    expected = []
    for row in rows:
        event = content(row, 'prime', pair['room'], mapping)
        parts = pieces(row['body'], chunk_chars) if row['body'].strip() else []
        for number, text in enumerate(parts):
            expected.append({'old': own_dialogue_event_id('prime', '$dialogue-' + str(row['id'])),
                'new': mapping['$dialogue-' + str(row['id'])], 'chunk_no': number,
                'of_chunks': len(parts), 'text': text, 'sender': pair[row['speaker']],
                'reply_to': (event.get('m.relates_to', {}).get('m.in_reply_to') or {}).get('event_id')})
    def literal(value):
        return "'" + value.replace("'", "''") + "'"
    # Refuse collisions/content changes instead of throwing away either copy.
    # The indexer is stopped and Prime's legacy source is removed before restart.
    statement = """BEGIN;
        LOCK TABLE memory.chunks IN EXCLUSIVE MODE;
        CREATE TEMP TABLE move AS SELECT * FROM jsonb_to_recordset(%s::jsonb)
          AS x(old text,new text,chunk_no integer,of_chunks integer,text text,sender text,reply_to text);
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM memory.chunks c LEFT JOIN move m
            ON c.event_id=m.old AND c.chunk_no=m.chunk_no
            WHERE c.room_id=%s AND (m.old IS NULL OR c.text<>m.text OR c.of_chunks<>m.of_chunks))
          THEN RAISE EXCEPTION 'Legacy memory differs from frozen dialogue'; END IF;
          IF EXISTS (SELECT 1 FROM memory.chunks c JOIN move m
            ON c.event_id=m.new AND c.chunk_no=m.chunk_no
            WHERE c.room_id<>%s OR c.text<>m.text OR c.of_chunks<>m.of_chunks OR c.sender<>m.sender
              OR c.reply_to IS DISTINCT FROM m.reply_to)
          THEN RAISE EXCEPTION 'Imported memory differs from mapped dialogue'; END IF;
        END $$;
        UPDATE memory.chunks c SET room_id=%s,event_id=m.new,sender=m.sender,reply_to=m.reply_to
          FROM move m WHERE c.room_id=%s AND c.event_id=m.old AND c.chunk_no=m.chunk_no;
        COMMIT;
    """ % (literal(json.dumps(expected)), literal(own_dialogue_scope('prime')), literal(pair['room']),
           literal(pair['room']), literal(own_dialogue_scope('prime')))
    sql('zaum_memory', statement)
    save(root / 'memory-mapping.json', {'scope': pair['room'], 'events': mapping})


def backup_database(root, database):
    dump = root / (database + '.dump')
    receipt = root / (database + '-backup.json')
    if not dump.exists():
        partial = root / (database + '.dump.partial')
        partial.write_bytes(command(['sudo', '-u', 'postgres', 'pg_dump', '-Fc', database]))
        command(['pg_restore', '-l', str(partial)])
        partial.rename(dump)
        save(receipt, {'sha256': hashlib.sha256(dump.read_bytes()).hexdigest()})
    proof = json.loads(receipt.read_text())
    if hashlib.sha256(dump.read_bytes()).hexdigest() != proof['sha256']:
        raise ValueError('Backup checksum differs: ' + database)
    command(['pg_restore', '-l', str(dump)])
    return proof


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backup-directory', type=Path, required=True)
    parser.add_argument('--inside-token', type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Run as root')
    os.umask(0o077)
    for unit in ('prime-inside', 'zaum-prime-outside', 'prime-api', 'zaum-memory-api'):
        state = command(['systemctl', 'show', unit, '-p', 'ActiveState', '--value']).decode().strip()
        if state not in ('inactive', 'failed'):
            raise ValueError(unit + ' must be stopped before import')
    if sql('prime', "SELECT count(*) FROM being.work WHERE state IN ('running','retrying')") != '0':
        raise ValueError('Unfinished work must be resolved before import')
    if sql('prime', "SELECT count(*) FROM being.queue WHERE side='inside' AND work_id IS NULL") != '0':
        raise ValueError('Pending inside work must be drained before import')
    root = args.backup_directory
    if not root.exists():
        root.mkdir(mode=0o700)
    if root.stat().st_uid != 0 or root.stat().st_mode & 0o077:
        raise ValueError('Backup directory must be root-only')
    proof = backup_database(root, 'prime')
    backup_database(root, 'zaum_memory')
    current = json.loads(sql('prime', "SELECT coalesce(json_agg(d ORDER BY id),'[]') FROM being.dialogue d"))
    source = root / 'source.json'
    if source.exists():
        if json.loads(source.read_text()) != current:
            raise ValueError('Dialogue changed since the import snapshot')
    else:
        save(source, current)
    if any(row['speaker'] not in ('inside', 'outside') for row in current):
        raise ValueError('Dialogue contains a speaker with no pair member')
    config = json.loads(Path('/etc/zaum/api/config.json').read_text())
    pair = config['dialogue']['pairs']['prime']
    inside_token = args.inside_token.read_text().strip()
    as_token = Path('/etc/zaum/api/as-token').read_text().strip()
    target = {'pair': pair, 'homeserver': config['homeserver'],
              'inside_token_sha256': hashlib.sha256(inside_token.encode()).hexdigest(),
              'as_token_sha256': hashlib.sha256(as_token.encode()).hexdigest()}
    target_file = root / 'target.json'
    if target_file.exists():
        if json.loads(target_file.read_text()) != target:
            raise ValueError('Import target or transaction credentials changed; inspect before resuming')
    else:
        save(target_file, target)
    ledger = root / 'mapping.json'
    mapping = json.loads(ledger.read_text()) if ledger.exists() else {}
    async def run():
        async with httpx.AsyncClient(timeout=config['dialogue']['timeout_s'], trust_env=False) as http:
            await import_rows(http, config['homeserver'], pair,
                as_token, inside_token,
                current, mapping, lambda value: save(ledger, value))
    asyncio.run(run())
    installation = json.loads((Path(__file__).resolve().parents[2] / 'installation.json').read_text())
    if 'prime' in installation['memory']['dialogue_databases']:
        raise ValueError('Remove Prime legacy indexing source before cutover')
    migrate_memory(root, pair, mapping, current, installation['memory']['chunk_chars'])
    migrate_summaries(root, pair['room'], mapping)
    print(json.dumps({'imported': len(mapping), 'mapping': str(ledger), 'backup_sha256': proof['sha256']}))


if __name__ == '__main__':
    main()
