import asyncio
from tests.harness.memory import MemoryAccess
import json
import tempfile
import unittest
from pathlib import Path

from agent_context import SelfDescription, inspect_messages
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, DONE, ROOM, SELF_ROOM, DIALOGUE_ROOM, OUTSIDE_ID, MESSAGE as LEGACY_MESSAGE, FakeBeing, FakeMatrix, FakeModel, call, take


MESSAGE = {**LEGACY_MESSAGE, "body": "My actual question\nkept exactly.", "ts": 1794190000000}


class InsideContextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.self_file = self.root / "self.json"
        SelfDescription(self.self_file, CFG["being"], "inside").initialize("My chosen self.")
        self.cfg = {**CFG, "self_file": str(self.self_file),
                    "tool_grants": ["update_self", "send_matrix", "recall"]}
        self.being, self.matrix = FakeBeing(), FakeMatrix()

    def inside(self, responses):
        self.model = FakeModel(responses)
        return provision_inside(self.cfg, self.matrix, self.being, self.model, self.root / "state.json", memory=MemoryAccess((self.matrix).user_id))

    def test_actual_turn_uses_four_fields_and_exact_message(self):
        inside = self.inside([DONE])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "ended")
        context = inspect_messages(self.model.seen[0])
        self.assertEqual(context["self"], "My chosen self.")
        self.assertEqual(context["situation"]["incoming"][0]["body"], MESSAGE["body"])
        self.assertEqual(context["situation"]["incoming"][0]["event_id"], MESSAGE["event_id"])
        self.assertEqual(context["results"], [])
        self.assertEqual(self.matrix.sent, [])
        self.assertEqual(context["tools"], asyncio.run(inside._available_tools([{"kind": "matrix"}])))
        self.assertNotIn("system", self.being.recorded[0]["steps"][0]["model"])

    def test_actual_context_places_waking_conversation_last(self):
        inside = self.inside([DONE])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "ended")
        windows = inspect_messages(self.model.seen[0])["situation"]["conversations"]
        self.assertEqual(windows[-1]["room_id"], ROOM)
        self.assertTrue(windows[-1]["waking"])
        self.assertTrue(next(m for m in windows[-1]["recent"] if m['event_id'] == MESSAGE['event_id'])['waking'])
        self.assertEqual([w['last_activity_ts'] for w in windows[:-1]], [None, None])

    def test_self_edit_refreshes_next_round_and_survives_restart(self):
        inside = self.inside([call("update_self", text="I now remember myself differently."), DONE])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "ended")
        second = inspect_messages(self.model.seen[1])
        self.assertEqual(second["self"], "I now remember myself differently.")
        self.assertEqual(second["results"][0]["invocation_id"], "c-update_self")
        self.assertEqual(second["results"][0]["status"], "ok")
        restarted = self.inside([DONE])
        self.assertEqual(restarted.self_description.read(), second["self"])

    def test_ungranted_tool_is_refused_at_dispatch_and_visible_as_error(self):
        inside = self.inside([call("send_matrix", room_id="!dm:zaum.ai", text="not authorized"), DONE])
        self.being.grants = [g for g in self.being.grants if g["tool"] != "send_matrix"]
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "ended")
        self.assertEqual(self.matrix.sent, [])
        result = inspect_messages(self.model.seen[1])["results"][0]
        self.assertEqual(result["status"], "error")
        self.assertIn("PermissionError", result["output"])

    def test_retry_preserves_completed_self_edit_result(self):
        inside = self.inside([call("update_self", text="Persist through retry")])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "retry")
        self.model.answers.append(DONE)
        self.assertEqual(take(inside, self.being), "ended")
        context = inspect_messages(self.model.seen[-1])
        self.assertEqual(context["self"], "Persist through retry")
        self.assertEqual(len(context["results"]), 1)
        recorded_tools = [s for w in self.being.work.values() for s in w["steps"] if "tool" in s]
        self.assertEqual(len(recorded_tools), 1)

    def test_duplicate_invocations_are_rejected_before_any_effect(self):
        response = call("send_matrix", room_id="!dm:zaum.ai", text="duplicate")
        response["message"]["tool_calls"] *= 2
        inside = self.inside([response])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "retry")
        self.assertEqual(self.matrix.sent, [])
        self.assertIn("duplicate tool invocation", self.being.recorded[-1]["error"])

    def test_legacy_checkpoint_retains_result_with_unknown_status(self):
        inside = self.inside([DONE])
        self.being.enqueue("matrix:$1", "matrix", {"kind": "matrix", **MESSAGE})
        work = self.being.claim(inside.owner, 0)
        asked = {"role": "assistant", **call("recall", words="aircraft")["message"]}
        self.being.append_work(work["id"], inside.owner, [asked, {
            "role": "tool", "tool_call_id": "c-recall", "content": "Legacy recorded result"}], [])
        self.being.finish_work(work["id"], inside.owner, "retry")
        self.assertEqual(take(inside, self.being), "ended")
        result = inspect_messages(self.model.seen[0])["results"][0]
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["output"], "Legacy recorded result")

    def test_room_send_cost_is_visible_without_fabricating_peer_activity(self):
        inside = self.inside([DONE])
        self.assertEqual(take(inside, self.being, {"kind": "matrix", **MESSAGE}), "ended")
        situation = inspect_messages(self.model.seen[0])["situation"]
        self.assertIn("even without a mention", situation["delivery"]["wake_cost"])
        turn = situation["turn"]
        self.assertEqual(set(turn), {"context", "start", "steps", "words", "kept", "send_matrix"})
        self.assertIn("sent to no one", turn["words"])
        self.assertIn("The tools that send are send_matrix and ask_outside", turn["words"])
        self.assertIn("room_id and event_id", turn["words"])
        self.assertIn("Store dialogue has no threads", turn["words"])
        self.assertEqual(set(turn["kept"]), {"self", "self_room", "rooms", "record", "notebook"})
        own = turn["kept"]["self_room"]
        self.assertEqual(own["joined"], own["room_id"] in situation["rooms"])
        if own["joined"]:
            self.assertEqual(own["members"], sorted(situation["rooms"][own["room_id"]]["members"]))
            self.assertIs(own["in_shared_memory"], "@memory:example.invalid" in own["members"])
        self.assertNotIn("silence", situation["delivery"])
        room = situation["rooms"][MESSAGE["room_id"]]
        self.assertEqual(room["wake_cost"]["member_count"], len(room["members"]))
        self.assertIsNone(room["wake_cost"]["other_subscribed_insides"])
        self.assertIsNone(room["wake_cost"]["estimated_total_usd"])

    def test_background_thread_survives_outside_wake_and_retry_without_reply_authority(self):
        self.cfg['context_conversations'] = [{'room_id': ROOM, 'thread': '$1'}] * 2
        inside = self.inside([])  # Interrupt after context assembly, before a decision.
        event = {'kind': 'dialogue', 'room_id': DIALOGUE_ROOM, 'event_id': '$outside',
                 'sender': OUTSIDE_ID, 'body': 'Fresh observation', 'ts': 1, 'thread': None}
        self.assertEqual(take(inside, self.being, event), 'retry')
        self.model.answers.append(DONE)
        self.assertEqual(take(inside, self.being), 'ended')
        for messages in self.model.seen:
            context = inspect_messages(messages)
            situation = context['situation']
            windows = situation['conversations']
            self.assertEqual(len([w for w in windows if w['room_id'] == ROOM]), 1)
            window = next(w for w in windows if w['room_id'] == ROOM)
            self.assertEqual(window['thread'], '$1')
            self.assertIn('in a thread', json.dumps(window))
            self.assertEqual([e['event_id'] for e in situation['incoming']], ['$outside'])
            self.assertNotIn("implicit_reply_event", situation)
            self.assertNotIn('reply', [t['function']['name'] for t in context['tools']])
        self.assertEqual(self.matrix.sent, [])

    def test_trigger_and_configured_background_room_have_one_window(self):
        self.cfg['context_conversations'] = [{'room_id': ROOM}] * 2
        inside = self.inside([DONE])
        self.assertEqual(take(inside, self.being, {'kind': 'matrix', **MESSAGE}), 'ended')
        situation = inspect_messages(self.model.seen[0])['situation']
        self.assertEqual(len([w for w in situation['conversations'] if w['room_id'] == ROOM]), 1)
        self.assertEqual([e['event_id'] for e in situation['incoming']], [MESSAGE['event_id']])

    def test_background_history_requires_current_memory_access_before_inference(self):
        from unittest.mock import AsyncMock
        self.cfg['context_conversations'] = [{'room_id': ROOM}]
        inside = self.inside([DONE])
        original_access = inside.memory.access
        def access(room):
            if room == ROOM:
                raise PermissionError('background memory grant revoked')
            return original_access(room)
        inside.memory.access = access
        self.matrix.history = AsyncMock(wraps=self.matrix.history)
        event = {'kind': 'dialogue', 'room_id': DIALOGUE_ROOM, 'event_id': '$outside',
                 'sender': OUTSIDE_ID, 'body': 'Fresh observation', 'ts': 1, 'thread': None}
        self.assertEqual(take(inside, self.being, event), 'retry')
        self.assertEqual(self.model.seen, [])
        self.assertNotIn(ROOM, [c.args[0] for c in self.matrix.history.call_args_list])
        self.assertIn('background memory grant revoked', self.being.recorded[-1]['error'])

    def test_malformed_background_configuration_refuses_before_startup_state(self):
        cases = [None, 'room', {}, [None], [{}], [{'room_id': '!'}],
                 [{'room_id': ROOM, 'thread': None}], [{'room_id': ROOM, 'thread': '$'}],
                 [{'room_id': ROOM, 'thread': 1}], [{'room_id': ROOM, 'threads': '$1'}]]
        for scopes in cases:
            with self.subTest(scopes=scopes):
                self.cfg['context_conversations'] = scopes
                with self.assertRaisesRegex(ValueError, 'context_conversations'):
                    self.inside([DONE])
                self.assertFalse((self.root/'state.json').exists())

    def test_changed_background_configuration_is_validated_before_any_history_read(self):
        from unittest.mock import AsyncMock
        inside = self.inside([DONE])
        inside.cfg['context_conversations'] = [{'room_id': ROOM}, {'room_id': ROOM, 'typo': '$1'}]
        self.matrix.history = AsyncMock(wraps=self.matrix.history)
        self.assertEqual(take(inside, self.being, {'kind': 'matrix', **MESSAGE}), 'retry')
        self.matrix.history.assert_not_awaited()
        self.assertEqual(self.model.seen, [])
        self.assertIn('context_conversations', self.being.recorded[-1]['error'])

    def test_matrix_self_reminder_keeps_background_without_making_owner_the_reply_target(self):
        self.cfg['context_conversations'] = [{'room_id': ROOM}]
        inside = self.inside([DONE])
        event = {'kind': 'matrix', **MESSAGE, 'room_id': SELF_ROOM, 'event_id': '$reminder',
                 'sender': self.matrix.user_id, 'thread': None, 'body': 'Revisit the aircraft question.'}
        self.assertEqual(take(inside, self.being, event), 'ended')
        situation = inspect_messages(self.model.seen[0])['situation']
        self.assertEqual([e['event_id'] for e in situation['incoming']], ['$reminder'])
        self.assertNotIn("implicit_reply_event", situation)
        background = next(w for w in situation['conversations'] if w['room_id'] == ROOM)
        self.assertIn("what's on your For You?", json.dumps(background))
        self.assertEqual(self.matrix.sent, [])
