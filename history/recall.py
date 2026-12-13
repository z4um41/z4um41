"""Bounded passive recall for owned reference sides, using the existing memory API.

Configuration names explicit search scopes, not new authority. The memory API
still checks access on every request. No model synthesizes search queries here.
"""
from datetime import datetime, timezone
import copy
import json

from client.client import memory_operation_id
from history.graph import (
    DEFAULT_DECAY,
    DEFAULT_EDGES_PER_CHUNK,
    DEFAULT_HOPS,
    PassiveMemoryGraph,
    SurpriseGate,
)


def validate(config):
    if config is None:
        return
    if not isinstance(config, dict):
        raise ValueError('passive_memory must be an object')
    if config.get('source') == 'own-dialogue':
        if set(config) != {'source', 'query_chars', 'count'}:
            raise ValueError('own-dialogue passive_memory requires source, query_chars and count only')
        for key in ('query_chars', 'count'):
            if type(config[key]) is not int or config[key] < 1:
                raise ValueError(f'passive_memory {key} must be a positive integer')
        return
    if set(config) != {'query_chars', 'count', 'scopes'}:
        raise ValueError('passive_memory requires query_chars, count and scopes')
    for key in ('query_chars', 'count'):
        if type(config[key]) is not int or config[key] < 1:
            raise ValueError(f'passive_memory {key} must be a positive integer')
    if not isinstance(config['scopes'], list) or not config['scopes']:
        raise ValueError('passive_memory requires explicit nonempty scopes')
    seen = set()
    for scope in config['scopes']:
        if not isinstance(scope, dict) or set(scope) - {'room_id', 'thread', 'sender'}:
            raise ValueError('invalid passive memory scope')
        if not isinstance(scope.get('room_id'), str) or not scope['room_id'].startswith('!'):
            raise ValueError('each passive scope requires an explicit Matrix room')
        for key, prefix in (('thread', '$'), ('sender', '@')):
            if key in scope and not (key == 'thread' and scope[key] is None):
                if not isinstance(scope[key], str) or not scope[key].startswith(prefix):
                    raise ValueError(f'invalid passive memory {key}')
        identity = json.dumps(scope, sort_keys=True)
        if identity in seen:
            raise ValueError('duplicate passive memory scope')
        seen.add(identity)


