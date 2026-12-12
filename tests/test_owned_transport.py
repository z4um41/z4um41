"""Owned-route calls at the real provider boundary (#96): the reserved seconds are the whole deadline, and an
uncertain outcome keeps the reservation outstanding. Real providers.call and httpx; loopback only."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx

from apis.model import providers
from apis.model.providers import ProviderError
from tests.test_model_allowances import Database, FakeProfile, OWN, PAYLOAD

HOST = {"url": "http://127.0.0.1:9/v1/chat/completions", "served_as": {"qwen/qwen3.5-9b": "qwen"}, "timeout_s": 600}
ANSWER = {"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


class ProviderBoundaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_host_setting_never_raises_the_callers_deadline(self):
        seen = []

        def handle(request):
            seen.append(request.extensions["timeout"]["read"])
            return httpx.Response(200, json=ANSWER)
        with mock.patch.object(providers, "chat_hosts", lambda: {"gpuhost": HOST}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
                await providers.call(http, {}, OWN, dict(PAYLOAD), 1.0)
        self.assertEqual(seen, [1.0])

    async def test_a_slow_trickling_answer_is_cut_at_the_total_deadline(self):
        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            await reader.read(65536)
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ntransfer-encoding: chunked\r\n\r\n")
            body = json.dumps(ANSWER).encode()
            for part in (body[:20], body[20:40], body[40:]):
                await asyncio.sleep(0.45)  # each chunk well within a 1 s read timeout; the total is not
                writer.write(b"%x\r\n%s\r\n" % (len(part), part))
                await writer.drain()
            writer.write(b"0\r\n\r\n")
            await writer.drain()
            writer.close()
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        host = {**HOST, "url": f"http://127.0.0.1:{port}/v1/chat/completions"}
        try:
            with mock.patch.object(providers, "chat_hosts", lambda: {"gpuhost": host}):
                async with httpx.AsyncClient() as http:
                    started = time.monotonic()
                    with self.assertRaises(ProviderError) as raised:
                        await providers.call(http, {}, OWN, dict(PAYLOAD), 1.0)
                    elapsed = time.monotonic() - started
        finally:
            server.close()
            await server.wait_closed()
        self.assertTrue(raised.exception.uncertain)
        self.assertLess(elapsed, 1.2)

    async def test_a_refused_connection_is_a_known_outcome_and_a_read_timeout_is_not(self):
        for error, uncertain in ((httpx.ConnectError("refused"), False), (httpx.ReadTimeout("slow"), True)):
            def handle(request, error=error):
                raise error
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(providers, "chat_hosts", lambda: {"gpuhost": HOST}):
                    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
                        with self.assertRaises(ProviderError) as raised:
                            await providers.call(http, {}, OWN, dict(PAYLOAD), 1.0)
                self.assertIs(raised.exception.uncertain, uncertain)


class OwnedSettlementTest(Database):
    async def attempt(self, aid, handle):
        from apis.model import app
        state = SimpleNamespace(pool=self.pool, provider_keys={}, provider_timeout_s=600,
                                fit_profiles={OWN: FakeProfile(OWN, 100_000)})
        with mock.patch.object(providers, "chat_hosts", lambda: {"gpuhost": HOST}), \
                mock.patch.object(app.providers, "chat_hosts", lambda: {"gpuhost": HOST}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
                state.http = http
                return await app._funded_attempts(state, aid, [OWN], dict(PAYLOAD))

    async def rows(self):
        return [(r["reserved_seconds"], r["finished_at"] is not None) for r in await self.owner.fetch(
            "SELECT reserved_seconds, finished_at FROM models.owned_calls ORDER BY id")]

    async def test_an_uncertain_owned_call_stays_outstanding_and_a_known_one_is_settled(self):
        aid = await self.allowance("1", owned=(100, 3600))  # room for several 600 s reservations

        def timeout(request):
            raise httpx.ReadTimeout("slow")
        await self.attempt(aid, timeout)
        self.assertEqual(await self.rows(), [(600, False)])  # remote work may still be running: it stays reserved

        def refused(request):
            raise httpx.ConnectError("refused")
        await self.attempt(aid, refused)
        self.assertEqual((await self.rows())[1], (600, True))  # nothing reached the host: settled

        def answered_500(request):
            return httpx.Response(500, json={"error": "boom"})
        await self.attempt(aid, answered_500)
        self.assertEqual((await self.rows())[2], (600, True))  # the host answered: settled

        def ok(request):
            return httpx.Response(200, json=ANSWER)
        attempts, answer, _, _ = await self.attempt(aid, ok)
        self.assertIsNotNone(answer)
        self.assertEqual([done for _, done in await self.rows()], [False, True, True, True])


if __name__ == "__main__":
    unittest.main()
