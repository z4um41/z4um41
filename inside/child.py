"""One ordinary inside, one immutable birth token, one OS process."""
import asyncio
import json
import logging
from pathlib import Path
import sys
from urllib.parse import quote

from client.zaum_being import ZaumBeingClient
from client.zaum_model import ZaumModelClient
from client.zaum_memory import ZaumMemoryClient
from inside.matrix import Matrix
from inside.remote_state import RemoteState
from inside.runtime import Inside


async def start(bootstrap):
    token = Path('/run/inside/matrix-token').read_text().strip()
    matrix = Matrix(bootstrap['homeserver'], token, bootstrap['matrix_id'])
    being = ZaumBeingClient(bootstrap['zaum_api'], matrix_token=token, timeout=bootstrap['timeout_s'])
    model = memory = None
    try:
        await matrix.verify_identity()
        profile = await asyncio.to_thread(being.configuration)
        cfg = profile['config']
        if cfg['being'] != bootstrap['being'] or cfg['matrix_id'] != matrix.user_id:
            raise ValueError('Provisioned configuration differs from this inside identity')
        # Only the inside uses its token, including joining its birth invitations.
        for room in (cfg['dialogue']['room_id'], cfg['self_room']['room_id']):
            await matrix._req('POST', '/join/'+quote(room,safe=''), json={})
        # This inside is now in its parent room, so the room's creator can hand it over and leave.
        await asyncio.to_thread(being.claim_birth_room)
        state = await asyncio.to_thread(RemoteState, being)
        if 'since' not in state.state:
            state.state['since'] = (await matrix.sync(None, timeout_ms=0))['next_batch']
            await asyncio.to_thread(state.flush)
        # Non-secret installation facts are served in the same authenticated profile.
        installation = Path('/tmp/installation.json')
        installation.write_text(json.dumps(profile['installation']))
        cfg['installation_file'] = str(installation)
        import runtime_config
        runtime_config.installation = lambda: profile['installation']
        being._http.timeout = __import__('httpx').Timeout(profile['runtime']['api_max_wait_s']+bootstrap['timeout_s'])
        model = ZaumModelClient(bootstrap['zaum_api'], matrix_token=token, timeout_s=profile['model_timeout_s'])
        memory = ZaumMemoryClient(bootstrap['zaum_api'], matrix_token=token, timeout_s=profile['model_timeout_s'])
        side = Inside(cfg,matrix,being,model,None,memory,state_store=state,runtime_settings=profile['runtime'])
        available = {tool['function']['name'] for tool in await side._available_tools([])}
        if not {'send_matrix'} <= available:
            raise PermissionError('Child startup requires current send_matrix grants')
        await side.run()
    finally:
        await matrix.http.aclose()
        being.close()
        if model is not None:
            model.close()
        if memory is not None:
            memory.close()
        # Never log out: this process reuses its birth token after a restart.


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    asyncio.run(start(json.loads(Path(sys.argv[1]).read_text())))
