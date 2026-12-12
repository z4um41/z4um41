"""Connect actual runtime offer/dispatch to the grant handler and real-role store."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_context import SelfDescription
from apis.being import app as api
from inside.extensions import definition_sha256
from inside.runtime import Inside
from lifecycle import tool_grants as grants
from tests import test_tool_grants as fixture
from tests.harness.memory import MemoryAccess
from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel


@unittest.skipUnless(fixture.shutil.which('initdb') and fixture.shutil.which('pg_ctl'), 'PostgreSQL tools required')
class RuntimeGrantStoreTest(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixture.ToolGrantsTest.setUpClass.__func__)
    tearDownClass = classmethod(fixture.ToolGrantsTest.tearDownClass.__func__)
    asyncSetUp = fixture.ToolGrantsTest.asyncSetUp
    asyncTearDown = fixture.ToolGrantsTest.asyncTearDown

    async def test_actual_active_grants_control_builtin_offer_and_dispatch(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'self.json'
            SelfDescription(path, 'prime', 'inside').initialize('Before.')
            matrix, store = FakeMatrix(), FakeBeing()
            from tests.harness.notebook import provision
            cfg = provision({**CFG, 'being': 'prime', 'self_file': str(path)}, matrix)
            side = Inside(cfg, matrix, store, FakeModel([]), Path(root)/'state.json',
                          memory=MemoryAccess(matrix.user_id))
            definition = next(t for t in side.tools if t['function']['name'] == 'update_self')
            digest = definition_sha256(definition)
            config = SimpleNamespace(being='prime', verifier=SimpleNamespace(verify=lambda *a:'inside'))
            request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)),
                                      url=SimpleNamespace(path='/tool-grants', query=''), method='GET', headers={})
            async def body(): return b''
            request.body = body
            async def run(request, side, operation):
                self.assertEqual(side, 'inside')
                return await operation(self.inside)
            async def read():
                response = await api.tool_grants(request)
                self.assertEqual(response.status_code, 200)
                return json.loads(response.body)['grants']
            loop = asyncio.get_running_loop()
            # Runtime's synchronous client seam crosses into the actual async handler.
            # Authentication cryptography has separate tests; this verifier binds inside.
            store.tool_grants = lambda: asyncio.run_coroutine_threadsafe(read(), loop).result(timeout=5)
            with patch.object(api, '_run', run), patch.object(api.runtime_config, 'installation', lambda:{'name':'zaum'}):
                self.assertEqual(await side._available_tools([]), [])
                pid = await grants.propose(self.inside, installation='zaum', tool='update_self', definition_sha256=digest,
                                            purpose='baseline', expires_in_s=3600, proposed_by='owner')
                self.assertEqual(await side._available_tools([]), [])  # proposal alone gives nothing
                grant = await grants.grant(self.owner, installation='zaum', proposal=pid, operation='owner:grant',
                                           actor='owner', surface='host', reason='baseline')
                self.assertEqual([t['function']['name'] for t in await side._available_tools([])], ['update_self'])
                await side._tool('update_self', {'text':'Authorized.'}, [])
                self.assertEqual(side.self_description.read(), 'Authorized.')
                await grants.revoke(self.owner, grant_id=grant['id'], operation='owner:revoke', actor='owner',
                                    surface='host', reason='stop')
                with self.assertRaises(PermissionError):
                    await side._tool('update_self', {'text':'Revoked action.'}, [])
                self.assertEqual(side.self_description.read(), 'Authorized.')
                self.assertEqual(await side._available_tools([]), [])
