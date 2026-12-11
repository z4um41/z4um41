import asyncio
import copy
import hashlib
from unittest.mock import Mock

import pytest

from dialogue import MatrixDialogue, DialogueDenied
from request_funding import send_ask, envelope, request_ref, AskPending
from tests.test_matrix_dialogue import MatrixFixture, ROOM, INSIDE, OUTSIDE, event


class Transport(MatrixFixture):
    def __init__(self, identity):
        super().__init__(identity, {ROOM: {'members': [INSIDE, OUTSIDE]}})
        self.content = {}
        self.lose_ack = False

    async def send(self, room, body, txn, reply_to=None, extra=None):
        result = await super().send(room, body, txn, reply_to)
        content = {'body': body, **copy.deepcopy(extra or {})}
        if result in self.content:
            assert self.content[result] == content
        self.content[result] = content
        if self.lose_ack:
            self.lose_ack = False
            raise ConnectionError('committed but acknowledgement lost')
        return result


def dialogue(identity):
    return MatrixDialogue(Transport(identity), room_id=ROOM, inside_id=INSIDE,
                          outside_id=OUTSIDE, allowed_members=[INSIDE, OUTSIDE])


def binding(task='Inspect', ref='op'):
    return {'request_ref': ref, 'task_sha256': hashlib.sha256(task.encode()).hexdigest()}


def test_an_ask_carries_its_request_binding_and_no_budget_and_retries_the_same_delivery():
    side = dialogue(INSIDE)
    kwargs = dict(task='Inspect 東京\nexactly', transaction_id='inside-w3-call5', sources=[])
    side.matrix.lose_ack = True
    with pytest.raises(AskPending):
        asyncio.run(send_ask(side, **kwargs))
    result = asyncio.run(send_ask(side, **kwargs))
    assert len(side.matrix.sent) == 1  # the same transaction: one delivery
    assert result['request'] == {'request_ref': request_ref('inside-w3-call5'),
                                 'task_sha256': hashlib.sha256(kwargs['task'].encode()).hexdigest()}
    content = side.matrix.content[result['event_id']]
    assert content['zaum.request_funding'] == result['request']
    assert not {'budget_usd', 'expires_in_s', 'allowance'} & set(content['zaum.request_funding'])
    raw = event(INSIDE, kwargs['task'], result['event_id'])
    raw['content'] = content
    received = asyncio.run(dialogue(OUTSIDE).receive(ROOM, raw))
    assert received['funding'] == result['request'] and received['body'] == kwargs['task']
    raw['content']['body'] += ' changed'
    with pytest.raises(ValueError, match='exact task'):
        asyncio.run(dialogue(OUTSIDE).receive(ROOM, raw))


def test_send_ask_takes_no_budget_or_model():
    with pytest.raises(TypeError):
        asyncio.run(send_ask(Mock(), dialogue(INSIDE), task='Inspect', transaction_id='w1-c1', sources=[],
                             budget_usd='0.01', expires_in_s=60))
    for bad in (dict(task=' ', transaction_id='w1-c1'), dict(task='Inspect', transaction_id='')):
        with pytest.raises(ValueError):
            asyncio.run(send_ask(dialogue(INSIDE), sources=[], **bad))


def test_outside_cannot_author_a_request_and_envelope_is_strict():
    value = binding()
    with pytest.raises(DialogueDenied):
        asyncio.run(dialogue(OUTSIDE).send('Inspect', transaction_id='x', funding=value))
    raw = event(OUTSIDE, 'Inspect')
    raw['content']['zaum.request_funding'] = value
    with pytest.raises(DialogueDenied):
        asyncio.run(dialogue(INSIDE).receive(ROOM, raw))
    for invalid in ({**value, 'request_ref': 'op\n'}, {**value, 'extra': 1}, {'request_ref': 'op'},
                    {**value, 'allowance': True}, {**value, 'allowance': 0}, {**value, 'budget_usd': '0.01'}):
        with pytest.raises(ValueError):
            envelope(invalid, 'Inspect')


def test_an_ask_sent_before_envelope_only_funding_keeps_its_request_binding():
    legacy = {'allowance': 7, **binding()}
    assert envelope(legacy, 'Inspect') == binding()
    raw = event(INSIDE, 'Inspect', '$legacy')
    raw['content']['zaum.request_funding'] = legacy
    assert asyncio.run(dialogue(OUTSIDE).receive(ROOM, raw))['funding'] == legacy  # kept as it arrived


def test_work_model_attributes_quotes_chat_and_real_history_summary_without_mutating_shared_model():
    from request_funding import WorkModel
    from history.layers import Layers
    from tests.test_inside_turns import FakeBeing
    model = Mock()
    model.chat.return_value = {'message': {'content': 'Summary'}, 'call_id': 3}
    model.quote.return_value = {'quotes': [{'fit': {'fits': True}}]}
    funded = WorkModel(model, [{'kind': 'dialogue', 'body': 'Inspect', 'funding': binding()}], 'work:5')
    funded.quote([], max_tokens=10)
    funded.chat([], max_tokens=10)
    layers = Layers('skywatch', 'outside', FakeBeing(), funded, block=2, budget=100, max_output_tokens=20)
    layers._summarize(0, ['A', 'B'])
    named = {'work_ref': 'work:5', 'request_ref': 'op'}
    assert model.quote.call_args_list[0].kwargs == {'max_tokens': 10, **named}
    assert model.quote.call_args_list[-1].kwargs == {'kind': 'summary', 'max_tokens': 20, **named}
    assert [c.kwargs for c in model.chat.call_args_list] == [
        {'max_tokens': 10, **named}, {'kind': 'summary', 'max_tokens': 20, **named}]
    for override in ({'allowance': None}, {'request_ref': 'other'}, {'work_ref': 'work:6'}):
        with pytest.raises(ValueError, match='overridden'):
            funded.chat([], max_tokens=10, **override)
    WorkModel(model, [{'kind': 'world'}], 'maintenance:spool:1').chat([], max_tokens=10)
    assert model.chat.call_args.kwargs == {'max_tokens': 10, 'work_ref': 'maintenance:spool:1'}
    with pytest.raises(ValueError, match='work_ref'):
        WorkModel(model, [{'kind': 'world'}], None)


def test_missing_or_mixed_work_is_refused_before_any_call():
    from request_funding import WorkModel
    from client.client import AllowanceRefused
    model = Mock()
    for events in ([], [{'kind': 'dialogue', 'body': 'Inspect'}],
                   [{'kind': 'world'}, {'kind': 'world'}], [{'kind': 'world', 'funding': {}}]):
        with pytest.raises(AllowanceRefused):
            WorkModel(model, events, 'work:1')
    model.chat.assert_not_called()
    model.quote.assert_not_called()


def test_dialogue_revocation_is_not_wrapped_as_pending():
    side = dialogue(INSIDE)
    side.matrix.rooms[ROOM]['members'] = [INSIDE]
    with pytest.raises(DialogueDenied):
        asyncio.run(send_ask(side, task='Inspect', transaction_id='w1-c1', sources=[]))
