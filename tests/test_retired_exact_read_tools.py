import asyncio
import pytest
from copy import deepcopy
from unittest.mock import AsyncMock

from tests.test_inside_turns import MESSAGE, call
from inside.runtime import TOOLS
from inside.extensions import definition_sha256


def test_send_definition_unchanged_and_retired_tool_absent():
    definitions = {t['function']['name']: t for t in TOOLS}
    assert not {'read_matrix', 'search_matrix', 'read_summary'}.intersection(definitions)
    assert definition_sha256(definitions['search_memory']) == 'aba32c6e069d976df9956412b5180e7efcf3083120cd272395577e3bff63c15f'
    assert definition_sha256(definitions['send_matrix']) == '28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295'


@pytest.mark.parametrize('name', ['read_matrix', 'search_matrix', 'read_summary'])
def test_saved_retired_call_fails_without_model_tools_or_notebook(tmp_path, name):
    from tests.test_inside_turns import CFG, FakeMatrix, FakeBeing, FakeModel
    from tests.harness.grants import provision_inside
    from tests.harness.memory import MemoryAccess
    cfg = deepcopy(CFG)
    cfg['self_file'] = str(tmp_path/'self.json')
    from agent_context import SelfDescription
    SelfDescription(cfg['self_file'], cfg['being'], 'inside').initialize('Test self')
    matrix, store, model = FakeMatrix(), FakeBeing(), FakeModel([])
    side = provision_inside(cfg, matrix, store, model, tmp_path/'state.json', memory=MemoryAccess(matrix.user_id))
    store.enqueue('matrix:$pending', 'matrix', {'kind': 'matrix', **MESSAGE})
    work = store.claim(side.owner, 0)
    decision = {'role': 'assistant', **call(name, room_id='!historical:example')['message']}
    decision['content'] = 'Unpublished saved text'
    work['messages'] = [decision]
    original = deepcopy(work)
    side._run_tool = AsyncMock(side_effect=AssertionError('pending tool ran'))
    outcome, record = asyncio.run(side.turn(work))
    assert outcome == 'failed' and record['outcome'] == 'failed'
    assert f'Saved pending {name}' in record['error']
    assert work == original and not model.seen and not matrix.sent
    assert not matrix.notebook_messages
    side._run_tool.assert_not_awaited()


def test_grant_migrations_preserve_other_grants_and_revocation_history():
    import shutil
    import pytest
    from pathlib import Path
    from rehearsal.cluster import Cluster
    if not shutil.which('initdb'):
        pytest.skip('PostgreSQL required')
    root = Path(__file__).resolve().parents[1]
    cluster = Cluster()
    try:
        cluster.models()
        cluster.being('prime')
        # The full fixture already ran 017 on an empty store. Seed a pre-upgrade
        # grant set, then replay the migration after removing its test ledger row.
        cluster.psql("DELETE FROM being.migrations WHERE name='018_retire_exact_reads';"
            "SELECT being.owner_grant('test',being.propose_tool('test','inside',tool,repeat('a',64),'test',NULL,true,'test'),tool,'test','test','test') "
            "FROM (VALUES ('read_matrix'),('read_summary'),('search_matrix'),('send_matrix')) t(tool);", database='prime')
        cluster.psql((root/'beings/prime/db/018_retire_exact_reads.sql').read_text(), database='prime')
        assert cluster.psql("SELECT tool||':'||(revoked_at IS NOT NULL)::text FROM being.tool_grants ORDER BY tool",database='prime').splitlines() == ['read_matrix:true','read_summary:true','search_matrix:true','send_matrix:false']
        for name in ('001_service_role','005_outside_identity','006_being_registry','007_conversation_birth','009_shared_inside_store'):
            cluster.psql((root/'api/db'/f'{name}.sql').read_text(), database='zaum_models')
        cluster.psql("INSERT INTO api.beings(being,inside,outside,room,indexer,registered_by) VALUES ('child','@child:test','@zaum-outside-child:test','!pair:test','@index:test','test');"
            "INSERT INTO being.tool_proposals(id,installation,being,side,tool,definition_sha256,purpose,no_expiry,proposed_by) "
            "SELECT being.proposal_id('test','child','inside',tool,repeat('a',64),'test',NULL,true),'test','child','inside',tool,repeat('a',64),'test',true,'test' FROM (VALUES ('read_matrix'),('read_summary'),('search_matrix'),('send_matrix')) t(tool);"
            "INSERT INTO being.tool_grants(being,proposal_id,tool,definition_sha256,operation,granted_by,surface,reason) "
            "SELECT being,id,tool,definition_sha256,tool,'test','test','test' FROM being.tool_proposals;", database='zaum_models')
        cluster.psql((root/'api/db/014_retire_exact_reads.sql').read_text(),database='zaum_models')
        assert cluster.psql("SELECT tool||':'||(revoked_at IS NOT NULL)::text FROM being.tool_grants ORDER BY tool",database='zaum_models').splitlines() == ['read_matrix:true','read_summary:true','search_matrix:true','send_matrix:false']
        for db in ('prime','zaum_models'):
            assert cluster.psql("SELECT revoked_by||':'||revoke_reason FROM being.tool_grants WHERE tool='read_matrix'",database=db).strip() == 'the human:Exact Matrix reads use search_memory'
    finally:
        cluster.stop()
