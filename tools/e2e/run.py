"""One bounded Matrix → real inside → Zaum API → mock → Matrix turn.

Run as root on primary-host. Secrets and setup are in /etc/zaum/e2e-inside-turn.
All records remain. The temporary loopback support process always stops.
"""
import asyncio
import fcntl
import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
import uuid
from pathlib import Path

import httpx
import agent_context
from client.client import BeingClient
from inside.matrix import Matrix
from inside.run import model_client, memory_client
from inside.runtime import Inside
from tools.e2e.outside_api import acceptance as outside_identity_acceptance
from tools.e2e.common import BEING, INSIDE, PERSON, ROOT, REPO, ROUTE, sql, write_json, check_calls, check_reply, check_envelope, check_pointers, check_api_reads


async def turn(directory, fixture, support):
    room = fixture['room_id']
    inside_account = json.loads((ROOT / 'zaum-e2e-inside.json').read_text())
    person_account = json.loads((ROOT / 'zaum-e2e-person.json').read_text())
    api = json.loads(Path('/etc/zaum/api/config.json').read_text())
    matrix = Matrix(api['homeserver'], inside_account['access_token'], INSIDE)
    person = Matrix(api['homeserver'], person_account['access_token'], PERSON)
    key = (ROOT / 'inside-key').read_bytes()
    being = BeingClient(support, private_key_pem=key)
    (directory / 'matrix-token').write_text(inside_account['access_token'])
    cfg = json.loads((REPO / 'beings/e2e_inside/inside.json').read_text())
    if cfg['self_room']['room_id'] != room or cfg['matrix_id'] != INSIDE:
        raise ValueError('Installed test context configuration differs from the fixture')
    cfg.update(being_api=support, homeserver=api['homeserver'], zaum_api=api['origin'],
               repo_dir=str(REPO), installation_file=str(runtime_config.installation_path()),
               self_file=str(directory / 'self.json'))
    memory = memory_client(cfg, directory)
    model = model_client(cfg, directory)
    try:
        cfg['dialogue'] = await asyncio.to_thread(memory.dialogue)
        with httpx.Client(timeout=15) as client:
            response = client.get(api['origin'] + '/v1/beings',
                headers={'Authorization': 'Bearer ' + inside_account['access_token']})
            response.raise_for_status()
            registrations = response.json()
        if len(registrations) != 1 or registrations[0]['being'] != BEING:
            raise ValueError('Being registry did not return only the test inside')
        registration = registrations[0]
        if registration['inside'] != INSIDE or registration['room'] != cfg['dialogue']['room_id']:
            raise ValueError('Being registry differs from the live pair configuration')
        print('STEP being registry and pair registration agree', flush=True)
        from inside import notebook
        await matrix.verify_identity()
        notebook_room = await notebook.start(cfg, matrix)
        from inside.self_room import start as start_self_room
        await start_self_room(cfg, matrix)
        await start_self_room(cfg, matrix)  # Repeated startup must not invite again.
        grant = await asyncio.to_thread(memory.access, room)
        if grant != {"as": INSIDE, "room_id": room}:
            raise ValueError("Self room memory grant differs from the inside identity")
        print("STEP self room indexer joined; repeated startup and inside memory grant pass", flush=True)
        print('STEP identity and room isolation', flush=True)
        # A repeated run finds the parent already in the room of the child it birthed earlier.
        child_room = await asyncio.to_thread(sql, 'zaum_models',
            "SELECT result::jsonb->>'parent_room' FROM api.births WHERE being='e2e_child' AND result IS NOT NULL")
        for client in (matrix, person):
            await client.verify_identity()
            joined = set((await client._req('GET', '/joined_rooms'))['joined_rooms'])
            expected_rooms = {room, cfg['dialogue']['room_id'], notebook_room} if client is matrix else {room}
            if client is matrix and child_room:
                joined.discard(child_room)
            if joined != expected_rooms:
                raise ValueError('Test identity has rooms outside the fixture')
        if set(await matrix.joined_members(room)) != {INSIDE, PERSON, cfg["notebook"]["indexer"]}:
            raise ValueError('Unexpected fixture room membership')
        print('STEP mock pointers and installation funding', flush=True)
        check_pointers(await asyncio.to_thread(model.pointers))
        # This is a read, not a reservation or separate test envelope.
        with httpx.Client(timeout=15) as client:
            response = client.get(api['origin'] + '/v1/funding',
                                  headers={'Authorization': 'Bearer ' + inside_account['access_token']})
            if response.status_code != 200:
                raise RuntimeError(f'Funding preflight failed: HTTP {response.status_code}')
            check_envelope(response.json())
        pair_room = cfg['dialogue']['room_id']
        from tools.e2e.pair_dialogue import call as pair_call
        baseline = (await matrix.sync(None))['next_batch']
        person_cursor = (await person.sync(None))['next_batch']
        cfg['initial_matrix_cursor'] = baseline
        write_json(directory / 'inside.json', cfg)
        agent_context.SelfDescription(Path(cfg['self_file']), BEING, 'inside').initialize('')
        side = Inside(cfg, matrix, being, model, directory / 'state.json', memory)
        nonce = directory.name
        print('STEP outside sends pair-room wake through Zaum API', flush=True)
        from tools.e2e.birth import existing_request
        birth_request = await asyncio.to_thread(existing_request, api['origin'], inside_account['access_token'])
        action = {'method': 'POST', 'path': '/v1/dialogue', 'body': {
            'transaction_id': nonce, 'body': json.dumps({'acceptance': nonce, 'birth_request': birth_request})}}
        receipt = await asyncio.to_thread(pair_call, REPO, api['origin'], action)
        if await asyncio.to_thread(pair_call, REPO, api['origin'], action) != receipt:
            raise ValueError('Outside send retry returned another event')
        message = receipt['event_id']
        room = pair_room
        print('STEP wait for real indexer pair-room embedding', flush=True)
        deadline = time.monotonic() + 60
        def literal(value):
            return "'" + value.replace("'", "''") + "'"
        while sql('zaum_memory', 'SELECT count(*) FROM memory.chunks WHERE room_id=' + literal(room) +
                   ' AND event_id=' + literal(message)) == '0':
            if time.monotonic() >= deadline:
                raise TimeoutError('Indexer did not embed the pair-room wake within 60 seconds')
            await asyncio.sleep(.5)
        while True:
            sync = await matrix.sync(baseline, 1000)
            events = sync.get('rooms', {}).get('join', {}).get(room, {}).get('timeline', {}).get('events', [])
            if any(event['event_id'] == message for event in events):
                await side.queue_matrix(sync, baseline)
                break
            baseline = sync['next_batch']
        work = await asyncio.to_thread(side.being.claim, side.owner, 0)
        if work is None or len(work['events']) != 1 or work['events'][0].get('event_id') != message:
            raise ValueError('Claimed work is not exactly this run’s Matrix message; inspect retained queue')
        print(f"STEP inside turn work:{work['id']}", flush=True)
        outcome, record = await side.turn(work)
        await asyncio.to_thread(side.being.finish_work, work['id'], side.owner, outcome,
                                record['note'], record['error'], 0)
        if outcome != 'ended':
            raise RuntimeError(f"Inside work {work['id']}: {outcome}: {record['error']}")
        saved = await asyncio.to_thread(being.read_work, work['id'])
        offered = [tool['function']['name'] for step in saved['steps']
                   for tool in step.get('model', {}).get('context', {}).get('tools', [])]
        if not offered or {'read_repo', 'read_matrix', 'search_matrix', 'read_summary'}.intersection(offered):
            raise ValueError('Inside tool catalog offers a retired read tool or was not recorded')
        print('STEP inside retired read tools absent PASS', flush=True)
        contexts = [step['model']['context'] for step in saved['steps']
                    if 'context' in step.get('model', {})]
        if not contexts:
            raise ValueError('Turn did not save its context')
        for context in contexts:
            windows = context['situation']['conversations']
            if windows[-1]['room_id'] != room or not windows[-1]['waking']:
                raise ValueError('Waking pair conversation is not the last context block')
            wake = next((m for m in windows[-1]['recent'] if m['event_id'] == message), None)
            if wake is None or not wake.get('waking') or type(wake['ts']) is not int:
                raise ValueError('Wake message or its timestamp/marker is missing')
            others = [w for w in windows if not w.get('waking')]
            keys = [(w.get('last_activity_ts') is not None, w.get('last_activity_ts') or 0, w['scope']) for w in others]
            if keys != sorted(keys):
                raise ValueError('Background conversation blocks are not oldest activity first')
        print('STEP saved conversation blocks and wake markers PASS', flush=True)
        sends = [step['tool'] for step in saved['steps']
                 if step.get('tool', {}).get('name') == 'send_matrix']
        if len(sends) != 1 or any('delivery' in step for step in saved['steps']):
            raise ValueError('Expected one explicit send_matrix and no implicit delivery')
        arguments = json.loads(sends[0]['arguments'])
        if arguments['room_id'] != room or arguments['reply_to'] != message:
            raise ValueError('Explicit answer does not target this pair-room wake')
        print('STEP outside receives inside reply through pair stream', flush=True)
        from urllib.parse import urlencode
        received = await asyncio.to_thread(pair_call, REPO, api['origin'], {'method': 'GET',
            'path': '/v1/dialogue/events?' + urlencode({'after': message, 'wait_s': 0})})
        if len(received['events']) != 1:
            raise ValueError('Outside stream did not return exactly the inside reply')
        reply_id = received['events'][0]['event_id']
        if sends[0]['result'] != f'Sent in {room} as {reply_id}.':
            raise ValueError('Pair-stream event differs from the saved send_matrix receipt')
        check_reply(received['events'][0], room_id=room, message_id=message)
        pair_evidence = {'room': room, 'outside_event': message, 'inside_event': reply_id}
        print('STEP exact memory modes through the Zaum API broker', flush=True)
        exact = await asyncio.to_thread(memory.remember,
            {'mode': 'span', 'count': 1, 'scope': {'room_id': pair_room}, 'event_id': message},
            operation=nonce + ':exact-memory')
        if exact['found'][0]['event_id'] != message or exact['rooms'] != {pair_room: None}:
            raise ValueError('Exact memory mode did not return its own wake event')
        literal = await asyncio.to_thread(memory.remember,
            {'mode': 'literal', 'count': 100, 'scope': {'room_id': pair_room}, 'query': nonce},
            operation=nonce + ':literal-memory')
        if message not in [item['event_id'] for item in literal['matches']]:
            raise ValueError('Literal memory mode did not find the wake text')
        print('STEP exact event and literal memory reads PASS', flush=True)
        print('STEP attributed zero-cost ledger', flush=True)
        calls = json.loads(sql('zaum_models', f"SELECT coalesce(json_agg(c),'[]') FROM "
            f"(SELECT id,being,side,route,ok,cost_usd,work_ref FROM models.calls "
            f"WHERE being='{BEING}' AND work_ref='work:{int(work['id'])}' ORDER BY id) c"))
        check_calls(calls)
        tool_steps = [step['tool'] for step in saved['steps'] if 'tool' in step]
        if [step['name'] for step in tool_steps] != ['search_memory', 'birth_being', 'send_matrix']:
            raise ValueError('Expected search_memory, birth_being and send_matrix from the inside')
        tool_messages = [message for message in saved['messages'] if message['role'] == 'tool']
        if len(tool_messages) != 3 or any(m.get('status') != 'ok' for m in tool_messages):
            raise ValueError('Brokered tool did not return a successful result to the inside')
        search_result = json.loads(tool_messages[0]['content'])
        found = search_result['found']
        if not found or search_result['scope'] != {'room_id': pair_room} or any(
                row['room_id'] != pair_room for row in found):
            raise ValueError('search_memory did not find a pair-room message')
        ids = [row['event_id'] for row in found]
        if len(ids) != len(set(ids)):
            raise ValueError('Pair-room search returned duplicate short fixture events')
        for row in found:
            original = await matrix.event(pair_room, row['event_id'])
            if original['sender'] != row['sender'] or row['text'] not in original['body']:
                raise ValueError('Search result differs from its Matrix record')
        pair_evidence['memory_events'] = ids
        pair_evidence['indexed_wake'] = message
        from client.client import memory_operation_id
        operation = memory_operation_id('inside-tool', work['id'], 'e2e-search-memory')
        embedding = json.loads(sql('zaum_memory', f"SELECT row_to_json(o) FROM "
            f"(SELECT admission_id,state FROM memory.embedding_operations WHERE operation='{operation}') o"))
        admissions = json.loads(sql('zaum_models', f"SELECT coalesce(json_agg(t),'[]') FROM "
            f"(SELECT id,being,side,kind,work_ref,state,envelope_id,reservation_id,settle_outcome,settle_usd "
            f"FROM models.tool_admissions WHERE id={int(embedding['admission_id'])}) t"))
        from tools.e2e.common import check_tool
        check_tool(embedding, admissions, f"work:{work['id']}")
        from tools.e2e.birth import acceptance as birth_acceptance
        birth_evidence = await asyncio.to_thread(birth_acceptance, api['origin'],
            inside_account['access_token'], room, json.loads(tool_steps[1]['arguments']),
            json.loads(tool_messages[1]['content']))
        from tools.e2e.child import acceptance as child_acceptance
        child_evidence = await child_acceptance(matrix, birth_evidence, nonce)
        from tools.e2e.notebook import acceptance as notebook_acceptance
        notebook_evidence = await notebook_acceptance(side, being, matrix, saved, api, nonce)
        return {'status': 'PASS', 'child': child_evidence, 'notebook': notebook_evidence, 'birth': birth_evidence, 'being_registration': registration, 'pair_dialogue': pair_evidence, 'run': nonce, 'room': room, 'message': message,
                'tool_admissions': admissions, 'reply': reply_id, 'work_ref': f"work:{work['id']}", 'calls': calls + notebook_evidence['calls']}
    finally:
        await matrix.http.aclose()
        await person.http.aclose()
        being._http.close()
        memory.close()
        model.close()


