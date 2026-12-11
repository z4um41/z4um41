"""The ModelClient chat/quote seam for funded calls (#96), against a stubbed HTTP transport: nothing is sent."""
import json
import unittest

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from client.client import AllowanceRefused, ModelClient, RequestUnfit

MESSAGES = [{"role": "user", "content": "hi"}]


class ModelClientAllowanceTest(unittest.TestCase):
    def client(self, status=200, answer=None):
        self.seen = []

        def handle(request):
            self.seen.append((request.url.path, json.loads(request.content)))
            return httpx.Response(status, json=answer if answer is not None else {"ok": True})
        pem = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption())
        c = ModelClient("http://model.test", private_key_pem=pem, timeout=1)
        c._http = httpx.Client(base_url="http://model.test", transport=httpx.MockTransport(handle))
        return c

    def test_chat_and_quote_send_max_tokens_and_the_attribution(self):
        c = self.client()
        c.chat(MESSAGES, max_tokens=200, work_ref="work:7", request_ref="ask-1")
        c.quote(MESSAGES, tools=[{"type": "function"}], kind="summary", max_tokens=50)
        self.assertEqual(self.seen, [
            ("/chat", {"messages": MESSAGES, "max_tokens": 200, "work_ref": "work:7", "request_ref": "ask-1"}),
            ("/quote", {"messages": MESSAGES, "max_tokens": 50, "kind": "summary", "tools": [{"type": "function"}]})])

    def test_max_tokens_is_required_no_allowance_is_named_and_a_request_names_its_work(self):
        c = self.client()
        with self.assertRaises(TypeError):
            c.chat(MESSAGES)
        for bad in ({"max_tokens": 0}, {"max_tokens": "200"}, {"max_tokens": 10, "allowance": 7},
                    {"max_tokens": 10, "allowance": 7, "request_ref": "ask-1", "work_ref": "work:1"},
                    {"max_tokens": 10, "request_ref": "ask-1"}):
            with self.subTest(**{k: repr(v) for k, v in bad.items()}):
                with self.assertRaises(ValueError):
                    c.chat(MESSAGES, **bad)
        self.assertEqual(self.seen, [])

    def test_an_allowance_refusal_is_its_own_error_with_the_apis_answer(self):
        answer = {"error": "every attempt was refused before dispatch: no installation envelope is open; funded "
                           "calls need one from the owner", "refused": "allowance", "attempts": []}
        with self.assertRaises(AllowanceRefused) as raised:
            self.client(402, answer).chat(MESSAGES, max_tokens=10)
        self.assertEqual(raised.exception.body, answer)
        with self.assertRaises(RuntimeError) as bad:  # a malformed call is a 400 without the refusal mark
            self.client(400, {"error": "work_ref must be a stable key"}).chat(MESSAGES, max_tokens=10)
        self.assertNotIsInstance(bad.exception, AllowanceRefused)
        unfit = {"error": "no route in your pointer can take this request as it is", "unfit": True,
                 "attempts": [{"route": "r", "unfit": "overflow", "fit": {"window_tokens": 10}}]}
        with self.assertRaises(RequestUnfit) as too_big:  # needs compaction, not a budget stop
            self.client(422, unfit).chat(MESSAGES, max_tokens=10)
        self.assertNotIsInstance(too_big.exception, AllowanceRefused)
        self.assertEqual(too_big.exception.body, unfit)
        with self.assertRaises(RuntimeError) as other:  # a provider failure is not an allowance refusal
            self.client(502, {"error": "every route in your pointer failed"}).chat(MESSAGES, max_tokens=10)
        self.assertNotIsInstance(other.exception, AllowanceRefused)

    def test_the_client_has_no_request_allowance_calls(self):
        c = self.client()
        self.assertFalse(hasattr(c, "request_allowance") or hasattr(c, "record_ask"))

    def test_tool_admission_calls(self):
        c = self.client(answer={"admission": 3})
        c.admit_tool("web_search", 10, "w1-s1")
        c.admit_tool("read_page", 5, "w1-s2", work_ref="work:1", request_ref="ask-1")
        c.start_tool(3)
        c.finish_tool(3, "uncertain")
        c.finish_tool(3, "known", usd=0.004)
        self.assertEqual([p for p, _ in self.seen], ["/tools/admit", "/tools/admit", "/tools/start", "/tools/finish",
                                                    "/tools/finish"])
        self.assertEqual(self.seen[1][1], {"kind": "read_page", "longest_s": 5, "operation": "w1-s2",
                                           "work_ref": "work:1", "request_ref": "ask-1"})
        self.assertEqual(self.seen[4][1], {"admission": 3, "outcome": "known", "usd": 0.004})
        with self.assertRaises(ValueError):
            c.admit_tool("web_search", 10, "w1-s3", request_ref="ask-1")


if __name__ == "__main__":
    unittest.main()
