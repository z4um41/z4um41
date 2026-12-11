"""A provider pin is sent unchanged and a failed pin causes no provider retry."""
import json
import unittest
from pathlib import Path
from unittest import mock

import httpx

from apis.model import providers


ROUTE = "huggingface/openai/gpt-oss-120b:baseten"
REQUEST = {"messages": [{"role": "user", "content": "hello"}], "max_tokens": 8}


class PinnedHuggingFaceProviderTest(unittest.IsolatedAsyncioTestCase):
    async def test_chat_sends_the_pinned_huggingface_model_id(self):
        seen = []

        async def respond(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        with mock.patch.object(providers, "chat_hosts", return_value={}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                answer = await providers.call(client, {"huggingface": "fixture"}, ROUTE, REQUEST, 2)

        self.assertEqual(answer.route, ROUTE)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["model"], "openai/gpt-oss-120b:baseten")


    async def test_failed_pinned_chat_does_not_retry_another_provider(self):
        requests = []

        async def refuse(request):
            requests.append(json.loads(request.content))
            return httpx.Response(503, text="provider unavailable")

        with mock.patch.object(providers, "chat_hosts", return_value={}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
                with self.assertRaisesRegex(providers.ProviderError, "HTTP 503"):
                    await providers.call(client, {"huggingface": "fixture"}, ROUTE, REQUEST, 2)

        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["model"], "openai/gpt-oss-120b:baseten")

    def test_current_trial_route_has_a_profile_for_baseten(self):
        manifest = json.loads((Path(__file__).resolve().parents[1] / "apis/model/fit_profiles.json")
                              .read_text(encoding="utf-8"))
        base = manifest["huggingface/openai/gpt-oss-120b"]
        pinned = manifest["huggingface/openai/gpt-oss-120b:baseten"]
        self.assertEqual(pinned["directory"], base["directory"])
        self.assertEqual(pinned["hashes"], base["hashes"])
        self.assertEqual(pinned["window_tokens"], 128072)
        self.assertIn("Baseten", pinned["source"])
