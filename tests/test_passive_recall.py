from unittest.mock import Mock
import pytest
from history.recall import retrieve, validate

CONFIG = {'query_chars': 200, 'count': 2, 'scopes': [{'room_id': '!private:example'}, {'room_id': '!shared:example'}]}
OWN_DIALOGUE = {'source': 'own-dialogue', 'query_chars': 200, 'count': 2}
EVENTS = [{'kind': 'dialogue', 'event_id': '$new', 'body': 'A high aircraft count'}]
STORE_HISTORY = [{'event_id': '$dialogue-1', 'speaker': 'inside', 'sent_at': '2026-11-01T00:00:00+00:00',
                  'body': 'Earlier receiver issue.'},
                 {'event_id': '$dialogue-2', 'speaker': 'outside', 'sent_at': '2026-11-02T00:00:00+00:00',
                  'body': 'Current receiver report.'}]
STORE_EVENTS = [{'kind': 'dialogue', 'event_id': '$dialogue-2', 'body': 'Current receiver report.'}]


def match(room):
    return {'room_id': room, 'event_id': '$old', 'sender': '@skywatch:example',
            'sent_at': '2026-11-01T00:00:00Z', 'text': 'An older investigation', 'thread': None}


def test_passive_recall_has_provenance_and_source_links_without_inference():
    memory = Mock()
    memory.search.side_effect = lambda q, count, scope, *, operation: {'found': [match(scope['room_id'])]}
    result = retrieve(memory, EVENTS, CONFIG, operation='work-1')
    assert result['status'] == 'ok'
    assert result['kind'] == 'recalled_history_not_new_observation'
    assert '$new' in result['query']
    assert len(result['searches']) == 2
    operations = [c.kwargs['operation'] for c in memory.search.call_args_list]
    assert operations[0] != operations[1]
    retrieve(memory, EVENTS, CONFIG, operation='work-1')
    assert operations == [c.kwargs['operation'] for c in memory.search.call_args_list[2:]]
    for item in result['searches']:
        assert item['matches'][0]['sent_at'] == '2026-11-01T00:00:00Z'
        assert item['source_retrieval'] == [{'room_id': item['scope']['room_id'], 'event_id': '$old'}]
    assert memory.search.call_count == 4


def test_empty_failure_and_unconfigured_are_distinct():
    memory = Mock()
    memory.search.side_effect = [{'found': []}, RuntimeError('embedding unavailable')]
    result = retrieve(memory, EVENTS, CONFIG, operation='work-1')
    assert result['status'] == 'error'
    assert result['searches'][0]['matches'] == []
    assert result['searches'][1]['status'] == 'error'
    assert 'matches' not in result['searches'][1]
    assert result['searches'][1]['error'] == 'embedding unavailable'
    assert retrieve(None, EVENTS, None)['status'] == 'not_configured'


def test_query_bound_is_explicit_and_settings_are_visible():
    memory = Mock(search=Mock(return_value={'found': []}))
    config = {**CONFIG, 'query_chars': 10}
    result = retrieve(memory, EVENTS, config, operation='work-1')
    assert len(result['query']) == 10 and result['omitted_query_chars'] > 0
    assert result['settings']['query_chars'] == 10


def test_mismatched_response_is_not_shown_as_recalled_content():
    memory = Mock(search=Mock(return_value={'found': [match('!secret:example')]}))
    result = retrieve(memory, EVENTS, CONFIG, operation='work-1')
    assert result['status'] == 'error'
    assert 'An older investigation' not in str(result)
    assert all('matches' not in item for item in result['searches'])


def test_explicit_scopes_and_client_are_required():
    with pytest.raises(ValueError):
        validate({**CONFIG, 'scopes': [{}]})
    with pytest.raises(ValueError):
        retrieve(None, EVENTS, CONFIG, operation='work-1')


def test_own_dialogue_passive_recall_indexes_store_and_excludes_the_waking_message():
    memory = Mock(index_dialogue=Mock(return_value={'as': 'skywatch:outside', 'source': 'own-dialogue',
                                                    'stored_chunks': 1}),
                  search_dialogue=Mock(return_value={'as': 'skywatch:outside', 'source': 'own-dialogue',
                                                    'indexed': 3, 'found': [{
                                                        'event_id': '$dialogue-1', 'sender': 'skywatch:inside',
                                                        'sent_at': '2026-11-01T00:00:00+00:00',
                                                        'text': 'Earlier receiver issue.'}]}))
    result = retrieve(memory, STORE_EVENTS, OWN_DIALOGUE, operation='work-1', dialogue_history=STORE_HISTORY,
                      dialogue_identity='skywatch:outside',
                      dialogue_speakers={'inside': 'skywatch:inside', 'outside': 'skywatch:outside'})
    assert result['status'] == 'ok'
    memory.index_dialogue.assert_called_once_with()
    memory.search_dialogue.assert_called_once()
    args, kwargs = memory.search_dialogue.call_args
    assert args[1] == 2 and kwargs['exclude_event_ids'] == ['$dialogue-2']
    assert result['searches'][0]['source_retrieval'] == [{'event_id': '$dialogue-1'}]


@pytest.mark.parametrize('bad', [
    {'source': 'own-dialogue', 'query_chars': 200, 'count': 2, 'scopes': [{'room_id': '!other:example'}],
     'dialogue': 'prime'},
    {'source': 'own-dialogue', 'query_chars': 0, 'count': 2},
])
def test_own_dialogue_config_cannot_select_another_memory_scope(bad):
    with pytest.raises(ValueError):
        validate(bad)


def test_own_dialogue_recall_rejects_cross_identity_or_waking_message_matches():
    for match, identity in [({'event_id': '$dialogue-3', 'sender': 'skywatch:inside', 'sent_at': 'now',
                              'text': 'outside'}, 'skywatch:outside'),
                           ({'event_id': '$new', 'sender': 'skywatch:inside', 'sent_at': 'now',
                             'text': 'current'}, 'skywatch:outside'),
                           ({'event_id': '$dialogue-1', 'sender': 'prime:inside', 'sent_at': 'now',
                             'text': 'other being'}, 'skywatch:outside'),
                           ({'event_id': '$dialogue-1', 'sender': 'skywatch:inside', 'sent_at': 'now',
                             'text': 'cross'}, 'prime:outside')]:
        memory = Mock(index_dialogue=Mock(return_value={'as': 'skywatch:outside', 'source': 'own-dialogue',
                                                        'stored_chunks': 0}),
                      search_dialogue=Mock(return_value={'as': identity, 'source': 'own-dialogue',
                                                         'found': [match]}))
        result = retrieve(memory, STORE_EVENTS, OWN_DIALOGUE, operation='work-1', dialogue_history=STORE_HISTORY,
                          dialogue_identity='skywatch:outside',
                          dialogue_speakers={'inside': 'skywatch:inside', 'outside': 'skywatch:outside'})
        assert result['status'] == 'error'
        assert 'text' not in str(result)
