"""Acceptance assertions reject false positives without creating live refusals."""
from copy import deepcopy
import pytest
from tools.e2e.common import BEING, INSIDE, ROUTE, check_calls, check_reply, check_envelope, check_pointers


def test_call_required():
    with pytest.raises(ValueError, match='No model calls'):
        check_calls([])


@pytest.mark.parametrize('field,value', [('being', 'prime'), ('side', 'outside'),
    ('route', 'huggingface/openai/gpt-oss-120b'), ('cost_usd', .01), ('cost_usd', None), ('ok', False)])
def test_wrong_call_rejected(field, value):
    call = dict(being=BEING, side='inside', route=ROUTE, cost_usd=0, ok=True)
    check_calls([call])
    call[field] = value
    with pytest.raises(ValueError):
        check_calls([call])


def test_only_this_runs_reply_counts():
    event = {'sender': INSIDE, 'room_id': '!test', 'content': {'body': '[mock inference: test]',
             'm.relates_to': {'m.in_reply_to': {'event_id': '$current'}}}}
    check_reply(event, room_id='!test', message_id='$current')
    for field, value in [('sender', '@prime:zaum.ai'), ('room_id', '!prime')]:
        wrong = {**event, field: value}
        with pytest.raises(ValueError):
            check_reply(wrong, room_id='!test', message_id='$current')
    with pytest.raises(ValueError, match='this run'):
        check_reply(event, room_id='!test', message_id='$previous')
    wrong = deepcopy(event)
    wrong['content']['body'] = 'manually supplied answer'
    with pytest.raises(ValueError, match='mock chat'):
        check_reply(wrong, room_id='!test', message_id='$current')


@pytest.mark.parametrize('envelope', [None, {'state': 'stopped'},
    {'state': 'open', 'ended': True}, {'state': 'open', 'ended': False, 'left_attempts': 0}])
def test_funding_stops_visible(envelope):
    with pytest.raises(ValueError, match='funding envelope'):
        check_envelope({'envelope': envelope})


def test_open_shared_envelope():
    check_envelope({'envelope': {'state': 'open', 'ended': False, 'left_attempts': 1}})


def test_paid_summary_or_fallback_rejected_before_turn():
    pointer = {'route': ROUTE, 'fallbacks': []}
    pointers = {'being': BEING, 'pointers': {'inside': pointer},
                'analyses': {'inside': {'summary': deepcopy(pointer)}}}
    check_pointers(pointers)
    for bad in ({'route': 'paid/provider/model', 'fallbacks': []},
                {'route': ROUTE, 'fallbacks': ['paid/provider/model']}):
        wrong = deepcopy(pointers)
        wrong['analyses']['inside']['summary'] = bad
        with pytest.raises(ValueError, match='exclusively mock'):
            check_pointers(wrong)


def test_api_evidence_requires_both_reads_for_this_work_and_inside():
    import json
    from tools.e2e.common import check_api_reads
    records = [{'event': event, 'status': 200, 'actor': INSIDE, 'work_ref': 'work:7'}
               for event in ('context-completed', 'memory-search-completed', 'tool-call-completed')]
    def logs(values):
        return '\n'.join('zaum.api ' + json.dumps(r) for r in values)
    assert len(check_api_reads(logs(records), 'work:7')) == 3
    for wrong in (records[:1], [{**r, 'work_ref': 'work:6'} for r in records],
                  [{**r, 'actor': '@prime:zaum.ai'} for r in records],
                  [{**r, 'status': 503} for r in records]):
        with pytest.raises(ValueError, match='Missing Zaum API'):
            check_api_reads(logs(wrong), 'work:7')


def test_broker_evidence_requires_this_work_and_finished_unpriced_execution():
    from tools.e2e.common import check_tool
    call = {'being': BEING, 'side': 'inside', 'kind': 'embedding', 'work_ref': 'work:7',
            'state': 'finished', 'settle_outcome': 'known', 'envelope_id': 16,
            'reservation_id': None, 'settle_usd': None}
    check_tool({'state': 'finished'}, [call], 'work:7')
    for changes in ({'work_ref': 'work:6'}, {'state': 'uncertain'}, {'being': 'prime'},
                    {'envelope_id': None}, {'reservation_id': 1}):
        with pytest.raises(ValueError):
            check_tool({'state': 'finished'}, [{**call, **changes}], 'work:7')


