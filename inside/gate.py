"""Inside-owned Matrix gate and deterministic wake rules."""
import copy
import hashlib
import json
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from typing import Literal
from inside import notebook
from inside.matrix import MatrixError


class Rule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    room_id: str | None = None
    sender: str | None = None
    admit: StrictBool


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(min_length=1)
    rules: list[Rule]
    otherwise: StrictBool
    instruction: str
    max_tokens: int = Field(gt=0, strict=True)


INITIAL = {'model': 'none', 'rules': [], 'otherwise': True, 'instruction': '', 'max_tokens': 256}
TYPE = 'zaum.inside_gate'
SCOPE_TYPE = 'zaum.gate_observed'
TOOL = {'type': 'function', 'function': {
    'name': 'update_gate',
    'description': 'Replace your wake gate. Rules match room_id and sender, first match wins; otherwise applies when none match. model=none uses rules; another model route evaluates instruction and the message. Held messages remain history without starting a turn.',
    'parameters': Settings.model_json_schema()}}


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()


def evaluate(settings, message):
    settings = Settings.model_validate(settings)
    for rule in settings.rules:
        if ((rule.room_id is None or rule.room_id == message['room_id'])
                and (rule.sender is None or rule.sender == message['sender'])):
            return {'admit': rule.admit}
    return {'admit': settings.otherwise}


async def read(cfg, matrix, *, initialize=False):
    room = await notebook.room(cfg, matrix)
    path = '/rooms/' + quote(room, safe='') + '/state/' + TYPE + '/' + quote(matrix.user_id, safe='')
    try:
        state = await matrix._req('GET', path)
    except MatrixError as error:
        if error.status != 404 or not initialize:
            raise
        state = {'revision': 'birth', 'settings': copy.deepcopy(INITIAL)}
        await matrix._req('PUT', path, json=state)
    if set(state) != {'revision', 'settings'} or not isinstance(state['revision'], str) or not state['revision']:
        raise ValueError('Invalid gate state')
    Settings.model_validate(state['settings'])
    return state


async def update(cfg, matrix, settings, transaction):
    settings = Settings.model_validate(settings).model_dump()
    if not transaction:
        raise ValueError('Gate update needs a durable tool transaction')
    room = await notebook.room(cfg, matrix)
    path = '/rooms/' + quote(room, safe='') + '/state/' + TYPE + '/' + quote(matrix.user_id, safe='')
    current = await read(cfg, matrix)
    if current['revision'] == transaction:
        if current['settings'] != settings:
            raise ValueError('Gate transaction reused with different settings')
        return current
    value = {'revision': transaction, 'settings': settings}
    await matrix._req('PUT', path, json=value)
    return value


async def remember(cfg, matrix, event):
    """One durable scope marker, not another copy of the message."""
    room = await notebook.room(cfg, matrix)
    scope = {'room_id': event['room_id'], 'thread': event.get('thread')}
    path = '/rooms/' + quote(room, safe='') + '/state/' + SCOPE_TYPE + '/' + key(json.dumps(scope, sort_keys=True))
    await matrix._req('PUT', path, json=scope)


async def scopes(cfg, matrix):
    room = await notebook.room(cfg, matrix)
    state = await matrix._req('GET', '/rooms/' + quote(room, safe='') + '/state')
    return [(e['content']['room_id'], e['content'].get('thread')) for e in state
            if e['type'] == SCOPE_TYPE and e['sender'] == matrix.user_id]


async def admit(side, event):
    state = await read(side.cfg, side.matrix)
    # Event identity, not gate revision: a retry recovers its first durable decision.
    operation = 'gate:' + key(event['room_id'] + '\0' + event['event_id'])
    import asyncio
    result = await asyncio.to_thread(side.model.wake, operation, state, event)
    await remember(side.cfg, side.matrix, event)
    return result['admit']
