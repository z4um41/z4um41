"""Owner receipts lift a named stop, never the next refusal or the resource checks."""
import asyncio
import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_context import SelfDescription
import funding
import work_stops
from client.client import AllowanceRefused, RequestUnfit
from tests.harness.grants import provision_inside
from inside.runtime import Inside
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, DONE, MESSAGE, FakeBeing, FakeMatrix, FakeModel


def authorize(work):
    """Fixture for trusted /claim fields; the PostgreSQL test below covers their origin."""
    position, step = work_stops.active(work)
    kind = next(k for k in work_stops.KINDS if k in step)
    work['latest_stop'] = {'kind': kind, 'position': position, 'sha256': 'a' * 64}
    work['recovery'] = {'receipt': 1, 'stop_kind': kind, 'stop_position': position, 'stop_sha256': 'a' * 64}
    return work


def saved(store, work):
    return {**copy.deepcopy(store.work[work['id']]), 'events': copy.deepcopy(work['events'])}


@pytest.fixture(params=['inside'])
def runtime(request, tmp_path):
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([])
    installation = json.loads(Path(CFG['installation_file']).read_text())
    installation['center']['matrix_id'] = MESSAGE['sender']
    install_file = tmp_path/'installation.json'
    install_file.write_text(json.dumps(installation))
    self_file = tmp_path/'self.json'
    SelfDescription(self_file, CFG['being'], 'inside').initialize('Recovery fixture')
    side = provision_inside({**CFG, 'installation_file': str(install_file), 'self_file': str(self_file)}, matrix, store, model,
                  tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$owner', 'matrix', {'kind': 'matrix', **MESSAGE})
    yield side, store, model, store.claim(side.owner, 0)


@pytest.mark.parametrize('kind', work_stops.KINDS)
def test_both_sides_resume_only_after_receipt_and_recheck_model(runtime, kind):
    side, store, model, work = runtime
    error = (AllowanceRefused if kind == 'allowance_refused' else RequestUnfit)('fixture refused', {'error': kind})
    model.chat = Mock(side_effect=[error, DONE])
    outcome, record = asyncio.run(side.turn(work))
    assert outcome == 'failed', record
    stopped = saved(store, work)
    history = copy.deepcopy(stopped['steps'])
    outcome, _ = asyncio.run(side.turn(copy.deepcopy(stopped)))
    assert outcome == 'failed' and model.chat.call_count == 1
    resumed = authorize(copy.deepcopy(stopped))
    outcome, record = asyncio.run(side.turn(resumed))
    assert outcome == 'ended', record
    assert model.chat.call_count == 2  # recovery did not synthesize a result or skip dispatch checks
    assert store.work[work['id']]['steps'][:len(history)] == history


@pytest.mark.parametrize('kind', work_stops.KINDS)
def test_same_refusal_after_recovery_is_new_stop_and_old_receipt_cannot_lift_it(runtime, kind):
    side, store, model, work = runtime
    error = (AllowanceRefused if kind == 'allowance_refused' else RequestUnfit)('still refused', {'error': kind})
    model.chat = Mock(side_effect=error)
    assert asyncio.run(side.turn(work))[0] == 'failed'
    first = saved(store, work)
    resumed = authorize(copy.deepcopy(first))
    matrix = side.matrix if hasattr(side, 'matrix') else side.dialogue.matrix
    if kind == 'allowance_refused':
        send = matrix.send
        lost = [False]
        async def lose_second_stop_ack(*args, **kwargs):
            result = await send(*args, **kwargs)
            if not lost[0]:
                lost[0] = True
                raise ConnectionError('second stop notice committed; response lost')
            return result
        matrix.send = lose_second_stop_ack
    outcome, record = asyncio.run(side.turn(resumed))
    assert outcome == ('retry' if kind == 'allowance_refused' else 'failed'), record
    second = saved(store, work)
    assert len([s for s in second['steps'] if kind in s]) == 2
    second.update(recovery=resumed['recovery'], latest_stop=resumed['latest_stop'])
    assert work_stops.active(second) is not None  # even a stale cached API latest_stop cannot hide new steps
    matrix = side.matrix if hasattr(side, 'matrix') else side.dialogue.matrix
    reports_before_retry = copy.deepcopy(matrix.sent)
    before = model.chat.call_count
    assert asyncio.run(side.turn(second))[0] == 'failed'
    assert model.chat.call_count == before
    assert len([s for s in store.work[work['id']]['steps'] if kind in s]) == 2
    if kind == 'allowance_refused':
        matrix = side.matrix if hasattr(side, 'matrix') else side.dialogue.matrix
        # Two stops publish independently; re-delivery of the second uses its same transaction IDs.
        assert len(matrix.sent) >= 2
        assert matrix.sent == reports_before_retry


@pytest.mark.parametrize('alter', ['hash', 'position', 'kind', 'receipt', 'step_only'])
def test_mismatched_or_agent_written_authority_keeps_stop(alter):
    work = authorize({'steps': [{'allowance_refused': {'error': 'no budget'}}]})
    if alter == 'hash':
        work['recovery']['stop_sha256'] = 'b' * 64
    elif alter == 'position':
        work['recovery']['stop_position'] = True
    elif alter == 'kind':
        work['recovery']['stop_kind'] = 'context_unfit'
    elif alter == 'receipt':
        work['recovery']['receipt'] = None
    else:
        work['steps'].append({'recovery': work.pop('recovery'), 'latest_stop': work.pop('latest_stop')})
    with pytest.raises(AllowanceRefused):
        funding.check_work(work)


def test_new_report_uses_new_findings_and_refusal_instead_of_old_report():
    work = {'id': 1, 'events': [], 'steps': [{'allowance_refused': {'error': 'old'},
                                            'budget_report': {'parts': ['old']}}]}
    assert funding.report_for(work, [], {}, 100)['parts'] == ['old']
    authorize(work)
    new = funding.report_for(work, [], {'error': 'new'}, 100)
    assert new['parts'] != ['old']
    record = {'steps': [{'allowance_refused': {'error': 'new'}, 'budget_report': new}]}
    assert work_stops.report_suffix(work, record) == '-stop-2'
    assert work_stops.report_suffix({'steps': []}, {'steps': work['steps']}) == ''


def test_recovery_resumes_pending_action_with_same_arguments_and_authority(runtime):
    from tests.test_inside_turns import call
    side, store, model, work = runtime
    error = AllowanceRefused('action admission refused', {'error': 'still needs funding'})
    if isinstance(side, Inside):
        model.answers.extend([call('ask_outside', request='Inspect now'), DONE])
        original = side._tool
        attempts = []
        async def admit(*args, **kwargs):
            attempts.append((args, kwargs))
            if len(attempts) == 1:
                raise error
            return await original(*args, **kwargs)
        side._tool = admit
    else:
        model.answers.extend([call('sky_now'), DONE])
        original = model.admit_tool
        attempts = []
        def admit(*args, **kwargs):
            attempts.append((args, kwargs))
            if len(attempts) == 1:
                raise error
            return original(*args, **kwargs)
        model.admit_tool = Mock(side_effect=admit)
    assert asyncio.run(side.turn(work))[0] == 'failed'
    stopped = saved(store, work)
    assert not any(m['role'] == 'tool' for m in stopped['messages'])
    assert len(model.seen) == 1
    resumed = authorize(stopped)
    outcome, record = asyncio.run(side.turn(resumed))
    assert outcome == 'ended', record
    assert attempts[0] == attempts[1]  # inside includes the original request funding/action identity
    assert len(model.seen) == 2  # no replacement model decision before resuming the action
    assert len([m for m in store.work[work['id']]['messages'] if m['role'] == 'tool']) == 1


def test_recovery_cannot_override_revoked_dialogue_membership(runtime):
    from unittest.mock import AsyncMock
    side, store, model, work = runtime
    model.chat = Mock(side_effect=AllowanceRefused('refused', {'error': 'budget'}))
    assert asyncio.run(side.turn(work))[0] == 'failed'
    resumed = authorize(saved(store, work))
    side.dialogue.matrix.joined_members = AsyncMock(return_value=[])
    model.chat.reset_mock()
    outcome, record = asyncio.run(side.turn(resumed))
    assert outcome != 'ended'
    assert 'DialogueDenied' in record['error']
    model.chat.assert_not_called()
