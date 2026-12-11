"""Explicit fake owner provisioning for runtime scenarios; never production authority.

Fixture configuration names the baseline to provision on a new fake store. The
runtime never reads those names. Restarts retain that store's grants/revocations.
Grant-store authorization is tested separately against PostgreSQL and real roles.
"""
from inside.runtime import Inside
from inside.extensions import definition_sha256


def provision_inside(cfg, matrix, being, model, state_path, **kwargs):
    from tests.harness.notebook import provision
    cfg = provision(cfg, matrix)
    memory = kwargs.get('memory')
    if isinstance(getattr(memory, 'fixtures', None), dict):
        room = cfg['notebook']['room']
        memory.fixtures.setdefault('rooms', {})[room] = {'members': [matrix.user_id, cfg['notebook']['indexer']], 'events': []}
        original_search = memory.search
        def search(query, count, scope, *, operation):
            if scope == {'room_id': room}:
                return {'found': [], 'rooms': {room: 'Notebook'}, 'indexed': 0}
            return original_search(query, count, scope, operation=operation)
        memory.search = search
    if 'wake' not in vars(model) and not callable(getattr(type(model), 'wake', None)):
        from inside.gate import evaluate
        receipts = {}
        def wake(operation, gate, message):
            if operation not in receipts:
                receipts[operation] = {**evaluate(gate['settings'], message), 'call_id': len(receipts)+1,
                                       'gate_revision': gate['revision']}
            return receipts[operation]
        model.wake = wake
    side = Inside(cfg, matrix, being, model, state_path, **kwargs)
    if being.grants is None:
        names = cfg['tool_grants']
        definitions = {t['function']['name']: t for t in side.tools}
        if len(set(names)) != len(names) or set(names) - definitions.keys():
            raise ValueError('fixture baseline names unknown or duplicate tools')
        being.grants = [{'grant_id': i + 1, 'tool': name,
                         'definition_sha256': definition_sha256(definitions[name]),
                         'proposal_id': '0'*64, 'expires_at': None}
                        for i, name in enumerate(names)]
    return side
