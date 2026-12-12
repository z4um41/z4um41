import copy
from unittest.mock import Mock

import pytest

from client.client import RequestUnfit
from history.layers import Layers
from tests.test_context_window import artifacts, window
from tests.test_history_layers import Store


def measured_model(counter):
    model = Mock()
    def quote(messages, **options):
        assert options['kind'] == 'summary'
        fit = counter.measure({'messages': messages, 'max_tokens': options['max_tokens']})
        return {'quotes': [{'route': counter.route, 'fit': fit, **({'unfit': 'overflow'} if not fit['fits'] else {})}]}
    model.quote.side_effect = quote
    model.chat.return_value = {'message': {'content': 'Concise summary'}, 'route': counter.route, 'call_id': 1}
    return model


def test_oversized_batch_shrinks_at_source_boundaries_before_inference(artifacts):
    model, store = measured_model(window(artifacts, 320)), Store()
    layers = Layers('skywatch', 'outside', store, model, block=2, budget=1000, max_output_tokens=20)
    items = [{'key': str(i), 'body': 'hello ' * 200} for i in range(4)]
    before = copy.deepcopy(items)
    _, raw = layers.build('matrix:room:fixture', items, lambda m: m['body'])
    assert items == before
    assert store.rows[0]['covers'] == ['0'] and [r['key'] for r in raw] == ['1', '2', '3']
    assert model.quote.call_count == 2 and model.chat.call_count == 1
    assert model.chat.call_args.args[0][1]['content'] == items[0]['body']
    _, again = layers.build('matrix:room:fixture', items, lambda m: m['body'])
    assert [r['key'] for r in again] == ['1', '2', '3']
    assert model.chat.call_count == 1 and model.quote.call_count == 2


def test_single_unfit_source_is_not_cut_or_stored(artifacts):
    model, store = measured_model(window(artifacts, 320)), Store()
    layers = Layers('skywatch', 'outside', store, model, block=2, budget=1000, max_output_tokens=20)
    items = [{'key': str(i), 'body': 'hello ' * 1000} for i in range(4)]
    with pytest.raises(RequestUnfit):
        layers.build('matrix:room:fixture', items, lambda m: m['body'])
    assert store.rows == []
    model.chat.assert_not_called()
    assert model.quote.call_count == 2  # Two items, then one: finite and no paid synthesis.


def test_missing_profile_does_not_try_smaller_batches_or_inference():
    model, store = Mock(), Store()
    model.quote.return_value = {'quotes': [{'route': 'missing', 'unfit': 'no_profile', 'fit': None}]}
    layers = Layers('skywatch', 'outside', store, model, block=2, budget=1000, max_output_tokens=20)
    with pytest.raises(RequestUnfit):
        layers.build('matrix:room:fixture', [{'key': str(i), 'body': 'x'} for i in range(4)], lambda m: m['body'])
    assert model.quote.call_count == 1 and store.rows == []
    model.chat.assert_not_called()
