from tests.harness.memory import MemoryAccess
import asyncio
import tempfile
import unittest
from pathlib import Path

from agent_context import SelfDescription, inspect_messages
from tests.harness.grants import provision_inside
from tests.test_inside_turns import CFG, DONE, FakeBeing, FakeMatrix, FakeModel, call, take


PRIVATE = "!dialogue:zaum.ai"
PEER = "@outside:zaum.ai"
SELF_ROOM = "!self:zaum.ai"


class DialogueMatrix(FakeMatrix):
    async def joined_rooms(self):
        return {**await super().joined_rooms(), PRIVATE: {"label": "internal", "members": [self.user_id, PEER]},
                SELF_ROOM: {"label": "self", "members": [self.user_id]}}

    async def history(self, room_id):
        if room_id == SELF_ROOM:
            return []
        if room_id == PRIVATE:
            return [{"room_id": PRIVATE, "event_id": "$prior", "sender": PEER, "ts": 1,
                     "body": "Earlier outside observation", "thread": None}]
        return await super().history(room_id)

    async def send(self, room_id, text, txn, reply_to=None, thread=None, extra=None):
        self.extra = extra
        return await super().send(room_id, text, txn, reply_to, thread)


class InsideMatrixDialogueTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self_path = root / "self.json"
        SelfDescription(self_path, CFG["being"], "inside").initialize("My self")
        cfg = {**CFG, "self_file": str(self_path), "tool_grants": ["ask_outside", "send_matrix", "schedule"],
               "self_room": {"room_id": SELF_ROOM, "allowed_members": [FakeMatrix.user_id]},
               "dialogue": {"room_id": PRIVATE, "inside_id": FakeMatrix.user_id, "outside_id": PEER,
                            "allowed_members": [FakeMatrix.user_id, PEER]}}
        self.matrix, self.being, self.model = DialogueMatrix(), FakeBeing(), FakeModel([])
        self.inside = provision_inside(cfg, self.matrix, self.being, self.model, root / "state.json", memory=MemoryAccess((self.matrix).user_id))

    def sync(self, event_id="$new", body="Unsolicited observation"):
        return {"rooms": {"join": {PRIVATE: {"timeline": {"events": [{
            "type": "m.room.message", "sender": PEER, "event_id": event_id, "origin_server_ts": 2,
            "content": {"msgtype": "m.text", "body": body}}]}}}}}

    def test_outside_initiation_queues_once_and_inside_can_be_silent(self):
        sync = self.sync()
        asyncio.run(self.inside.queue_matrix(sync, "cursor"))
        asyncio.run(self.inside.queue_matrix(sync, "cursor"))
        self.assertEqual(len(self.being.queue), 1)
        self.model.answers.append(DONE)
        self.assertEqual(take(self.inside, self.being), "ended")
        situation = inspect_messages(self.model.seen[0])["situation"]
        self.assertEqual(situation["incoming"][0]["kind"], "dialogue")
        self.assertEqual(situation["incoming"][0]["body"], "Unsolicited observation")
        self.assertEqual(next(w for w in situation["conversations"] if w['room_id'] == PRIVATE)['recent'][0]['event_id'], "$prior")
        self.assertNotIn("implicit_reply_event", situation)
        self.assertEqual(self.matrix.sent, [])
        self.assertEqual(self.being.sessions, {})

    def test_inside_messages_outside_without_opening_session_and_later_receives(self):
        asyncio.run(self.inside.queue_matrix(self.sync(), "cursor"))
        self.model.answers.extend([call("ask_outside", request="Investigate this observation"), DONE])
        self.assertEqual(take(self.inside, self.being), "ended")
        self.assertEqual(self.matrix.sent[0][:2], (PRIVATE, "Investigate this observation"))
        self.assertEqual(self.being.sessions, {})
        self.assertNotIn("end_session", [t["function"]["name"] for t in self.inside.tools])
        asyncio.run(self.inside.queue_matrix(self.sync("$later", "A later answer"), "next"))
        self.model.answers.append(DONE)
        self.assertEqual(take(self.inside, self.being), "ended")
        self.assertEqual(inspect_messages(self.model.seen[-1])["situation"]["incoming"][0]["body"],
                         "A later answer")

    def test_threaded_pair_input_is_available_to_explicit_send(self):
        sync = self.sync()
        event = sync['rooms']['join'][PRIVATE]['timeline']['events'][0]
        event['content']['m.relates_to'] = {'rel_type': 'm.thread', 'event_id': '$root',
                                          'm.in_reply_to': {'event_id': '$previous'}}
        asyncio.run(self.inside.queue_matrix(sync, 'cursor'))
        self.model.answers.extend([call('send_matrix', room_id=PRIVATE, reply_to='$new',
                                       thread='$root', text='Explicit answer'), DONE])
        self.assertEqual(take(self.inside, self.being), 'ended')
        incoming = inspect_messages(self.model.seen[0])['situation']['incoming'][0]
        self.assertEqual((incoming['room_id'], incoming['event_id'], incoming['thread']),
                         (PRIVATE, '$new', '$root'))
        self.assertEqual(self.matrix.sent[0][:2], (PRIVATE, 'Explicit answer'))
        self.assertEqual(self.matrix.relations, [('$new', '$root')])

    def test_gap_and_timeline_preserve_room_order_before_inside_queue(self):
        from unittest.mock import AsyncMock
        sync = self.sync('$a', 'Second')
        timeline = sync['rooms']['join'][PRIVATE]['timeline']
        second = timeline['events'][0]
        first = self.sync('$z', 'First')['rooms']['join'][PRIVATE]['timeline']['events'][0]
        first['origin_server_ts'], second['origin_server_ts'] = 2000, 1000
        timeline.update(limited=True, prev_batch='previous')
        self.matrix.gap = AsyncMock(return_value=[first, second])
        asyncio.run(self.inside.queue_matrix(sync, 'since'))
        self.assertEqual([e['event_id'] for e in self.being.queue], ['$z', '$a'])

    def test_wrong_private_sender_is_not_enqueued(self):
        sync = self.sync()
        sync["rooms"]["join"][PRIVATE]["timeline"]["events"][0]["sender"] = "@unknown:zaum.ai"
        with self.assertRaises(PermissionError):
            asyncio.run(self.inside.queue_matrix(sync, "cursor"))
        self.assertEqual(self.being.queue, [])

    def test_self_schedule_publishes_exact_message_and_only_sync_wakes(self):
        text = "Look again because I wanted to revisit this.\nDo not rewrite me."
        item = {"id": 4, "room_id": "self", "text": text, "sent_count": 0}
        self.being.due_schedule = lambda: [item]
        acknowledgements = []
        self.being.schedule_sent = lambda n, event_id: acknowledgements.append((n, event_id))
        asyncio.run(self.inside.deliver_schedules())
        self.assertEqual(self.being.queue, [])
        self.assertEqual(self.matrix.sent[0][:2], (SELF_ROOM, text))
        self.assertEqual(self.matrix.extra, {"zaum.scheduled": 4})
        self.assertEqual(acknowledgements, [(4, "$sent")])
        sync = {"rooms": {"join": {SELF_ROOM: {"timeline": {"events": [{
            "type": "m.room.message", "sender": self.matrix.user_id, "event_id": "$sent",
            "origin_server_ts": 3, "content": {"body": text, "msgtype": "m.text", "zaum.scheduled": 4}}]}}}}}
        asyncio.run(self.inside.queue_matrix(sync, "next"))
        self.assertEqual(len(self.being.queue), 1)
        self.assertEqual(self.being.queue[0]["kind"], "matrix")
        self.assertEqual(self.being.queue[0]["body"], text)
        self.model.answers.append(DONE)
        self.assertEqual(take(self.inside, self.being), "ended")
        self.assertEqual(len(self.matrix.sent), 1)

    def test_schedule_ack_failure_reuses_same_matrix_transaction(self):
        self.being.due_schedule = lambda: [{"id": 4, "room_id": "self", "text": "check", "sent_count": 0}]
        def failed(*args):
            raise RuntimeError("ack failed")
        self.being.schedule_sent = failed
        with self.assertRaisesRegex(RuntimeError, "ack failed"):
            asyncio.run(self.inside.deliver_schedules())
        self.being.schedule_sent = lambda *args: None
        asyncio.run(self.inside.deliver_schedules())
        self.assertEqual(len(self.matrix.sent), 1)
        self.assertEqual(self.being.queue, [])

    def test_legacy_schedule_to_owner_is_not_silently_published(self):
        self.being.due_schedule = lambda: [{"id": 4, "room_id": "!dm:zaum.ai", "text": "check", "sent_count": 0}]
        with self.assertRaisesRegex(PermissionError, "explicit migration"):
            asyncio.run(self.inside.deliver_schedules())
        self.assertEqual(self.matrix.sent, [])

    def test_schedule_tool_stores_private_destination(self):
        stored = []
        def schedule(text, room, at, every, why):
            stored.append((text, room, at, every, why))
            return {"id": 1, "next_at": at}
        self.being.schedule = schedule
        args = {"text": "my reason", "at": "2026-11-14T22:00:00Z"}
        asyncio.run(self.inside._tool("schedule", args, []))
        self.assertEqual(stored[0][1], SELF_ROOM)
        with self.assertRaises(PermissionError):
            asyncio.run(self.inside._tool("schedule", {**args, "room_id": "!dm:zaum.ai"}, []))
        self.assertEqual(len(stored), 1)

    def test_boundary_stop_blocks_pending_tools_and_restart_without_model_calls(self):
        from unittest.mock import AsyncMock
        from tests.test_inside_turns import MESSAGE
        self.being.enqueue('question', 'matrix', {'kind': 'matrix', **MESSAGE})
        work = self.being.claim(self.inside.owner, 0)
        pending = call('send_matrix', room_id=MESSAGE['room_id'], text='Must wait')['message']
        self.being.append_work(work['id'], self.inside.owner, [{'role': 'assistant', **pending}], [])
        rooms = asyncio.run(self.matrix.joined_rooms())
        self.matrix.joined_rooms = AsyncMock(return_value={r: v for r, v in rooms.items() if r != PRIVATE})
        work = self.being.claim(self.inside.owner, 0)
        self.assertEqual(asyncio.run(self.inside.turn(work))[0], 'retry')
        self.assertIsNotNone(self.inside.dialogue.stopped())
        self.matrix.joined_rooms = AsyncMock(return_value=rooms)
        restarted = provision_inside(self.inside.cfg, self.matrix, self.being, self.model, self.inside.state_path, memory=MemoryAccess((self.matrix).user_id))
        self.assertEqual(asyncio.run(restarted.turn(work))[0], 'retry')
        self.assertEqual(self.matrix.sent, [])
        self.assertEqual(self.model.seen, [])
        self.assertFalse(any(m['role'] == 'tool' for m in self.being.work[work['id']]['messages']))
