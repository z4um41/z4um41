"""The real Matrix adapter checks one room, freshly, and distinguishes denial from outage."""
import tempfile
import unittest
from pathlib import Path

import httpx

from dialogue import DialogueDenied, MatrixDialogue
from inside.matrix import Matrix, MatrixError


class MembershipHTTPTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.members = ['@in:example', '@out:example']
        self.status = 200
        self.requests = []
        self.matrix = Matrix('https://matrix.invalid', 'fixture-only', '@in:example')
        await self.matrix.http.aclose()
        def serve(request):
            self.requests.append(request)
            return httpx.Response(self.status, json={'joined': {m: {} for m in self.members}})
        self.matrix.http = httpx.AsyncClient(base_url='https://matrix.invalid', transport=httpx.MockTransport(serve))
        self.addAsyncCleanup(self.matrix.http.aclose)
        self.dialogue = MatrixDialogue(self.matrix, room_id='!private:example', inside_id='@in:example',
                                       outside_id='@out:example', allowed_members=self.members,
                                       stop_path=Path(self.directory.name) / 'stop.json')

    async def test_one_scoped_request_per_check_and_new_member_is_not_cached(self):
        await self.dialogue.check_membership()
        self.members.append('@stranger:example')
        with self.assertRaisesRegex(DialogueDenied, 'unauthorized member'):
            await self.dialogue.check_membership()
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.path, '/_matrix/client/v3/rooms/!private:example/joined_members')
        self.assertIsNotNone(self.dialogue.stopped())

    async def test_forbidden_persists_stop_but_server_failure_does_not_claim_revocation(self):
        self.status = 503
        with self.assertRaises(MatrixError):
            await self.dialogue.check_membership()
        self.assertIsNone(self.dialogue.stopped())
        self.status = 403
        with self.assertRaisesRegex(DialogueDenied, 'access was denied'):
            await self.dialogue.check_membership()
        self.assertIsNotNone(self.dialogue.stopped())
        self.status = 200
        with self.assertRaisesRegex(DialogueDenied, 'pending owner recovery'):
            await self.dialogue.check_membership()
        self.assertEqual(len(self.requests), 2)

    async def test_missing_peer_still_stops(self):
        self.members.remove('@out:example')
        with self.assertRaisesRegex(DialogueDenied, 'no longer a joined member'):
            await self.dialogue.check_membership()
        self.assertIsNotNone(self.dialogue.stopped())
