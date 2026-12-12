"""Wake evaluations use the model adapter, with durable at-most-once dispatch."""
import json
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool
from api.schemas import Input
from api.problems import Failure, event
from apis.model import app as models, allowances as al
from inside.gate import Settings, evaluate


class GateState(Input):
    revision: str = Field(min_length=1)
    settings: Settings


class WakeCall(Input):
    kind: Literal['wake']
    operation: str = Field(pattern=r'^gate:[a-f0-9]{64}$')
    gate: GateState
    message: dict


class Decision(Input):
    admit: StrictBool


class WakeResult(Decision):
    call_id: int
    gate_revision: str


async def function(state, being, operation, payload, settings, message, revision):
    """Zero-price owned function, charged as one attempt to the same envelope."""
    async with state.pool.acquire() as conn, conn.transaction():
        aid = await al.resolve(conn, being, 'inside')
        owned = await al.begin_owned(conn, aid, 'function/gate', state.provider_timeout_s)
        result = evaluate(settings, message)
        call_id = await conn.fetchval(
            "INSERT INTO models.calls (being, side, route, attempts, ok, latency_ms, cost_usd, kind, work_ref) "
            "VALUES ($1,'inside','function/gate',$2::jsonb,true,0,$3,'wake',$4) RETURNING id",
            being, json.dumps([{'route': 'function/gate', 'ok': True}]), Decimal(0), operation)
        await models._keep_words(conn, call_id, payload, result)
        await al.finish_owned(conn, owned['id'])
        await conn.execute('UPDATE models.gate_calls SET result=$3::jsonb WHERE being=$1 AND operation=$2',
            being, operation, json.dumps({**result, 'call_id':call_id, 'gate_revision':revision}))
    return result, call_id


async def execute(request, person, body):
    message = body.message
    if not all(isinstance(message.get(k), str) and message[k] for k in ('room_id', 'event_id', 'sender')):
        raise Failure(422, 'gate-message', 'Wake input requires room, event and sender')
    supplied = body.model_dump()
    pool = request.app.state.pool
    async with pool.acquire() as conn:
        inserted = await conn.fetchval(
            'INSERT INTO models.gate_calls(being, operation, input) VALUES ($1,$2,$3::jsonb) '
            'ON CONFLICT DO NOTHING RETURNING operation', person.being, body.operation, json.dumps(supplied))
        if inserted is None:
            row = await conn.fetchrow('SELECT input, result FROM models.gate_calls WHERE being=$1 AND operation=$2',
                                      person.being, body.operation)
            previous = json.loads(row['input']) if isinstance(row['input'], str) else row['input']
            # A new gate revision cannot reinterpret an already admitted/held event.
            if previous['message'] != supplied['message']:
                raise Failure(409, 'gate-operation', 'Wake operation names different input')
            if row['result'] is None:
                raise Failure(409, 'gate-unknown', 'Wake evaluation is in flight or interrupted; no duplicate dispatch')
            receipt = json.loads(row['result']) if isinstance(row['result'], str) else row['result']
            if 'error' in receipt:
                raise Failure(receipt['status'], 'gate-evaluation', receipt['error'], call_id=receipt.get('call_id'))
            return receipt
    settings = body.gate.settings
    payload = {'messages': [{'role': 'user', 'content': json.dumps({
        'operation': body.operation, 'gate': body.gate.model_dump(), 'message': message,
        'output': 'One JSON object with the boolean admit. This evaluates wake admission, not an inside turn.'}, ensure_ascii=False)}],
        'max_tokens': settings.max_tokens}
    call_id = None
    try:
        if settings.model == 'none':
            result, call_id = await function(request.app.state, person.being, body.operation,
                                             payload, settings.model_dump(), message, body.gate.revision)
        else:
            payload.update(kind='wake', work_ref=body.operation, response_format={'type': 'json_schema',
                'json_schema': {'name': 'wake', 'strict': True, 'schema': {
                    'type': 'object', 'properties': {'admit': {'type': 'boolean'}},
                    'required': ['admit'], 'additionalProperties': False}}})
            async def recorded(conn, recorded_id, choice, attempts, ok):
                # Receipt and call archive commit together; a lost HTTP acknowledgement is replayable.
                try:
                    if not ok or choice.get('finish_reason') != 'stop' or choice.get('message', {}).get('tool_calls'):
                        raise ValueError('No complete decision')
                    decision = Decision.model_validate_json(choice['message']['content']).model_dump()
                    value = {**decision, 'call_id':recorded_id, 'gate_revision':body.gate.revision}
                except (ValueError, KeyError, TypeError):
                    status = 402 if all('refused' in a for a in attempts) else 422 if all('unfit' in a or 'refused' in a for a in attempts) else 502
                    value = {'error':'Wake evaluation did not return a complete decision', 'status':status, 'call_id':recorded_id}
                await conn.execute('UPDATE models.gate_calls SET result=$3::jsonb WHERE being=$1 AND operation=$2',
                    person.being, body.operation, json.dumps(value))
            response = await models.execute_chat(request, person.being, 'inside', payload,
                allow_fallbacks=False, pointer_override={'id': None, 'route': settings.model, 'fallbacks': []}, record_hook=recorded)
            answer = json.loads(response.body)
            call_id = answer.get('call_id')
            if response.status_code != 200:
                raise Failure(response.status_code, 'gate-evaluation', 'Selected waker model failed', call_id=call_id)
            if answer['finish_reason'] != 'stop' or answer['message'].get('tool_calls'):
                raise ValueError('Waker did not finish with a decision')
            result = Decision.model_validate_json(answer['message']['content']).model_dump()
        receipt = {**result, 'call_id': call_id, 'gate_revision': body.gate.revision}
    except Exception as error:
        status = error.status if isinstance(error, Failure) else 402 if isinstance(error, al.Refused) else 502
        receipt = {'error': 'Wake evaluation failed: ' + type(error).__name__, 'status': status, 'call_id': call_id}
        async with pool.acquire() as conn:
            await conn.execute('UPDATE models.gate_calls SET result=$3::jsonb WHERE being=$1 AND operation=$2 AND result IS NULL',
                               person.being, body.operation, json.dumps(receipt))
        raise Failure(status, 'gate-evaluation', receipt['error'], call_id=call_id) from None
    async with pool.acquire() as conn:
        await conn.execute('UPDATE models.gate_calls SET result=$3::jsonb WHERE being=$1 AND operation=$2 AND result IS NULL',
                           person.being, body.operation, json.dumps(receipt))
    event('gate-evaluated', status=200, actor=person.subject, call_id=call_id, work_ref=body.operation)
    return receipt
