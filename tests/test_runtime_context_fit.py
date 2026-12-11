from tests.harness.memory import MemoryAccess
import asyncio
import copy
from unittest.mock import Mock

from agent_context import inspect_messages
from tests.test_context_window import artifacts, window
from tests.test_inside_turns import call, DONE


def quote_from(counter):
    def quote(messages, tools=None, **options):
        accounting = counter.measure({'messages': messages, 'tools': tools, 'max_tokens': options['max_tokens']})
        entry = {'route': counter.route, 'fit': accounting, 'estimate_usd': '0.001', 'bound_usd': '0.01'}
        if not accounting['fits']:
            entry['unfit'] = 'overflow'
        return {'quotes': [entry], 'allowance': {'id': 1, 'state': 'open'}}
    return quote


def test_inside_records_unfit_without_misclassifying_it_as_model_outage(artifacts, tmp_path):
    from agent_context import SelfDescription
    from tests.harness.grants import provision_inside
    from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel, MESSAGE
    self_file = tmp_path/'inside-self.json'
    # Load pinned artifacts before placing the separate runtime file in this fixture directory.
    counter = window(artifacts, 1)
    SelfDescription(self_file, CFG['being'], 'inside').initialize('Fixture')
    store, model = FakeBeing(), FakeModel([])
    model.quote = Mock(side_effect=quote_from(counter))
    model.chat = Mock()
    side = provision_inside({**CFG, 'self_file': str(self_file)}, FakeMatrix(), store, model, tmp_path/'state.json', memory=MemoryAccess((FakeMatrix()).user_id))
    store.enqueue('message', 'matrix', {'kind': 'matrix', **MESSAGE})
    work = store.claim(side.owner, 0)
    outcome, record = asyncio.run(side.turn(work))
    assert outcome == 'failed' and record['error'].startswith('RequestUnfit:')
    model.chat.assert_not_called()
    model.quote.reset_mock()
    recovered = {**copy.deepcopy(store.work[work['id']]), 'events': work['events']}
    assert asyncio.run(side.turn(recovered))[0] == 'failed'
    model.quote.assert_not_called()


def test_reduced_context_gets_a_fresh_price_and_final_quote_is_counted(artifacts):
    from context_composition import prepare
    from tests.test_context_composition import context
    counter = window(artifacts, 300)
    calls = []
    def quote(messages, tools=None, **options):
        parsed = inspect_messages(messages)
        calls.append(parsed)
        reply = quote_from(counter)(messages, tools, **options)
        entry = reply['quotes'][0]
        if not entry['fit']['fits']:
            entry.pop('estimate_usd')
            entry.pop('bound_usd')
        return reply
    model = Mock(quote=Mock(side_effect=quote))
    got = asyncio.run(prepare(model, context(), 10))
    shown = got['context']['situation']['funding']['quote']['quotes'][0]
    assert shown['estimate_usd'] == '0.001' and shown['fit']['fits']
    assert got['reductions'] and got['accounting']['fits']
    unquoted = [c for c in calls if 'funding' not in c['situation']]
    assert len(unquoted) == 2  # Original and reduced, never a recursively nested old quote.
    assert isinstance(unquoted[0]['results'][0]['output'], str)
    assert unquoted[1]['results'][0]['output']['stored_result']
    assert calls[-1] == got['context']  # The final measurement includes the displayed fresh quote.
