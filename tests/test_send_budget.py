from copy import deepcopy
from tests.test_inside_turns import CFG,FakeMatrix,FakeBeing,FakeModel,call,DONE,MESSAGE,take,ROOM
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
import runtime_config
from agent_context import SelfDescription


def test_multiple_sends_and_limit_are_durable_tool_results(tmp_path):
    from agent_context import inspect_messages
    cfg=deepcopy(CFG);cfg['tool_grants']=['send_matrix'];cfg['self_file']=str(tmp_path/'self.json')
    SelfDescription(tmp_path/'self.json',cfg['being'],'inside').initialize('Test self')
    matrix,being=FakeMatrix(),FakeBeing()
    calls=[]
    for number in range(3):
        item=call('send_matrix',room_id=ROOM,text=str(number))['message']['tool_calls'][0]
        item['id']='send-'+str(number);calls.append(item)
    model=FakeModel([{'message':{'role':'assistant','content':None,'tool_calls':calls}},DONE])
    settings={**runtime_config.being(cfg['being']),'send_matrix_limit':2}
    side=provision_inside(cfg,matrix,being,model,tmp_path/'state.json',memory=MemoryAccess(matrix.user_id),runtime_settings=settings)
    assert take(side,being,{'kind':'matrix',**MESSAGE})=='ended'
    assert [s[1] for s in matrix.sent]==['0','1']
    saved=being.work[1]
    results=[m for m in saved['messages'] if m['role']=='tool']
    assert [r['status'] for r in results]==['ok','ok','error']
    assert 'send_matrix_limit=2' in results[-1]['content']
    assert 'send_matrix_limit=2' in inspect_messages(model.seen[0])['situation']['turn']['send_matrix']


def test_uncertain_send_retries_reserved_slot_without_second_budget_charge(tmp_path):
    import httpx
    cfg=deepcopy(CFG);cfg['tool_grants']=['send_matrix'];cfg['self_file']=str(tmp_path/'self.json')
    SelfDescription(tmp_path/'self.json',cfg['being'],'inside').initialize('Test self')
    matrix,being=FakeMatrix(),FakeBeing()
    original=matrix.send;first=True
    async def uncertain(*args,**kwargs):
        nonlocal first
        event=await original(*args,**kwargs)
        if first:
            first=False;raise httpx.ConnectError('lost response')
        return event
    matrix.send=uncertain
    model=FakeModel([call('send_matrix',room_id=ROOM,text='only once'),DONE])
    settings={**runtime_config.being(cfg['being']),'send_matrix_limit':1}
    side=provision_inside(cfg,matrix,being,model,tmp_path/'state.json',memory=MemoryAccess(matrix.user_id),runtime_settings=settings)
    assert take(side,being,{'kind':'matrix',**MESSAGE})=='retry'
    assert take(side,being)=='ended'
    assert len(matrix.sent)==1
    assert sum('send_budget' in step for step in being.work[1]['steps'])==1


def test_zero_limit_and_invalid_settings(tmp_path):
    import pytest
    from inside.send_budget import limit
    from inside.runtime import TOOLS
    from inside.extensions import definition_sha256
    for invalid in (True, -1, 1.5, "2", None):
        with pytest.raises(ValueError):
            limit({'send_matrix_limit': invalid})
    with pytest.raises(KeyError):
        limit({})
    assert definition_sha256(next(t for t in TOOLS if t['function']['name']=='send_matrix')) == '28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295'
    cfg=deepcopy(CFG);cfg['tool_grants']=['send_matrix'];cfg['self_file']=str(tmp_path/'self.json')
    SelfDescription(tmp_path/'self.json',cfg['being'],'inside').initialize('Test self')
    matrix,being=FakeMatrix(),FakeBeing()
    model=FakeModel([call('send_matrix',room_id=ROOM,text='blocked'),DONE])
    side=provision_inside(cfg,matrix,being,model,tmp_path/'state.json',memory=MemoryAccess(matrix.user_id),
        runtime_settings={**runtime_config.being(cfg['being']),'send_matrix_limit':0})
    assert take(side,being,{'kind':'matrix',**MESSAGE})=='ended'
    assert not matrix.sent
    assert next(m for m in being.work[1]['messages'] if m['role']=='tool')['status']=='error'


def test_child_setting_migration_preserves_explicit_limits():
    import shutil
    import pytest
    from pathlib import Path
    from rehearsal.cluster import Cluster
    if not shutil.which('initdb'):
        pytest.skip('PostgreSQL required')
    root=Path(__file__).resolve().parents[1]
    cluster=Cluster()
    try:
        cluster.models()
        for name in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store','010_child_processes'):
            cluster.psql((root/'api/db'/f'{name}.sql').read_text(),database='zaum_models')
        cluster.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) SELECT name,'@'||name||':test','@zaum-outside-'||name||':test','!'||name||':test','@memory:test','test' FROM (VALUES ('a'),('b')) n(name);"
            "INSERT INTO api.child_processes(being,run_mode,settings,origin) VALUES ('a','always','{\"runtime\":{\"history_block\":10}}','{}'),('b','always','{\"runtime\":{\"send_matrix_limit\":0,\"history_block\":10}}','{}');",database='zaum_models')
        cluster.psql((root/'api/db/012_send_matrix_limit.sql').read_text(),database='zaum_models')
        assert cluster.psql("SELECT being||':'||(settings#>>'{runtime,send_matrix_limit}')||':'||(settings#>>'{runtime,history_block}') FROM api.child_processes ORDER BY being",database='zaum_models').splitlines()==['a:16:10','b:0:10']
    finally:
        cluster.stop()
