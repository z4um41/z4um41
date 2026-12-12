"""The mock chat host (#134): deterministic, text-only, never a tool call, and wired as a chat host whose every
route has the pinned fit profile of the model it mirrors."""
import json
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from services.mock_chat.app import answer, app

ROOT = Path(__file__).resolve().parent.parent


class MockAnswers(unittest.TestCase):
    def test_same_request_same_answer_and_no_tool_calls(self):
        request = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": "hello"}],
                   "tools": [{"type": "function", "function": {"name": "say"}}], "tool_choice": "required"}
        first, second = answer(request), answer(json.loads(json.dumps(request)))
        self.assertEqual(first, second)
        message = first["choices"][0]["message"]
        self.assertEqual(set(message), {"role", "content"})
        self.assertIn("[mock inference: openai/gpt-oss-120b]", message["content"])
        self.assertIn("1 tools (say)", message["content"])
        self.assertEqual(first["choices"][0]["finish_reason"], "stop")
        self.assertGreater(first["usage"]["completion_tokens"], 0)

    def test_parts_and_long_messages_are_quoted_short(self):
        got = answer({"model": "m", "messages": [{"role": "user", "content": [
            {"type": "text", "text": "x" * 1000}, {"type": "image_url", "image_url": {"url": "data:"}}]}]})
        self.assertIn("…", got["choices"][0]["message"]["content"])

    def test_http_refuses_malformed_requests(self):
        client = TestClient(app)
        self.assertEqual(client.post("/v1/chat/completions", content=b"{").status_code, 400)
        self.assertEqual(client.post("/v1/chat/completions", json={"model": "m", "messages": []}).status_code, 400)
        self.assertEqual(client.post("/v1/chat/completions", json={"messages": [{"role": "user"}]}).status_code, 400)
        ok = client.post("/v1/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(ok.status_code, 200)


class MockWiring(unittest.TestCase):
    def test_every_mock_route_mirrors_a_real_profile(self):
        import runtime_config
        installation = runtime_config.installation()
        profiles = json.loads((ROOT / "apis/model/fit_profiles.json").read_text(encoding="utf-8"))
        mock = installation["chat_hosts"]["mock"]
        self.assertTrue(mock["url"].startswith(("http://127.0.0.1:", "http://mock-chat:")))
        for model, served in mock["served_as"].items():
            self.assertEqual(model, served)
            mirrored, route = profiles[f"huggingface/{model}"], profiles[f"mock/{model}"]
            self.assertEqual({k: route[k] for k in ("directory", "hashes", "window_tokens")},
                             {k: mirrored[k] for k in ("directory", "hashes", "window_tokens")})

    def test_every_script_route_mirrors_a_real_profile(self):
        profiles = json.loads((ROOT / "apis/model/fit_profiles.json").read_text(encoding="utf-8"))
        scripted = [r for r in profiles if r.startswith("script/")]
        self.assertTrue(scripted)
        for route in scripted:
            mirrored = profiles["huggingface/" + route.split("/", 1)[1]]
            self.assertEqual({k: profiles[route][k] for k in ("directory", "hashes", "window_tokens")},
                             {k: mirrored[k] for k in ("directory", "hashes", "window_tokens")})


if __name__ == "__main__":
    unittest.main()


class Rehearsal(unittest.TestCase):
    def test_on_routes_to_mirrors_at_no_cost_and_off_restores(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mock_rehearsal", ROOT / "tools/mock_rehearsal.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        sql = tool.main(["on", "skywatch", "--minutes", "30"])
        self.assertIn("'mock/' || CASE", sql)
        self.assertIn("SELECT 0, 60, 60, clock_timestamp() + make_interval(mins => 30)", sql)
        self.assertIn("FROM models.envelopes WHERE state = 'open') THEN", sql)
        self.assertIn("budget_usd > 0 AND ((being = 'skywatch' AND side = 'inside') OR", sql)
        self.assertLess(sql.index("an envelope is open"), sql.index("INSERT INTO models.pointers"))
        self.assertNotIn("web_search", sql)
        self.assertIn("'memory-indexer', 'service'", sql)
        self.assertIn("(c.source->>'replaces')::bigint", tool.main(["off", "skywatch"]))
        with self.assertRaises(SystemExit):
            tool.main(["on", "sky'watch"])
        for flag, value in (("--minutes", "121"), ("--attempts", "301"), ("--owned-calls-per-hour", "241"),
                            ("--owned-seconds-per-hour", "7201"), ("--attempts", "0")):
            with self.subTest(flag=flag, value=value), self.assertRaises(SystemExit):
                tool.main(["on", "skywatch", flag, value])
