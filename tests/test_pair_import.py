from api.pair_import import content, fingerprint


def test_import_preserves_source_time_and_translates_reply_and_source_links():
    row = dict(id=2, seq=2, created_at='2026-11-01T00:00:00+00:00', speaker='inside', body='text',
               reply_to=1, sources=[{'room_id': '!dialogue:prime.zaum', 'event_id': '$dialogue-1'}],
               funding={'request_ref': 'work:1', 'task_sha256': 'digest'}, refs={'archive': 'x'})
    result = content(row, 'prime', '!new', {'$dialogue-1': '$new'})
    assert result['body'] == 'text'
    assert result['zaum.import']['created_at'] == row['created_at']
    assert result['zaum.import']['sha256'] == fingerprint(row)
    assert result['zaum.import']['refs'] == {'archive': 'x'}
    assert result['m.relates_to']['m.in_reply_to']['event_id'] == '$new'
    assert result['zaum.dialogue_sources'] == [{'room_id': '!new', 'event_id': '$new'}]
    assert result['zaum.request_funding'] == row['funding']


def test_summary_migration_preserves_hierarchy_and_is_resumable(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    import json
    import shutil
    import pytest
    from rehearsal.cluster import Cluster
    if not shutil.which('initdb'):
        pytest.skip('PostgreSQL tools required')
    spec = importlib.util.spec_from_file_location('importer', Path(__file__).resolve().parents[1] / 'deploy/matrix-pair/import_history.py')
    importer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(importer)
    cluster = Cluster()
    try:
        cluster.models()
        cluster.being('prime')
        cluster.psql("INSERT INTO being.summaries(side,scope,level,covers,text) VALUES "
            "('inside','matrix:room:!dialogue:prime.zaum',0,'[\"$dialogue-1\"]','base'),"
            "('inside','matrix:room:!dialogue:prime.zaum',1,'[\"1\"]','upper'),"
            "('outside','matrix:room:!dialogue:prime.zaum',0,'[\"$dialogue-1\"]','outside');", database='prime')
        # Exercise the production psql flags, including command-tag suppression.
        # Replace only sudo/connection details with the disposable cluster.
        command = importer.command
        def local_command(args, **kwargs):
            assert args[:4] == ['sudo', '-u', 'postgres', 'psql']
            return command(['psql', '-h', str(cluster.sock), '-U', 'postgres', *args[4:]], **kwargs)
        monkeypatch.setattr(importer, 'command', local_command)
        importer.migrate_summaries(tmp_path, '!pair:test', {'$dialogue-1': '$new'})
        importer.migrate_summaries(tmp_path, '!pair:test', {'$dialogue-1': '$new'})
        rows = json.loads(cluster.psql("SELECT json_agg(s ORDER BY level) FROM being.summaries s WHERE scope='matrix:room:!pair:test'", database='prime'))
        assert len(rows) == 2
        assert rows[0]['covers'] == ['$new']
        assert rows[1]['covers'] == [str(rows[0]['id'])]
        outside = json.loads((tmp_path / 'outside-summaries.json').read_text())
        assert outside[0]['text'] == 'outside' and outside[0]['covers'] == ['$new']
    finally:
        cluster.stop()


def test_imported_events_are_not_new_work_but_new_arrivals_still_wake():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock, patch
    from inside.runtime import Inside
    raw = [{'event_id': '$historical', 'content': {'zaum.import': {'old_event_id': '$dialogue-1'}}},
           {'event_id': '$new', 'content': {'body': 'new'}}]
    accepted = {'source_key': 'matrix:$new', 'kind': 'dialogue', 'event_id': '$new'}
    side = SimpleNamespace(cfg={"being": "another"}, matrix=SimpleNamespace(imported_events=AsyncMock(return_value={'$historical'})),
        dialogue=SimpleNamespace(room_id='!pair', receive=AsyncMock(return_value=accepted)),
        being=SimpleNamespace(enqueue=Mock()))
    with patch('inside.gate.admit', new=AsyncMock(return_value=True)), patch('inside.runtime.room_events', new=AsyncMock(return_value=raw)), patch('inside.notebook.room', new=AsyncMock(return_value='!notebook')):
        asyncio.run(Inside.queue_matrix(side, {'rooms': {'join': {'!pair': {'timeline': {}}}}}, 'before'))
    side.dialogue.receive.assert_awaited_once_with('!pair', raw[1])
    side.being.enqueue.assert_called_once_with('matrix:$new', 'dialogue', accepted)


def test_manifest_uses_configured_being():
    import asyncio
    from unittest.mock import AsyncMock
    from inside.matrix import Matrix
    matrix = object.__new__(Matrix)
    matrix._req = AsyncMock(return_value={'being': 'another', 'events': {'$old': '$new'}})
    assert asyncio.run(matrix.imported_events('!room', 'another')) == {'$new'}
    assert matrix._req.call_args.args[1].endswith('/zaum.history_import/another')
