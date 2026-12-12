import copy

import pytest

import agent_context
from context_composition import compose
from context_window import ContextOverflow
from history import results
from tests.test_context_window import artifacts, window


def context():
    call = {'id': 'c1', 'function': {'name': 'observe', 'arguments': '{}'}}
    message = {'content': 'hello ' * 500, 'status': 'ok'}
    return agent_context.assemble(self_text='I observe.', situation={'incoming': [{'body': 'Exact question\n東京'}]},
        tools=[results.TOOL], results=[{'invocation_id': 'c1', 'tool': 'observe', 'arguments': '{}', 'status': 'ok',
            'output': message['content'], 'source': results.source(42, call, message)}])


def test_measures_final_context_and_keeps_exact_fields_and_retrievable_output(artifacts):
    original = context()
    untouched = copy.deepcopy(original)
    counter = window(artifacts, 150)
    composed = compose(original, counter, 10)
    reduced = composed['context']
    assert composed['accounting']['fits'] and composed['reductions']
    assert original == untouched
    assert reduced['self'] == original['self']
    assert reduced['situation'] == original['situation']
    assert reduced['tools'] == original['tools']
    assert reduced['results'][0]['output']['stored_result'] == original['results'][0]['source']
    actual = counter.measure({'messages': agent_context.messages(reduced), 'tools': reduced['tools'], 'max_tokens': 10})
    assert actual == composed['accounting']


def test_large_window_keeps_complete_result(artifacts):
    original = context()
    got = compose(original, window(artifacts, 2000), 10)
    assert got['context'] == original and got['reductions'] == []


def test_without_reader_grant_no_output_is_silently_removed(artifacts):
    original = context()
    original['tools'] = []
    with pytest.raises(ContextOverflow):
        compose(original, window(artifacts, 150), 10)
    assert original['results'][0]['output'] == 'hello ' * 500


def test_newest_requested_page_is_not_replaced_with_another_read_instruction(artifacts):
    original = context()
    original['results'][0]['tool'] = 'read_work_result'
    with pytest.raises(ContextOverflow):
        compose(original, window(artifacts, 150), 10)


def test_irreducible_incoming_and_output_allowance_are_never_trimmed(artifacts):
    original = context()
    original['situation']['incoming'][0]['body'] = 'hello ' * 500
    with pytest.raises(ContextOverflow) as refused:
        compose(original, window(artifacts, 150), 10)
    assert refused.value.accounting['output_tokens'] == 10
    assert original['situation']['incoming'][0]['body'] == 'hello ' * 500


def test_compacted_reference_reads_back_the_complete_original_result(artifacts):
    import asyncio
    import json
    from unittest.mock import Mock
    original = context()
    reduced = compose(original, window(artifacts, 150), 10)['context']
    ref = reduced['results'][0]['output']['stored_result']
    client = Mock(read_work=Mock(return_value={'id': 42, 'side': 'inside', 'messages': [
        {'role': 'assistant', 'tool_calls': [{'id': 'c1', 'function': {'name': 'observe', 'arguments': '{}'}}]},
        {'role': 'tool', 'tool_call_id': 'c1', 'status': 'ok', 'content': original['results'][0]['output']}]}))
    page = asyncio.run(results.read(client, 'inside', {**ref, 'offset': 0, 'count': 12000}))
    assert page['next_offset'] is None
    assert json.loads(page['text'])['output'] == original['results'][0]['output']
