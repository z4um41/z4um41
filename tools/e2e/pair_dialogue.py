"""Positive pair-route proof. Only the dedicated outside subprocess obtains its SVID."""
import asyncio
import json
from pathlib import Path
import pwd
import subprocess
import sys
from urllib.request import Request, build_opener, ProxyHandler

from tools.e2e.outside_api import NoRedirect
from tools.e2e.outside_identity import fetch


def outside(root, settings, origin, action):
    token, _ = fetch(root, settings)
    if action['method'] not in ('GET', 'POST') or not action['path'].startswith('/v1/dialogue'):
        raise ValueError('Pair acceptance only calls dialogue routes')
    data = json.dumps(action['body']).encode() if 'body' in action else None
    request = Request(origin + action['path'], method=action['method'], data=data,
        headers={'Authorization': 'SPIFFE ' + token, 'Content-Type': 'application/json'})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=40) as response:
        print(json.dumps(json.load(response)), flush=True)


def call(repo, origin, action):
    settings_path = repo / 'deploy/spire/settings.json'
    settings = json.loads(settings_path.read_text())
    user = pwd.getpwnam(settings['workloads']['e2e_inside']['user'])
    result = subprocess.run(['/usr/bin/python3', '-m', 'tools.e2e.pair_dialogue',
        '/var/lib/zaum/spire', str(settings_path), origin], cwd=repo,
        input=json.dumps(action), text=True, capture_output=True, timeout=45,
        user=user.pw_uid, group=user.pw_gid, extra_groups=[])
    if result.returncode:
        raise RuntimeError('Pair outside acceptance failed: ' + result.stderr.strip())
    return json.loads(result.stdout)


async def acceptance(repo, config, matrix, nonce):
    pair = config['dialogue']['pairs']['e2e_inside']
    if matrix.user_id != pair['inside']:
        raise ValueError('Pair test inside identity differs')
    async def invoke(action):
        return await asyncio.to_thread(call, repo, config['origin'], action)
    action = {'method': 'POST', 'path': '/v1/dialogue', 'body': {
        'transaction_id': nonce + '-pair', 'body': 'Pair transport acceptance ' + nonce}}
    first = await invoke(action)
    if await invoke(action) != first:
        raise ValueError('Pair send was not idempotent')
    from urllib.parse import quote, urlencode
    event = await matrix._req('GET', '/rooms/' + quote(pair['room'], safe='') + '/event/' + quote(first['event_id'], safe=''))
    if event['sender'] != pair['outside'] or event['content']['body'] != action['body']['body']:
        raise ValueError('Pair send used a different sender or body')
    # Transport markers precede the model turn's sync baseline. They do not wake it.
    anchor = await matrix.send(pair['room'], 'Pair resume anchor ' + nonce, nonce + '-pair-anchor')
    reply = await matrix.send(pair['room'], 'Pair resume proof ' + nonce, nonce + '-pair-proof')
    result = await invoke({'method': 'GET', 'path': '/v1/dialogue/events?' + urlencode({'after': anchor, 'wait_s': 0})})
    if [e['event_id'] for e in result['events']] != [reply] or result['next_event_id'] != reply:
        raise ValueError('Pair stream did not resume exactly after the anchor')
    empty = await invoke({'method': 'GET', 'path': '/v1/dialogue/events?' + urlencode({'after': reply, 'wait_s': 0})})
    if empty != {'events': [], 'next_event_id': reply}:
        raise ValueError('Pair stream repeated a delivered event')
    return {'room': pair['room'], 'outside_event': first['event_id'], 'anchor': anchor, 'inside_event': reply}


if __name__ == '__main__':
    outside(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), sys.argv[3], json.load(sys.stdin))