def main():
    if os.geteuid() != 0:
        raise SystemExit('Run as root on primary-host')
    os.umask(0o077)
    lock = open(ROOT / 'run.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fixture = json.loads((ROOT / 'fixture.json').read_text())
    runs = Path('/var/lib/zaum/e2e-inside-turn')
    runs.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory = runs / str(uuid.uuid4())
    directory.mkdir(mode=0o700)
    started_at = datetime.now(timezone.utc).isoformat()
    print('STEP test outside SPIRE issuance and Zaum API authentication', flush=True)
    outside_identity = outside_identity_acceptance(REPO, Path('/var/lib/zaum/spire'),
        json.loads(Path('/etc/zaum/api/config.json').read_text())['origin'])
    owned_before = int(sql('zaum_models', 'SELECT coalesce(max(id),0) FROM models.owned_calls'))
    print('STEP start temporary dependencies', flush=True)
    process = None
    with tempfile.TemporaryDirectory(prefix='zaum-e2e-support-') as temporary:
        support = Path(temporary)
        identity = pwd.getpwnam(BEING + '_api')
        shutil.copyfile(ROOT / 'keys.json', support / 'keys.json')
        for path in [support, *support.rglob('*')]:
            os.chown(path, identity.pw_uid, identity.pw_gid)
            path.chmod(0o700 if path.is_dir() else 0o600)
        env = {'BEING': BEING, 'BEING_KEYS': str(support / 'keys.json'),
               'BEING_DSN': 'postgresql://e2e_inside_api@/e2e_inside?host=/var/run/postgresql'}
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
        log = open(directory / 'support.log', 'w')
        try:
            process = subprocess.Popen([sys.executable, '-m', 'uvicorn',
                'tools.e2e.support:app', '--fd', str(listener.fileno()),
                '--no-access-log', '--no-proxy-headers'], cwd=REPO, stdout=log, stderr=log,
                env={'PATH': '/usr/bin:/bin', 'HOME': identity.pw_dir, **env}, user=identity.pw_uid, group=identity.pw_gid,
                extra_groups=[], pass_fds=(listener.fileno(),))
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError('Support process failed; inspect ' + str(directory / 'support.log'))
                try:
                    response = httpx.get(origin + '/not-a-route', timeout=.5)
                    if response.status_code == 404:
                        break
                except httpx.ConnectError:
                    pass  # Bounded startup readiness, not a failed operation retry.
                time.sleep(.1)
            else:
                raise TimeoutError('Support process not ready within 10 seconds')
            evidence = asyncio.run(asyncio.wait_for(turn(directory, fixture, origin), 180))
            print('STEP installation envelope settlement', flush=True)
            owned = json.loads(sql('zaum_models', f"SELECT coalesce(json_agg(c),'[]') FROM "
                f"(SELECT o.id,o.envelope_id,o.finished_at,o.route FROM models.owned_calls o "
                f"JOIN models.allowances a ON a.id=o.allowance_id WHERE a.being='{BEING}' "
                f"AND a.side='inside' AND o.id>{owned_before} ORDER BY o.id) c"))
            if len(owned) != len(evidence['calls']) or any(
                    not c['envelope_id'] or not c['finished_at'] or c['route'] != ROUTE for c in owned):
                raise ValueError('Test calls lack finished installation-envelope metering')
            print('STEP Zaum API context and memory ingress evidence', flush=True)
            logs = subprocess.run(['docker', 'logs', '--since', started_at, 'zaum-api'],
                                  check=True, capture_output=True, text=True)
            evidence['api_reads'] = check_api_reads(logs.stdout + logs.stderr, evidence['work_ref'])
            evidence['metering'] = owned
            evidence.update(outside_identity)
            print('STEP shared status reader last-turn evidence (no HTTP)', flush=True)
            status_config = json.loads(Path('/etc/zaum/api/config.json').read_text())
            api_identity = pwd.getpwnam('zaum_api')
            status = subprocess.run([sys.executable, '-m', 'tools.e2e.status'], cwd=REPO,
                input=json.dumps({'models_dsn': status_config['models_dsn'], 'pool_size': status_config['pool_size'],
                    'status': status_config['status'],
                    'work_ref': f"work:{evidence['notebook']['later_work']}"}), text=True, capture_output=True,
                user=api_identity.pw_uid, group=api_identity.pw_gid, extra_groups=[], timeout=60)
            if status.returncode:
                raise RuntimeError('Shared status acceptance failed: ' + status.stderr)
            evidence['status_reader'] = json.loads(status.stdout)
            write_json(directory / 'result.json', evidence)
            print(json.dumps(evidence, indent=2), flush=True)
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            listener.close()
            log.close()


if __name__ == '__main__':
    main()
