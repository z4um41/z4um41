import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_context import SelfDescription, assemble, inspect_messages, messages


TOOL = {"type": "function", "function": {"name": "recall", "description": "Search your memory.",
                                         "parameters": {"type": "object"}}}


class ContextTest(unittest.TestCase):
    def test_provider_boundary_preserves_messages_sources_and_error_results(self):
        incoming = {"event_id": "$one", "sender": "@human:example", "body": "Keep\nthis exactly: 🛩️"}
        situation = {"incoming": [incoming], "history": [{"scope": "room:one", "source_ids": ["$old"]}],
                     "recall": {"status": "error", "error": "unavailable"}}
        results = [{"invocation_id": "call-1", "tool": "recall", "status": "error", "output": "unavailable"}]
        context = assemble(self_text="I watch aircraft.", situation=situation, tools=[TOOL], results=results)
        received = inspect_messages(messages(context))
        self.assertEqual(set(received), {"self", "situation", "tools", "results"})
        self.assertEqual(received["situation"]["incoming"], [incoming])
        self.assertEqual(received["results"], results)
        situation["incoming"].clear()
        results.clear()
        self.assertEqual(len(context["situation"]["incoming"]), 1)
        self.assertEqual(len(context["results"]), 1)

    def test_rejects_duplicate_invocation_and_hidden_field(self):
        result = {"invocation_id": "same", "tool": "recall", "status": "ok", "output": []}
        with self.assertRaisesRegex(ValueError, "more than one result"):
            assemble(self_text="", situation={}, tools=[TOOL], results=[result, result])
        context = assemble(self_text="", situation={}, tools=[], results=[])
        with self.assertRaisesRegex(ValueError, "exactly"):
            messages({**context, "old_prompt": "hidden"})

    def test_missing_and_non_json_sources_fail(self):
        for args in ({"self_text": None}, {"situation": {"value": float("nan")}},
                     {"tools": [TOOL, TOOL]}, {"results": [{"output": "orphan"}]}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                assemble(**({"self_text": "", "situation": {}, "tools": [], "results": []} | args))

    def test_results_from_revoked_tool_remain_readable(self):
        # Availability can change after a call; it must not erase that call's return.
        result = {"invocation_id": "old-call", "tool": "recall", "status": "ok", "output": ["record"]}
        context = assemble(self_text="", situation={}, tools=[], results=[result])
        self.assertEqual(inspect_messages(messages(context))["results"], [result])


class SelfTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "self.json"
        self.store = SelfDescription(self.path, "skywatch", "inside")

    def test_explicit_initialization_update_and_restart(self):
        with self.assertRaises(FileNotFoundError):
            self.store.read()
        with self.assertRaises(FileNotFoundError):
            self.store.update("not initialization")
        self.store.initialize("Initial self")
        with self.assertRaises(FileExistsError):
            self.store.initialize("overwrite")
        self.store.update("What I now tell myself")
        restarted = SelfDescription(self.path, "skywatch", "inside")
        self.assertEqual(restarted.read(), "What I now tell myself")
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["self.json"])

    def test_other_side_or_member_cannot_reuse_self_record(self):
        self.store.initialize("Inside")
        for being, side in [("skywatch", "outside"), ("prime", "inside")]:
            with self.subTest(being=being, side=side):
                other = SelfDescription(self.path, being, side)
                with self.assertRaisesRegex(ValueError, "does not match"):
                    other.update("Wrong identity")
        self.assertEqual(self.store.read(), "Inside")

    def test_failed_publish_keeps_prior_self_and_cleans_temporary_file(self):
        self.store.initialize("Before")
        with patch("agent_context.os.replace", side_effect=OSError("disk error")):
            with self.assertRaisesRegex(OSError, "disk error"):
                self.store.update("After")
        self.assertEqual(self.store.read(), "Before")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_corrupt_state_is_not_replaced_with_a_default(self):
        self.path.write_text(json.dumps({"being": "skywatch", "side": "inside"}))
        with self.assertRaises(ValueError):
            self.store.read()
