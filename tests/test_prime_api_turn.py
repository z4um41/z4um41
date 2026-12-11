"""Actual inside turn and summary through the new client/API and a disposable ledger."""
from tests.being_registry_fixture import StaticRegistry
import asyncio
import copy
import json
from pathlib import Path
import tempfile

import httpx
from tests import test_model_allowances as ledger
from tests import test_inside_turns as turns
from tests.test_zaum_api import application
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from agent_context import SelfDescription
from client.zaum_model import ZaumModelClient
from request_funding import AttributedModel
from history.layers import Layers
from client.client import RequestUnfit


class PrimeApiTurnTest(ledger.Database):
    setUp = ledger.FundedAttemptsTest.setUp
    fake_call = ledger.FundedAttemptsTest.fake_call
    patched = ledger.FundedAttemptsTest.patched

    async def test_turn_summary_stops_and_restart(self):
        await self.allowance('1', being='prime')
        for kind in ('chat', 'summary'):
            await self.owner.execute("INSERT INTO models.pointers (being,side,kind,route,fallbacks,set_by,reason) "
                "VALUES ('prime','inside',$1,$2,$3,'test','fixture')", kind, ledger.ROUTE, [ledger.FALLBACK])
        app = application(matrix=lambda r: httpx.Response(200, json={'user_id': '@prime:zaum.ai'}))
        app.state.origin = 'http://api'
        app.state.auth.insides = StaticRegistry({'@prime:zaum.ai': 'prime'})
        app.state.pool, app.state.http = self.pool, None
        app.state.provider_keys, app.state.provider_timeout_s, app.state.fit_profiles = {}, 600, self.profiles
        self.outcomes = {ledger.ROUTE: {'prompt_tokens': 100, 'completion_tokens': 10}}
        paths, bodies = [], []
        loop = asyncio.get_running_loop()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://api') as api:
            def bridge(request):
                paths.append(request.url.path)
                if request.content:
                    bodies.append(json.loads(request.content))
                result = asyncio.run_coroutine_threadsafe(api.request(request.method, request.url.path,
                    headers=request.headers, content=request.content), loop).result(timeout=30)
                return httpx.Response(result.status_code, headers=result.headers, content=result.content)
            model = ZaumModelClient('http://api', matrix_token='test', timeout_s=30, transport=httpx.MockTransport(bridge))
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                cfg = copy.deepcopy(turns.CFG)
                cfg.update(being='prime', self_file=str(root / 'self.json'))
                matrix, being = turns.FakeMatrix(), turns.FakeBeing()
                matrix.user_id = '@prime:zaum.ai'
                cfg['dialogue']['inside_id'] = matrix.user_id
                cfg['dialogue']['allowed_members'] = [matrix.user_id, turns.OUTSIDE_ID]
                cfg['self_room']['allowed_members'] = [matrix.user_id]
                SelfDescription(root / 'self.json', 'prime', 'inside').initialize('test')
                def inside():
                    return provision_inside(cfg, matrix, being, model, root / 'state.json', memory=MemoryAccess(matrix.user_id))
                side = inside()
                def work(number):
                    event = {'kind': 'matrix', **turns.MESSAGE, 'event_id': f'${number}'}
                    being.enqueue(f'matrix:{number}', 'matrix', event)
                    return being.claim(side.owner, 0)
                a, b = self.patched()
                with a, b:
                    first = work(1)
                    outcome, record = await side.turn(first)
                    self.assertEqual(outcome, 'ended', record)
                    being.finish_work(first['id'], side.owner, outcome)
                    self.assertEqual(matrix.sent, [])
                    self.assertTrue(record["note"])
                    layers = Layers('prime', 'inside', being, AttributedModel(model, 'work:1'),
                                    block=2, budget=4096, max_output_tokens=128)
                    await asyncio.to_thread(layers._summarize, 0, ['first', 'second'])
                    rows = await self.owner.fetch('SELECT being,kind,work_ref FROM models.calls ORDER BY id')
                    self.assertEqual([(r['being'], r['kind'], r['work_ref']) for r in rows],
                                     [('prime', 'chat', 'work:1'), ('prime', 'summary', 'work:1')])
                    self.assertTrue(all('kind' in body and body['work_ref'] == 'work:1' for body in bodies))
                    self.assertTrue(all(p.startswith('/v1/') for p in paths))
                    self.assertEqual(set(self.sent), {ledger.ROUTE})
                    pointers = await asyncio.to_thread(model.pointers)
                    self.assertEqual(pointers['pointers']['inside']['fallbacks'], [])
                    # Measured overflow retains evidence; validation 422 is a different exception.
                    self.profiles[ledger.ROUTE] = ledger.FakeProfile(ledger.ROUTE, 1)
                    with self.assertRaises(RequestUnfit) as unfit:
                        await asyncio.to_thread(model.chat, [{'role':'user','content':'long'}],
                                                work_ref='work:1', max_tokens=128)
                    self.assertEqual(unfit.exception.body['attempts'][0]['unfit'], 'overflow')
                    self.profiles[ledger.ROUTE] = ledger.FakeProfile(ledger.ROUTE, 100000)
                    # A provider failure persists a stop and cannot dispatch on a manual restart/retry.
                    self.outcomes[ledger.ROUTE] = 503
                    second = work(2)
                    outcome, record = await side.turn(second)
                    self.assertEqual(outcome, 'failed', record)
                    count = len(self.sent)
                    second = being.claim(side.owner, 0)  # reload saved steps as a restarted worker does
                    outcome, record = await inside().turn(second)
                    self.assertEqual(outcome, 'failed', record)
                    self.assertEqual(len(self.sent), count)
                    being.finish_work(second['id'], side.owner, outcome)
                    # Funding refusal uses the existing persistent stop path.
                    await self.owner.execute("UPDATE models.envelopes SET max_attempts=attempts")
                    third = work(3)
                    outcome, record = await inside().turn(third)
                    self.assertEqual(outcome, 'failed', record)
                    self.assertEqual(len(self.sent), count)
            model.close()
        await app.state.auth.matrix.aclose()
        await app.state.auth.tail.aclose()
