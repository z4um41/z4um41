"""Explicit test-only memory authorization adapter; no service or embedding calls.

Fixtures using this adapter grant their own Matrix identity access to fixture rooms.
Revocation/security cases replace access with a refusal or use the real HTTP API.
"""
class MemoryAccess:
    def __init__(self, matrix_id):
        self.matrix_id = matrix_id
        self.requests = []

    def access(self, room_id):
        self.requests.append(room_id)
        return {'as': self.matrix_id, 'room_id': room_id}

    def search(self, query, count, scope, *, operation):
        return {'as': self.matrix_id, 'query': query, 'scope': scope, 'rooms': {scope['room_id']: 'Fixture'}, 'found': [], 'indexed': 0}
