import asyncio
from unittest.mock import AsyncMock, Mock
import pytest
from history.memory_modes import read
from tests.test_inside_turns import FakeMatrix,ROOM
from tests.harness.memory import MemoryAccess


def run(args,matrix=None,memory=None,store=None):
    matrix=matrix or FakeMatrix()
    return asyncio.run(read(matrix,store,memory or MemoryAccess(matrix.user_id),args))


def test_exact_event_and_literal_page_preserve_source_access():
    matrix=FakeMatrix()
    value=run({'mode':'span','count':2,'scope':{'room_id':ROOM},'event_id':'$old'},matrix)
    assert value['found'][0]['event_id']=='$old'
    assert value['rooms']=={ROOM:None}
    matrix.page=AsyncMock(return_value={'messages':[matrix.msg('$one','exact words')],'earlier':'next'})
    value=run({'mode':'literal','count':2,'scope':{'room_id':ROOM},'query':'exact'},matrix)
    assert value['matches'][0]['event_id']=='$one' and value['earlier']=='next'


def test_span_pages_and_whole_threads_keep_old_capabilities():
    matrix=FakeMatrix()
    matrix.page=AsyncMock(return_value={'messages':[matrix.msg('$one','x')],'earlier':'next'})
    value=run({'mode':'span','count':2,'scope':{'room_id':ROOM},'before':'old'},matrix)
    matrix.page.assert_awaited_once_with(ROOM,'old',2)
    assert value['earlier']=='next'
    value=run({'mode':'span','count':2,'scope':{'room_id':ROOM,'thread':'$1'}},matrix)
    assert [m['event_id'] for m in value['found']]==['$1','$t2']


def test_exact_read_cannot_bypass_current_authority():
    matrix=FakeMatrix();matrix.event=AsyncMock()
    memory=MemoryAccess(matrix.user_id)
    def denied(room):raise PermissionError('revoked')
    memory.access=denied
    with pytest.raises(PermissionError):run({'mode':'span','count':1,'scope':{'room_id':ROOM},'event_id':'$old'},matrix,memory)
    matrix.event.assert_not_awaited()


def test_summary_expansion_opens_one_level_at_a_time():
    from tests.test_history_sources import store
    matrix=FakeMatrix()
    parent=run({'mode':'span','count':10,'scope':{'room_id':ROOM},'summary_id':2},matrix,store=store())
    child=parent['sources'][0]['open']
    assert child['summary_id']==1
    raw=run(child,matrix,store=store())
    assert [item['source']['event_id'] for item in raw['sources']]==['$a','$b']


def test_revocation_during_read_discards_result():
    matrix=FakeMatrix();memory=MemoryAccess(matrix.user_id)
    memory.access=Mock(side_effect=[
        {'as':matrix.user_id,'room_id':ROOM},PermissionError('revoked during read')])
    with pytest.raises(PermissionError,match='revoked during read'):
        run({'mode':'span','count':1,'scope':{'room_id':ROOM},'event_id':'$old'},matrix,memory)


@pytest.mark.parametrize('args',[
    {'mode':'meaning','query':'x','event_id':'$x'},
    {'mode':'span','count':1,'scope':{'room_id':ROOM},'query':'x'},
    {'mode':'literal','count':1,'scope':{'room_id':ROOM},'query':'x','summary_id':1},
    {'mode':'span','count':1,'scope':{'room_id':ROOM},'event_id':'$x','before':'next'},
])
def test_modes_do_not_silently_ignore_incompatible_selectors(args):
    with pytest.raises(ValueError):run(args)


def test_release_sql_matches_tool_definition_and_send_matrix_is_unchanged():
    from pathlib import Path
    from inside.memory_tool import SEARCH_MEMORY
    from inside.extensions import definition_sha256
    from inside.runtime import TOOLS
    root=Path(__file__).resolve().parents[1]
    for being in ('prime','e2e_inside'):
        text=(root/'deploy/memory-read-modes'/f'grant_{being}.sql').read_text()
        assert definition_sha256(SEARCH_MEMORY) in text
        assert 'being.propose_tool' in text and 'being.owner_grant' in text
    send=next(t for t in TOOLS if t['function']['name']=='send_matrix')
    assert definition_sha256(send)=='28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295'