def retrieve(memory, events, config, *, operation: str = None, dialogue_history=None,
             dialogue_identity: str = None, dialogue_speakers=None, strict=False):
    validate(config)
    if config is None:
        return {'status': 'not_configured', 'reason': 'No passive_memory scopes configured', 'searches': []}
    if memory is None:
        raise ValueError('passive_memory is configured without a memory client')
    if not isinstance(operation, str) or not operation:
        raise ValueError('passive_memory retrieval needs a stable work identity')
    incoming = []
    for event in events:
        item = {key: copy.deepcopy(event[key]) for key in
                ('kind', 'source_key', 'room_id', 'event_id', 'sender', 'body', 'observations') if key in event}
        incoming.append(item)
    text = json.dumps(incoming, ensure_ascii=False, sort_keys=True)
    query = text[:config['query_chars']]
    result = {'status': 'ok', 'kind': 'recalled_history_not_new_observation',
              'query': query, 'query_source': 'serialized incoming records; no inference',
              'omitted_query_chars': max(0, len(text) - len(query)),
              'settings': copy.deepcopy(config), 'searches': []}
    if config.get('source') == 'own-dialogue':
        search = {'scope': {'source': 'own-dialogue'}, 'retrieved_at': datetime.now(timezone.utc).isoformat()}
        try:
            if not isinstance(dialogue_history, list) or not isinstance(dialogue_identity, str):
                raise ValueError('own-dialogue passive recall requires the signed side identity and store history')
            if (not isinstance(dialogue_speakers, dict) or set(dialogue_speakers) != {'inside', 'outside'}
                    or any(not isinstance(v, str) or not v for v in dialogue_speakers.values())):
                raise ValueError('own-dialogue passive recall requires both configured dialogue identities')
            indexed = memory.index_dialogue()
            if (not isinstance(indexed, dict) or indexed.get('as') != dialogue_identity
                    or indexed.get('source') != 'own-dialogue' or type(indexed.get('stored_chunks')) is not int
                    or indexed['stored_chunks'] < 0):
                raise ValueError('own-dialogue indexing response differs from the authenticated source')
            excluded = [e['event_id'] for e in events if isinstance(e.get('event_id'), str)
                        and e['event_id'].startswith('$dialogue-')]
            found = memory.search_dialogue(query, config['count'], operation=memory_operation_id(
                operation, 'own-dialogue-search'), exclude_event_ids=excluded)
            if (not isinstance(found, dict) or found.get('as') != dialogue_identity
                    or found.get('source') != 'own-dialogue' or not isinstance(found.get('found'), list)
                    or len(found['found']) > config['count'] or type(found.get('indexed')) is not int
                    or found['indexed'] < 0):
                raise ValueError('own-dialogue memory response exceeds or differs from its authorized scope')
            matches = []
            history_by_id = {m['event_id']: m for m in dialogue_history}
            for match in found['found']:
                if (not isinstance(match, dict) or not isinstance(match.get('event_id'), str)
                        or not match['event_id'].startswith('$dialogue-')
                        or match['event_id'] in excluded or match.get('sender') not in dialogue_speakers.values()
                        or not isinstance(match.get('sent_at'), str) or not isinstance(match.get('text'), str)):
                    raise ValueError('own-dialogue match lacks valid source provenance')
                source = history_by_id.get(match['event_id'])
                if source is None:
                    raise ValueError('own-dialogue result names a message outside the current stored history')
                expected_sender = dialogue_speakers.get(source['speaker'])
                expected_time = datetime.fromisoformat(source['sent_at']).replace(microsecond=0)
                try:
                    returned_time = datetime.fromisoformat(match['sent_at'].replace('Z', '+00:00')).replace(microsecond=0)
                except ValueError as error:
                    raise ValueError('own-dialogue result has invalid timestamp provenance') from error
                if (match['sender'] != expected_sender or returned_time != expected_time
                        or not match['text'] or match['text'] not in source['body']):
                    raise ValueError('own-dialogue result differs from its stored source message')
                matches.append(copy.deepcopy(match))
            search.update(status='ok', matches=matches,
                          source_retrieval=[{'event_id': m['event_id']} for m in matches],
                          indexed_chunks=found.get('indexed'))
        except Exception as error:
            if strict:
                raise
            result['status'] = 'error'
            search.update(status='error', error_type=type(error).__name__, error=str(error))
        result['searches'].append(search)
        return result
    for scope in config['scopes']:
        search = {'scope': copy.deepcopy(scope), 'retrieved_at': datetime.now(timezone.utc).isoformat()}
        try:
            found = memory.search(query, config['count'], scope,
                                  operation=memory_operation_id(operation, scope))
            matches = found['found']
            if not isinstance(matches, list) or len(matches) > config['count']:
                raise ValueError('memory response exceeds requested match bound')
            for match in matches:
                if any(match.get(k) != v for k, v in scope.items()):
                    raise ValueError('memory response contains an out-of-scope match')
                if any(key not in match for key in ('room_id', 'event_id', 'sender', 'sent_at', 'text')):
                    raise ValueError('memory match lacks provenance')
            search.update(status='ok', matches=copy.deepcopy(matches),
                          source_retrieval=[{'room_id': m['room_id'], 'event_id': m['event_id']} for m in matches])
        except Exception as error:
            if strict:
                raise
            # A failure is visible in situation, never represented as empty success.
            # Reject the whole response before any potentially out-of-scope text enters context.
            result['status'] = 'error'
            search.update(status='error', error_type=type(error).__name__, error=str(error))
        result['searches'].append(search)
    return result


def graph_retrieve(
    graph: PassiveMemoryGraph,
    searcher_id: str,
    events,
    *,
    tier: str = 'shared',
    owner_being: str = None,
    hops: int = DEFAULT_HOPS,
    edges_per_chunk: int = DEFAULT_EDGES_PER_CHUNK,
    decay: float = DEFAULT_DECAY,
    edge_kinds=None,
    record_context: bool = True,
):
    """Run incremental passive-graph recall over a searcher's visible graph.

    Accepts either raw event/chunk ID strings or event dicts carrying 'chunk_id'
    or 'event_id'. Returns a JSON-serializable passive-memory payload marked as
    recalled history, preserving full backward compatibility with retrieve().
    """
    if not isinstance(graph, PassiveMemoryGraph):
        raise TypeError('graph_retrieve requires a PassiveMemoryGraph instance')
    event_ids = []
    for item in events:
        if isinstance(item, str):
            event_ids.append(item)
        elif isinstance(item, dict):
            ref = item.get('chunk_id') or item.get('event_id')
            if isinstance(ref, str) and ref:
                event_ids.append(ref)
        else:
            raise ValueError('each event must be an ID string or a dict with chunk_id/event_id')

    wake_result = graph.wake(
        searcher_id,
        event_ids,
        tier=tier,
        owner_being=owner_being,
        hops=hops,
        edges_per_chunk=edges_per_chunk,
        decay=decay,
        edge_kinds=edge_kinds,
        record_context=record_context,
    )
    payload = wake_result.to_dict()
    return {
        'status': 'ok',
        'kind': 'recalled_history_not_new_observation',
        'query_source': 'passive_memory_graph_walk; no inference',
        'retrieved_at': datetime.now(timezone.utc).isoformat(),
        **payload,
        'matches': payload['walk']['results'],
    }
