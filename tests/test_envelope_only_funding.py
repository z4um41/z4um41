"""The envelope is the only funding limit (openspec/changes/envelope-only-funding, tasks 2.1 to 2.3).

An inside asks with only its request text; the outside's model calls for it are quoted, reserved against the open
installation envelope and settled, whatever the side's allowance says; an exhausted or stopped envelope refuses the
next attempt before any provider call; and every attempt's record names its being, side, work item and the inside
request that caused it. The real ask (Matrix dialogue fixture), the real outside facade and client payload, and the
real chat handler over a disposable PostgreSQL; the provider is stubbed and nothing reaches a network.
"""
import asyncio
from decimal import Decimal

from client.client import ModelClient
from request_funding import WorkModel, send_ask
from tests.test_matrix_dialogue import INSIDE, OUTSIDE, ROOM, event
from tests import test_model_allowances as allowance_tests
from tests.test_model_allowances import FALLBACK, PAYLOAD, ROUTE, Database
from tests.test_request_funding import dialogue


class RecordingModel:
    """Stands in for the HTTP transport: keeps the exact body ModelClient would POST to /chat."""

    def __init__(self):
        self.bodies = []

    def chat(self, messages, tools=None, kind="chat", *, max_tokens, work_ref=None, request_ref=None, **options):
        self.bodies.append(ModelClient._chat_payload(messages, tools, kind, max_tokens, work_ref, request_ref,
                                                     options))
        return {"recorded": len(self.bodies)}


