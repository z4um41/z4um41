"""Explicit in-memory registry for HTTP tests; production always reads Postgres."""
from api.beings import Registry


class StaticRegistry(Registry):
    def __init__(self, identities, pairs=None):
        self.mapping = identities
        self.registered_pairs = pairs or {}

    async def identities(self):
        return dict(self.mapping)

    async def pairs(self):
        return dict(self.registered_pairs)
