"""Deterministic Matrix import content; operational mappings contain IDs and hashes only."""
import copy
import hashlib
import json


def fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def content(row, being, room, mapping):
    def translated(value):
        if isinstance(value, dict):
            return {k: translated(v) for k, v in value.items()}
        if isinstance(value, list):
            return [translated(v) for v in value]
        if isinstance(value, str) and value.startswith('$dialogue-'):
            return mapping[value]
        if value == f'!dialogue:{being}.zaum':
            return room
        return value
    result = {'msgtype': 'm.text', 'body': row['body'], 'zaum.import': {
        'being': being, 'old_event_id': '$dialogue-' + str(row['id']),
        'sha256': fingerprint(row), 'created_at': row['created_at'], 'seq': row['seq'],
        'session_id': row.get('session_id'), 'transaction_id': row.get('transaction_id'),
        'refs': copy.deepcopy(row.get('refs'))}}
    if row.get('reply_to') is not None:
        result['m.relates_to'] = {'m.in_reply_to': {'event_id': mapping['$dialogue-' + str(row['reply_to'])]}}
    for old, new in [('sources', 'zaum.dialogue_sources'), ('funding', 'zaum.request_funding')]:
        if row.get(old) is not None:
            result[new] = translated(row[old])
    return result