class EnvelopeOnlyFundingTest(Database):
    # The /chat handler harness of the allowance tests, with the provider stubbed.
    # (Referenced through the module, so this file does not collect and rerun FundedAttemptsTest itself.)
    setUp = allowance_tests.FundedAttemptsTest.setUp
    fake_call = allowance_tests.FundedAttemptsTest.fake_call
    patched = allowance_tests.FundedAttemptsTest.patched
    state = allowance_tests.FundedAttemptsTest.state
    handler = allowance_tests.FundedAttemptsTest.handler
    pointer = allowance_tests.FundedAttemptsTest.pointer

    async def ask_reaches_the_outside(self, task, txn, work_ref):
        """The inside's real ask, received by the outside and turned into the body of its first model call."""
        inside = dialogue(INSIDE)
        sent = await send_ask(inside, task=task, transaction_id=txn, sources=[])
        raw = event(INSIDE, task, sent["event_id"])
        raw["content"] = inside.matrix.content[sent["event_id"]]
        received = await dialogue(OUTSIDE).receive(ROOM, raw)
        model = RecordingModel()
        WorkModel(model, [received], work_ref).chat(PAYLOAD["messages"], max_tokens=PAYLOAD["max_tokens"])
        return sent, model.bodies[0]

    async def open_envelope(self):
        return await self.owner.fetchrow("SELECT * FROM models.envelopes WHERE state = 'open'")

    def test_ask_outside_takes_only_the_request_text(self):
        from inside.runtime import TOOLS
        ask = next(t["function"] for t in TOOLS if t["function"]["name"] == "ask_outside")
        self.assertEqual((ask["parameters"]["properties"].keys(), ask["parameters"]["required"]),
                         ({"request": None}.keys(), ["request"]))
        self.assertFalse(ask["parameters"]["additionalProperties"])

    async def test_an_ask_with_no_budget_reaches_the_outside_and_its_call_is_reserved_against_the_envelope(self):
        outside = await self.allowance("0", side="outside")  # a $0 allowance: it records, it does not cap
        await self.pointer(ROUTE, side="outside")
        self.caller = ("skywatch", "outside")
        self.outcomes = {ROUTE: {"prompt_tokens": 1000, "completion_tokens": 100}}
        before = await self.open_envelope()
        sent, body = await self.ask_reaches_the_outside("How busy was the sky today?", "skywatch-w3-s1", "work:41")
        self.assertEqual({k: body[k] for k in ("work_ref", "request_ref")},
                         {"work_ref": "work:41", "request_ref": sent["request"]["request_ref"]})
        self.assertNotIn("allowance", body)
        self.assertEqual(await self.owner.fetchval("SELECT count(*) FROM models.allowances WHERE scope = 'request'"), 0)

        status, answer = await self.handler("chat", body)
        self.assertEqual((status, self.sent), (200, [ROUTE]))
        reservation = await self.owner.fetchrow("SELECT * FROM models.reservations WHERE call_id = $1",
                                                answer["call_id"])
        after = await self.open_envelope()
        self.assertEqual((reservation["envelope_id"], reservation["allowance_id"], reservation["state"]),
                         (after["id"], outside, "settled"))
        self.assertEqual(after["attempts"] - before["attempts"], 1)
        self.assertEqual(after["settled_usd"] - before["settled_usd"], Decimal("0.00025"))
        self.assertEqual((await self.row(outside))["settled_usd"], Decimal("0.00025"))  # over its $0 budget

    async def test_an_exhausted_or_stopped_envelope_refuses_the_next_attempt_before_any_provider_call(self):
        await self.allowance("1000", side="outside")  # a large allowance lifts nothing
        await self.pointer(ROUTE, side="outside")
        self.caller = ("skywatch", "outside")
        self.outcomes = {ROUTE: {"prompt_tokens": 10, "completion_tokens": 1}}
        _, body = await self.ask_reaches_the_outside("Anything overhead?", "skywatch-w4-s1", "work:42")
        named = {"work_ref": body["work_ref"], "request_ref": body["request_ref"]}

        await self.envelope("1000", attempts=1)
        self.assertEqual((await self.handler("chat", body))[0], 200)
        status, refused = await self.handler("chat", {**PAYLOAD, **named})
        self.assertEqual((status, refused["refused"], self.sent), (402, "allowance", [ROUTE]))
        self.assertIn("installation envelope", refused["error"])
        self.assertIn("1 provider attempts", refused["error"])

        _, bound = await self.bound()
        await self.envelope(bound - Decimal("0.000001"))  # dollars: the next bound does not fit
        status, refused = await self.handler("chat", {**PAYLOAD, **named})
        self.assertEqual((status, self.sent), (402, [ROUTE]))
        self.assertRegex(refused["error"], r"installation envelope \d+ has \$[\d.]+ left; this attempt could cost")

        await self.owner.execute("UPDATE models.envelopes SET state = 'stopped', stop_operation = 'owner-stop', "
                                 "stopped_by = '@human:zaum.ai', stop_surface = 'matrix', stop_reason = 'enough', "
                                 "stopped_at = clock_timestamp() WHERE state = 'open'")
        status, refused = await self.handler("chat", {**PAYLOAD, **named})
        self.assertEqual((status, self.sent), (402, [ROUTE]))
        self.assertIn("no installation envelope is open", refused["error"])
        refusals = await self.owner.fetch("SELECT ok, work_ref, request_ref FROM models.calls WHERE NOT ok")
        self.assertEqual([tuple(r) for r in refusals], [(False, "work:42", named["request_ref"])] * 3)

    async def test_attempt_records_attribute_spend_to_side_and_request(self):
        await self.allowance("0", side="inside")
        await self.allowance("0", side="outside")
        await self.pointer(ROUTE, side="outside")
        await self.pointer(FALLBACK, side="inside")
        self.outcomes = {ROUTE: {"prompt_tokens": 1000, "completion_tokens": 100},
                         FALLBACK: {"prompt_tokens": 1000, "completion_tokens": 100}}
        self.caller = ("skywatch", "outside")
        _, first = await self.ask_reaches_the_outside("First question", "skywatch-w5-s1", "work:51")
        _, second = await self.ask_reaches_the_outside("Second question", "skywatch-w6-s1", "work:52")
        for body in (first, first, second):  # two attempts for the first request, one for the second
            self.assertEqual((await self.handler("chat", body))[0], 200)
        self.assertEqual((await self.handler("chat", {**PAYLOAD, "work_ref": "maintenance:spool:1"}))[0], 200)
        self.caller = ("skywatch", "inside")
        inside_work, inside_quotes = await self.inside_turn()


        rows = await self.owner.fetch(
            "SELECT c.being, c.side, c.work_ref, c.request_ref, count(*) AS attempts, sum(r.usage_cost_usd) AS usd "
            "FROM models.calls c JOIN models.reservations r ON r.call_id = c.id "
            "GROUP BY 1, 2, 3, 4 ORDER BY 2, 3")
        spend = {(r["side"], r["work_ref"], r["request_ref"]): (r["attempts"], r["usd"]) for r in rows}
        self.assertEqual(spend, {
            ("inside", f"work:{inside_work}", None): (1, Decimal("0.000070")),  # 1000 x 0.05/1M + 100 x 0.20/1M
            ("outside", "maintenance:spool:1", None): (1, Decimal("0.000250")),
            ("outside", "work:51", first["request_ref"]): (2, Decimal("0.000500")),
            ("outside", "work:52", second["request_ref"]): (1, Decimal("0.000250"))})
        self.assertEqual({r["being"] for r in rows}, {"skywatch"})
        self.assertNotEqual(first["request_ref"], second["request_ref"])
        # The inside's context preparation quoted under the same work item before its chat attempt.
        self.assertTrue(inside_quotes)
        self.assertTrue(all(q == {"work_ref": f"work:{inside_work}"} for q in inside_quotes), inside_quotes)

    async def inside_turn(self):
        """One real inside turn (tests/test_inside_turns fixtures): its chat body, as ModelClient would POST it, goes
        to the real /chat handler; its context quotes are recorded. Returns the work id and the quote attribution."""
        import copy
        import tempfile
        from pathlib import Path
        from agent_context import SelfDescription
        from tests.harness.grants import provision_inside
        from tests.harness.memory import MemoryAccess
        from tests.quoted_model import QUOTE
        from tests.test_inside_turns import CFG, DONE, MESSAGE, FakeBeing, FakeMatrix
        loop, test = asyncio.get_running_loop(), self

        class Bridge:
            def __init__(self):
                self.quotes = []

            def spend(self):
                return {"text": "the being today (UTC) $0.00."}

            def pointers(self):
                return {"pointers": {"inside": {"route": FALLBACK, "fallbacks": []}}, "how_to_change": "Post."}

            def quote(self, messages, tools=None, kind="chat", *, max_tokens, **options):
                self.quotes.append({k: options[k] for k in ("work_ref", "request_ref") if k in options})
                return copy.deepcopy(QUOTE)

            def chat(self, messages, tools=None, kind="chat", *, max_tokens, work_ref=None, request_ref=None, **options):
                body = ModelClient._chat_payload(messages, tools, kind, max_tokens, work_ref, request_ref, options)
                status, _ = asyncio.run_coroutine_threadsafe(test.handler("chat", body), loop).result(timeout=30)
                test.assertEqual(status, 200)
                return DONE  # the handler recorded the attempt; the turn ends without a tool call

        root = Path(tempfile.mkdtemp())
        SelfDescription(root / "self.json", CFG["being"], "inside").initialize("Fixture")
        store, matrix, bridge = FakeBeing(), FakeMatrix(), Bridge()
        inside = provision_inside({**CFG, "self_file": str(root / "self.json")}, matrix, store,
                                  bridge, root / "state.json", memory=MemoryAccess(matrix.user_id))
        store.enqueue("message", "matrix", {"kind": "matrix", **MESSAGE})
        work = store.claim(inside.owner, 0)
        outcome, _ = await inside.turn(work)
        self.assertEqual(outcome, "ended")
        return work["id"], bridge.quotes


if __name__ == "__main__":
    import unittest
    unittest.main()
