"""Call the HTTP routes' shared reader locally, under the API's peer-authenticated DB identity."""
from api.beings import Registry
import asyncio
import json
import sys

import asyncpg
from api.reads import Reads
from api.status import Settings, read
from tools.e2e.common import BEING


def check(document, work_ref):
    turns = document.beings[BEING].turns
    if turns.error or turns.value.last_turn is None:
        raise ValueError('Status cannot read the acceptance inside last turn')
    last = turns.value.last_turn
    if f'work:{last.work_id}' != work_ref or last.outcome != 'ended' or last.error is not None:
        raise ValueError('Status last turn does not match this successful acceptance work')
    return {'being': BEING, 'work_ref': work_ref, 'turn_id': last.id,
            'ended_at': last.ended_at.isoformat(), 'outcome': last.outcome}


async def run(config):
    async with asyncpg.create_pool(config['models_dsn'], min_size=1, max_size=config['pool_size']) as pool:
        reads = Reads(config['models_dsn'], pool, config['pool_size'])
        try:
            document = await read(reads, pool, (await Registry(pool).identities()).values(), Settings.model_validate(config['status']))
            return check(document, config['work_ref'])
        finally:
            await reads.close()


if __name__ == '__main__':
    print(json.dumps(asyncio.run(run(json.load(sys.stdin)))))