def test_mock_birth_uses_current_message_then_replays_original_request():
    import json
    from services.mock_chat.app import tool_answer
    event = {'kind': 'dialogue', 'event_id': '$new', 'room_id': '!pair',
             'body': json.dumps({'acceptance': 'run', 'birth_request': None})}
    context = {'situation': {'incoming': [event]}, 'results': []}
    def request():
        return {'model': 'fixture', 'messages': [{'role': 'user', 'content': json.dumps(context)}],
                'tools': [{'function': {'name': n}} for n in ('search_memory', 'birth_being')]}
    calls = tool_answer(request())['choices'][0]['message']['tool_calls']
    assert [c['function']['name'] for c in calls] == ['search_memory', 'birth_being']
    birth = json.loads(calls[1]['function']['arguments'])
    assert birth['conversation'] == {'room_id': '!pair', 'event_id': '$new'}
    event['event_id'] = '$next'
    event['body'] = json.dumps({'acceptance': 'next-run', 'birth_request': birth})
    replay = tool_answer(request())['choices'][0]['message']['tool_calls'][1]
    assert json.loads(replay['function']['arguments']) == birth
    context['results'] = [{'tool': 'birth_being', 'status': 'ok'}]
    assert 'tool_calls' not in tool_answer(request())['choices'][0]['message']


def test_mock_explicit_pair_send_then_silent_closing_text():
    import json
    from services.mock_chat.app import tool_answer
    wake = {'kind': 'dialogue', 'room_id': '!pair', 'event_id': '$outside',
            'thread': '$root', 'body': json.dumps({'acceptance':'fixture'})}
    context = {'situation': {'incoming': [wake]},
               'results': [{'tool': 'search_memory'}, {'tool': 'birth_being'}]}
    def request():
        return {'model': 'fixture', 'messages': [{'role': 'user', 'content': json.dumps(context)}],
                'tools': [{'function': {'name': name}} for name in ('search_memory', 'birth_being', 'send_matrix')]}
    response = tool_answer(request())['choices'][0]['message']
    call, = response['tool_calls']
    assert call['function']['name'] == 'send_matrix'
    args = json.loads(call['function']['arguments'])
    assert (args['room_id'], args['reply_to'], args['thread']) == ('!pair', '$outside', '$root')
    assert args['text'].startswith('[mock inference:')
    context['results'].append({'tool': 'send_matrix'})
    assert not tool_answer(request())['choices'][0]['message'].get('tool_calls')


def test_mock_accepts_parent_birth_and_send_tools():
    import json
    from services.mock_chat.app import tool_answer
    wake = {'kind': 'dialogue', 'room_id': '!pair', 'event_id': '$outside',
            'thread': None, 'body': json.dumps({'acceptance':'fixture'})}
    context = {'situation': {'incoming': [wake]},
               'results': [{'tool': 'search_memory'}, {'tool': 'birth_being'}]}
    request = {'model': 'fixture', 'messages': [{'role': 'user', 'content': json.dumps(context)}],
               'tools': [{'function': {'name': name}} for name in
                         ('search_memory', 'birth_being', 'send_matrix')]}
    call, = tool_answer(request)['choices'][0]['message']['tool_calls']
    assert call['function']['name'] == 'send_matrix'


def test_mock_notebook_probe_searches_named_room_then_keeps_text_private():
    import json
    from services.mock_chat.app import tool_answer
    context = {'situation': {'incoming': [{'kind': 'dialogue',
        'body': json.dumps({'notebook_probe': 'unique-run'})}],
        'turn': {'kept': {'notebook': {'room_id': '!private'}}}}, 'results': []}
    def request():
        return {'model': 'fixture', 'messages': [{'role': 'user', 'content': json.dumps(context)}],
                'tools': [{'function': {'name': name}} for name in ('search_memory', 'birth_being', 'send_matrix')]}
    message = tool_answer(request())['choices'][0]['message']
    call, = message['tool_calls']
    assert call['function']['name'] == 'search_memory'
    assert json.loads(call['function']['arguments'])['scope'] == {'room_id': '!private'}
    context['results'] = [{'tool': 'search_memory'}]
    closing = tool_answer(request())['choices'][0]['message']
    assert closing['content'] and not closing.get('tool_calls')
