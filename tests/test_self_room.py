import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from inside.self_room import start


def fixture(tmp_path, power=100):
    path=tmp_path/'installation.json'
    path.write_text(json.dumps({'memory': {'matrix_id':'@index:test'}}))
    cfg={'matrix_id':'@inside:test','installation_file':str(path),'self_room':{'room_id':'!self:test','allowed_members':['@inside:test','@owner:test']},'notebook':{'room':'!notes:test','indexer':'@index:test','join_timeout_s':.05}}
    matrix=SimpleNamespace(user_id='@inside:test', active_members=AsyncMock(side_effect=[{'@inside:test':'join','@owner:test':'join'},{'@inside:test':'join','@owner:test':'join','@index:test':'join'}]),
        _req=AsyncMock(return_value={'users':{'@inside:test':power},'invite':50}))
    return cfg,matrix


def test_inside_invites_indexer_once_and_uses_installation_membership(tmp_path):
    cfg,matrix=fixture(tmp_path)
    assert asyncio.run(start(cfg,matrix))=='!self:test'
    assert matrix._req.call_args_list[1].args==('POST','/rooms/%21self%3Atest/invite')
    assert matrix._req.call_args_list[1].kwargs=={'json':{'user_id':'@index:test'}}
    matrix.active_members=AsyncMock(return_value={'@inside:test':'join','@index:test':'join'})
    matrix._req.reset_mock()
    asyncio.run(start(cfg,matrix))
    matrix._req.assert_not_awaited()


def test_insufficient_invite_power_stops_with_exact_power_state(tmp_path):
    cfg,matrix=fixture(tmp_path,0)
    with pytest.raises(PermissionError,match='power_state=.*"invite": 50'):
        asyncio.run(start(cfg,matrix))
    assert matrix._req.await_count==1


def test_existing_invite_is_waited_for_not_issued_twice(tmp_path):
    cfg,matrix=fixture(tmp_path)
    matrix.active_members=AsyncMock(return_value={'@inside:test':'join','@index:test':'invite'})
    with pytest.raises(TimeoutError,match='indexer did not join'):
        asyncio.run(start(cfg,matrix))
    matrix._req.assert_not_awaited()



@pytest.mark.parametrize('members', [
    {'@inside:test':'join','@stranger:test':'invite'},
    {'@inside:test':'join','@stranger:test':'join'},
    {'@inside:test':'leave','@index:test':'join'},
])
def test_unexpected_membership_refuses_before_writing(tmp_path, members):
    cfg,matrix=fixture(tmp_path)
    matrix.active_members=AsyncMock(return_value=members)
    with pytest.raises(PermissionError):
        asyncio.run(start(cfg,matrix))
    matrix._req.assert_not_awaited()


def test_membership_change_during_join_refuses(tmp_path):
    cfg,matrix=fixture(tmp_path)
    matrix.active_members=AsyncMock(side_effect=[
        {'@inside:test':'join','@index:test':'invite'},
        {'@inside:test':'join','@index:test':'join','@stranger:test':'invite'}])
    with pytest.raises(PermissionError,match='membership changed'):
        asyncio.run(start(cfg,matrix))


def test_schedules_accept_installation_indexer_but_no_other_extra_member(tmp_path):
    from inside.runtime import Inside
    cfg,matrix=fixture(tmp_path)
    side=SimpleNamespace(cfg=cfg, matrix=matrix, dialogue=SimpleNamespace(room_id='!pair:test'))
    matrix.joined_rooms=AsyncMock(return_value={'!self:test': {'members': ['@inside:test','@owner:test','@index:test']}})
    assert asyncio.run(Inside._self_room(side))=='!self:test'
    matrix.joined_rooms.return_value['!self:test']['members'].append('@stranger:test')
    with pytest.raises(PermissionError,match='unauthorized member'):
        asyncio.run(Inside._self_room(side))


def test_inside_start_stops_before_work_when_self_room_cannot_invite(tmp_path, monkeypatch):
    from inside.runtime import Inside
    cfg,matrix=fixture(tmp_path,0)
    monkeypatch.setattr('inside.notebook.start',AsyncMock())
    side=SimpleNamespace(cfg=cfg,matrix=matrix,worker=AsyncMock(),schedule_loop=AsyncMock())
    with pytest.raises(PermissionError,match='power_state='):
        asyncio.run(Inside.run(side))
    side.worker.assert_not_awaited()
    side.schedule_loop.assert_not_awaited()
