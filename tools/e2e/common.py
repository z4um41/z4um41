"""Fixed identities and evidence checks for the installation acceptance test."""
import json
import subprocess
from pathlib import Path

BEING = 'e2e_inside'
INSIDE = '@zaum-e2e-inside:zaum.ai'
PERSON = '@zaum-e2e-person:zaum.ai'
ROUTE = 'mock-tools/openai/gpt-oss-120b'
ROOT = Path('/etc/zaum/e2e-inside-turn')
REPO = Path(__file__).resolve().parents[2]


def sql(database, statement):
    result = subprocess.run(['sudo', '-u', 'postgres', 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1',
                             '-d', database], input=statement, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f'Postgres {database}: {result.stderr.strip()}')
    return result.stdout.strip()


def write_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


def check_calls(calls):
    if not calls:
        raise ValueError('No model calls attributed to the test work')
    for call in calls:
        if call['being'] != BEING or call['side'] != 'inside' or call['route'] != ROUTE:
            raise ValueError('Model call identity or route differs from test configuration')
        if not call['ok'] or call['cost_usd'] is None or float(call['cost_usd']) != 0:
            raise ValueError('Model call failed or was not zero cost')


def check_reply(event, *, room_id, message_id):
    if event['sender'] != INSIDE or event['room_id'] != room_id:
        raise ValueError('Reply identity or room differs from the test')
    content = event['content']
    if content.get('m.relates_to', {}).get('m.in_reply_to', {}).get('event_id') != message_id:
        raise ValueError('Reply does not answer this run’s message')
    if not content.get('body', '').startswith('[mock inference:'):
        raise ValueError('Reply was not produced by the mock chat host')


def check_envelope(document):
    envelope = document['envelope']
    if envelope is None or envelope['state'] != 'open' or envelope['ended']:
        raise ValueError('Installation funding envelope is absent, stopped or expired')
    if envelope['left_attempts'] < 1:
        raise ValueError('Installation funding envelope has no attempts left')


def check_pointers(pointers):
    if pointers['being'] != BEING:
        raise ValueError('Model pointers belong to another being')
    for pointer in (pointers['pointers']['inside'], pointers['analyses']['inside']['summary']):
        if pointer['route'] != ROUTE or pointer['fallbacks']:
            raise ValueError('Test model pointer is not exclusively mock')


def check_api_reads(logs, work_ref):
    matched = {}
    for line in logs.splitlines():
        if not line.startswith('zaum.api '):
            continue
        record = json.loads(line[len('zaum.api '):])
        if record.get('actor') == INSIDE and record.get('work_ref') == work_ref and record.get('status') == 200:
            if record['event'] in ('context-completed', 'memory-search-completed', 'tool-call-completed'):
                matched[record['event']] = record
    if set(matched) != {'context-completed', 'memory-search-completed', 'tool-call-completed'}:
        raise ValueError('Missing Zaum API context, memory or tool evidence for this inside work')
    return matched


def check_tool(embedding, admissions, work_ref):
    if embedding['state'] != 'finished' or len(admissions) != 1:
        raise ValueError('Brokered tool has no finished embedding operation')
    call = admissions[0]
    if (call['being'], call['side'], call['kind'], call['work_ref'], call['state'], call['settle_outcome']) != (
            BEING, 'inside', 'embedding', work_ref, 'finished', 'known'):
        raise ValueError('Brokered tool attribution or settlement differs from this turn')
    # Local embeddings are unpriced: no USD reservation, known completion, no charge.
    if not call['envelope_id'] or call['reservation_id'] is not None or call['settle_usd'] is not None:
        raise ValueError('Brokered tool lacks zero-cost installation-envelope metering')
