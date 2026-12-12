from tests.harness.memory import MemoryAccess
import asyncio
from pathlib import Path
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, DONE, MESSAGE, FakeBeing, FakeMatrix, FakeModel


def test_inside_saved_completion_survives_crash_but_does_not_drop_new_input(tmp_path):
    being, matrix, model = FakeBeing(), FakeMatrix(), FakeModel([DONE])
    inside = provision_inside(CFG, matrix, being, model, Path(tmp_path)/'state.json', memory=MemoryAccess((matrix).user_id))
    being.enqueue('matrix:$first', 'matrix', {'kind': 'matrix', **MESSAGE})
    work = being.claim(inside.owner, 0)
    assert asyncio.run(inside.turn(work))[0] == 'ended'
    # No finish acknowledgement: a replacement worker must not infer the same completion again.
    restarted = provision_inside(CFG, matrix, being, model, inside.state_path, memory=MemoryAccess((matrix).user_id))
    retry = being.claim(restarted.owner, 0)
    assert asyncio.run(restarted.turn(retry))[0] == 'ended'
    assert len(model.seen) == 1
    being.enqueue('matrix:$new', 'matrix', {'kind': 'matrix', **MESSAGE, 'event_id': '$new', 'body': 'A new question'})
    model.answers.append(DONE)
    retry = being.claim(restarted.owner, 0)
    assert asyncio.run(restarted.turn(retry))[0] == 'ended'
    assert len(model.seen) == 2
    assert matrix.sent == []


def test_inside_unknown_call_cost_remains_unknown(tmp_path):
    import copy
    from tests.test_inside_turns import call
    unknown = copy.deepcopy(call('update_self', text='Recorded self'))
    unknown['cost_usd'] = None
    being, matrix, model = FakeBeing(), FakeMatrix(), FakeModel([unknown, DONE])
    inside = provision_inside({**CFG, 'repo_dir': str(tmp_path)}, matrix, being, model, Path(tmp_path)/'state.json', memory=MemoryAccess((matrix).user_id))
    being.enqueue('matrix:$cost', 'matrix', {'kind': 'matrix', **MESSAGE})
    work = being.claim(inside.owner, 0)
    outcome, record = asyncio.run(inside.turn(work))
    assert outcome == 'ended'
    assert record['cost_usd'] is None
    assert [step['model']['cost_usd'] for step in record['steps'] if 'model' in step] == [None, DONE['cost_usd']]
