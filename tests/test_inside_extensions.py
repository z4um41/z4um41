from tests.harness.memory import MemoryAccess
from tests.quoted_model import QuotedModel as ScriptedModel
import asyncio
import copy
from unittest.mock import AsyncMock

import pytest

from agent_context import inspect_messages
from inside.extensions import Extension
from tests.harness.grants import provision_inside
from tests.harness.inference import Step, calls, answer, offers_tool, withholds_tool
from tests.harness.network import no_network
from tests.test_inside_turns import CFG, MESSAGE, FakeMatrix, FakeBeing, take

DEFINITION = {'type': 'function', 'function': {'name': 'fixture_echo',
    'description': 'Return the supplied fixture text.', 'parameters': {'type': 'object',
        'properties': {'text': {'type': 'string'}}, 'required': ['text']}}}


def make(tmp_path, grants, steps, invoke):
    cfg = {**CFG, 'tool_grants': grants}
    store, model = FakeBeing(), ScriptedModel('extension', steps)
    side = provision_inside(cfg, FakeMatrix(), store, model, tmp_path/'state.json',
                  extensions=[Extension(copy.deepcopy(DEFINITION), invoke)], memory=MemoryAccess((FakeMatrix()).user_id))
    return side, store, model


def test_registration_does_not_grant_or_execute_tool(tmp_path):
    invoke = AsyncMock(return_value='must not run')
    side, store, model = make(tmp_path, [], [Step('quiet', answer(''), expect=[withholds_tool('fixture_echo')])], invoke)
    with no_network():
        take(side, store, {'kind': 'matrix', **MESSAGE})
        with pytest.raises(PermissionError):
            asyncio.run(side._tool('fixture_echo', {'text': 'x'}, []))
    invoke.assert_not_awaited()
    model.assert_complete()


def test_granted_extension_has_associated_result_and_transaction_identity(tmp_path):
    invoke = AsyncMock(return_value='fixture result')
    side, store, model = make(tmp_path, ['fixture_echo'], [
        Step('use granted tool', calls(('fixture_echo', {'text': 'input'})), expect=[offers_tool('fixture_echo')]),
        Step('quiet', answer(''))], invoke)
    with no_network():
        assert take(side, store, {'kind': 'matrix', **MESSAGE}) == 'ended'
    result = inspect_messages(model.requests[1]['messages'])['results'][0]
    assert result['tool'] == 'fixture_echo' and result['output'] == 'fixture result' and result['status'] == 'ok'
    arguments, txn = invoke.await_args.args
    assert arguments == {'text': 'input'} and txn.startswith('e2e_inside-w1-')
    model.assert_complete()


def test_grant_is_rechecked_when_revoked_after_model_decision(tmp_path):
    invoke = AsyncMock(return_value='must not run')
    side, store, model = make(tmp_path, ['fixture_echo'], [
        Step('choose tool', calls(('fixture_echo', {'text': 'input'}))),
        Step('see refusal', answer(''), expect=[withholds_tool('fixture_echo')])], invoke)
    original = model.chat
    def chat(*args, **kwargs):
        decision = original(*args, **kwargs)
        side.being.grants = []
        return decision
    model.chat = chat
    with no_network():
        assert take(side, store, {'kind': 'matrix', **MESSAGE}) == 'ended'
    invoke.assert_not_awaited()
    assert inspect_messages(model.requests[1]['messages'])['results'][0]['status'] == 'error'
    model.assert_complete()


def test_extension_cannot_replace_builtin(tmp_path):
    definition = copy.deepcopy(DEFINITION)
    definition['function']['name'] = 'send_matrix'
    with pytest.raises(ValueError, match='unique'):
        provision_inside(CFG, FakeMatrix(), FakeBeing(), ScriptedModel('unused', []), tmp_path/'state.json',
               extensions=[Extension(definition, AsyncMock())], memory=MemoryAccess((FakeMatrix()).user_id))
