"""Request attribution survives the facade used by outside tool dispatch."""
import hashlib
from unittest.mock import Mock, call

import pytest

from client.client import AllowanceRefused
from request_funding import WorkModel


def request(model, work, ref):
    return WorkModel(model, [{'kind': 'dialogue', 'body': 'Inspect', 'funding': {
        'request_ref': ref, 'task_sha256': hashlib.sha256(b'Inspect').hexdigest()}}], work)


def test_interleaved_work_keeps_its_own_tool_attribution():
    model = Mock()
    first, second = request(model, 'work:1', 'first'), request(model, 'work:2', 'second')
    world = WorkModel(model, [{'kind': 'world'}], 'work:3')
    first.admit_tool('web_search', 10, 'w1-c1')
    second.admit_tool('archive', 4, 'w2-c1')
    world.admit_tool('receiver_read', 2, 'w3-c1')
    first.admit_tool('embedding', 3, 'w1-memory')
    assert model.admit_tool.call_args_list == [
        call('web_search', 10, 'w1-c1', work_ref='work:1', request_ref='first'),
        call('archive', 4, 'w2-c1', work_ref='work:2', request_ref='second'),
        call('receiver_read', 2, 'w3-c1', work_ref='work:3'),
        call('embedding', 3, 'w1-memory', work_ref='work:1', request_ref='first')]


@pytest.mark.parametrize('override', [{'allowance': 7}, {'request_ref': None}, {'work_ref': 'work:9'},
                                     {'work_ref': None, 'request_ref': 'other'}])
@pytest.mark.parametrize('world', [False, True])
def test_tool_attribution_cannot_be_replaced_or_removed(override, world):
    model = Mock()
    work = WorkModel(model, [{'kind': 'world'}], 'work:3') if world else request(model, 'work:1', 'first')
    with pytest.raises(ValueError, match='overridden'):
        work.admit_tool('web_search', 10, 'w1-c1', **override)
    model.admit_tool.assert_not_called()


@pytest.mark.parametrize('error', [AllowanceRefused('stopped', {'refused': 'allowance'}),
                                 ConnectionError('acknowledgement lost')])
def test_admission_error_propagates_without_retry_or_fallback(error):
    model = Mock()
    model.admit_tool.side_effect = error
    with pytest.raises(type(error)) as caught:
        request(model, 'work:1', 'first').admit_tool('archive', 4, 'w1-c1')
    assert caught.value is error
    model.admit_tool.assert_called_once_with('archive', 4, 'w1-c1', work_ref='work:1', request_ref='first')
    model.start_tool.assert_not_called()


def test_start_and_settlement_use_ledger_identity_without_new_admission():
    model = Mock()
    work = request(model, 'work:1', 'first')
    assert work.start_tool(23) is model.start_tool.return_value
    assert work.finish_tool(23, 'known', usd='0.0002') is model.finish_tool.return_value
    work.finish_tool(24, 'uncertain')
    model.start_tool.assert_called_once_with(23)
    assert model.finish_tool.call_args_list == [call(23, 'known', usd='0.0002'),
                                               call(24, 'uncertain', usd=None)]
    model.admit_tool.assert_not_called()
