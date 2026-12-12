"""Memory tool declaration; changes require an owner grant for this digest."""
SEARCH_MEMORY = {'type': 'function', 'function': {
    'name': 'search_memory',
    'description': ('Read authorized memory. meaning ranks indexed passages by similarity; query-only calls keep this meaning. '
        'literal searches one room history page for a case-sensitive substring; span reads a room page, whole thread, '
        'exact event or one level of a summary. Exact modes require count (1–100) and scope.room_id. '
        'before is the returned earlier cursor; an empty page does not prove older history has no matches. '
        'summary_id with its room/thread opens a summary shown in context. Meaning count uses the installation search_count when omitted. '
        'Results identify source rooms and events. Current membership and memory grants govern access.'),
    'parameters': {'type': 'object', 'additionalProperties': False, 'properties': {
        'mode': {'type': 'string', 'enum': ['meaning', 'literal', 'span']},
        'query': {'type': 'string'}, 'count': {'type': 'integer', 'minimum': 1},
        'scope': {'type': 'object', 'additionalProperties': False, 'properties': {
            'room_id': {'type': 'string'}, 'thread': {'type': ['string', 'null']}, 'sender': {'type': 'string'}}},
        'before': {'type': 'string'}, 'event_id': {'type': 'string'},
        'summary_id': {'type': 'integer', 'minimum': 1}}}}}
