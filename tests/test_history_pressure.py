import asyncio
import copy
import json
from unittest.mock import Mock

import pytest

import agent_context
from context_composition import prepare
from history.layers import Layers
from history.pressure import coarsen
from history.sources import expand
from tests.test_context_window import artifacts, window
from tests.test_history_layers import Store

READER = {'type': 'function', 'function': {'name': 'search_memory', 'description': 'Expand saved summary',
                                        'parameters': {'type': 'object'}}}


def test_pressure_summarizes_old_prefix_and_preserves_raw_access(artifacts):
    chat, summary = window(artifacts, 350), window(artifacts, 3000)
    model, store = Mock(), Store()
    def quote(messages, tools=None, kind='chat', **options):
        counter = summary if kind == 'summary' else chat
        fit = counter.measure({'messages': messages, 'tools': tools, 'max_tokens': options['max_tokens']})
        return {'quotes': [{'route': counter.route, 'fit': fit, **({'unfit': 'overflow'} if not fit['fits'] else {})}],
                'allowance': {'id': 1, 'state': 'open'}}
    model.quote.side_effect = quote
    model.chat.return_value = {'message': {'content': 'Earlier receiver conversation.'}, 'call_id': 1}
    layers = Layers('skywatch', 'inside', store, model, block=2, budget=1000, max_output_tokens=20)
    raw = [{'key': f'${i}', 'event_id': f'${i}', 'body': 'hello ' * 120} for i in range(4)]
    context = agent_context.assemble(self_text='Fixture', tools=[READER], results=[], situation={
        'incoming': [{'body': 'Exact current question'}], 'conversations': [{
            'scope': 'matrix:room:!fixture', 'room_id': '!fixture', 'thread': None, 'summaries': [], 'recent': raw}]})
    before = copy.deepcopy(context)
    result = asyncio.run(prepare(model, context, 20, history=layers))
    assert result['accounting']['fits'] and context == before
    displayed = result['context']['situation']['conversations'][0]
    assert displayed['recent'][-1] == raw[-1]
    assert result['context']['situation']['incoming'] == context['situation']['incoming']
    assert model.chat.call_count <= 3
    assert all(c.kwargs['kind'] == 'summary' for c in model.chat.call_args_list)
    class Matrix:
        async def event(self, room, event_id):
            assert room == '!fixture'
            return next(m for m in raw if m['event_id'] == event_id)
    for row in displayed['summaries']:
        restored = asyncio.run(expand(store, Matrix(), '!fixture', row['id']))
        assert [s['source']['event_id'] for s in restored['sources']] == row['covers']


def test_no_reader_no_matrix_scope_or_only_newest_item_does_not_synthesize():
    layers = Mock()
    base = agent_context.assemble(self_text='', situation={'conversations': []}, tools=[], results=[])
    for tools, windows in (([], [{'room_id': '!x', 'recent': [1, 2]}]),
                           ([READER], [{'scope': 'legacy', 'recent': [1, 2]}]),
                           ([READER], [{'room_id': '!x', 'recent': [1]}])):
        context = {**base, 'tools': tools, 'situation': {'conversations': windows}}
        assert asyncio.run(coarsen(context, layers)) is None
    layers.coarsen.assert_not_called()


def test_pressure_does_not_combine_distinct_conversation_windows():
    layers = Mock()
    layers.coarsen.return_value = ([{'id': 3, 'covers': ['$a']}], [{'key': '$b', 'body': 'latest'}])
    long = {'scope': 'matrix:thread:!one:$root', 'room_id': '!one', 'thread': '$root', 'summaries': [],
            'recent': [{'key': '$a', 'body': 'older ' * 50}, {'key': '$b', 'body': 'latest'}]}
    other = {'scope': 'matrix:room:!two', 'room_id': '!two', 'thread': None, 'summaries': [],
             'recent': [{'key': '$c', 'body': 'x'}, {'key': '$d', 'body': 'y'}]}
    original = agent_context.assemble(self_text='', tools=[READER], results=[],
                                     situation={'conversations': [long, other]})
    got = asyncio.run(coarsen(original, layers))
    layers.coarsen.assert_called_once_with(long['scope'], [], long['recent'])
    assert got['situation']['conversations'][1] == other
    assert original['situation']['conversations'][0]['summaries'] == []


def test_older_summary_layers_merge_with_expandable_children_and_finite_progress():
    store, model = Store(), Mock()
    model.quote.return_value = {'quotes': [{'fit': {'fits': True}}]}
    model.chat.return_value = {'message': {'content': 'Coarser history'}, 'call_id': 1}
    layers = Layers('skywatch', 'inside', store, model, block=2, budget=1000, max_output_tokens=20)
    for i in range(4):
        store.add_summary('matrix:room:!fixture', 0, [f'${i}'], f'Original summary {i}')
    recent = [{'key': '$latest', 'event_id': '$latest', 'body': 'Keep this exact message'}]
    shown = store.summaries('matrix:room:!fixture')
    for expected_count in (3, 2, 1):
        old_count = len(shown)
        context = agent_context.assemble(self_text='', tools=[READER], results=[], situation={'conversations': [{
            'scope': 'matrix:room:!fixture', 'room_id': '!fixture', 'summaries': shown, 'recent': recent}]})
        reduced = asyncio.run(coarsen(context, layers))['situation']['conversations'][0]
        shown = reduced['summaries']
        assert len(shown) == expected_count < old_count and reduced['recent'] == recent
    assert shown[0]['level'] == 2 and model.chat.call_count == 3
    class Matrix:
        async def event(self, room, event_id):
            return {'event_id': event_id, 'body': f'raw {event_id}'}
    async def raw_ids(summary_id):
        node = await expand(store, Matrix(), '!fixture', summary_id)
        ids = []
        for child in node['sources']:
            if child['kind'] == 'summary':
                ids.extend(await raw_ids(child['source']['id']))
            else:
                ids.append(child['source']['event_id'])
        return ids
    assert asyncio.run(raw_ids(shown[0]['id'])) == ['$0', '$1', '$2', '$3']


def test_summary_merge_cannot_degenerate_to_one_child_on_overflow():
    from client.client import RequestUnfit
    store, model = Store(), Mock()
    model.quote.return_value = {'quotes': [{'unfit': 'overflow', 'fit': {'fits': False}}]}
    layers = Layers('skywatch', 'inside', store, model, block=2, budget=1000, max_output_tokens=20)
    for i in range(2):
        store.add_summary('matrix:room:!fixture', 0, [f'${i}'], 'large summary')
    before = copy.deepcopy(store.rows)
    with pytest.raises(RequestUnfit):
        layers.coarsen_summaries('matrix:room:!fixture', store.rows, [{'key': '$latest'}])
    assert store.rows == before and model.quote.call_count == 1
    model.chat.assert_not_called()
