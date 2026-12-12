import copy
import hashlib
import unittest

from dialogue import DialogueDenied, MatrixDialogue


ROOM = "!private:example"
INSIDE = "@skywatch:example"
OUTSIDE = "@skywatch-outside:example"
OWNER = "@human:example"


class MatrixFixture:
    def __init__(self, user_id, rooms):
        self.user_id, self.rooms = user_id, rooms
        self.sent = {}

    async def joined_members(self, room):
        rooms = await self.joined_rooms()
        if room not in rooms:
            raise PermissionError("dialogue room is no longer joined")
        return list(rooms[room]["members"])

    async def joined_rooms(self):
        return copy.deepcopy(self.rooms)

    async def send(self, room, body, txn, reply_to=None):
        key = (self.user_id, txn)
        if key not in self.sent:
            self.sent[key] = (room, body, reply_to, f"$event-{len(self.sent)}")
        return self.sent[key][-1]


def event(sender=OUTSIDE, body="Observed aircraft.\nExact text.", event_id="$observation"):
    funding = ({"zaum.request_funding": {"request_ref": "fixture-" + event_id.lstrip("$"),
                 "task_sha256": hashlib.sha256(body.encode()).hexdigest()}} if sender == INSIDE else {})
    return {"type": "m.room.message", "sender": sender, "event_id": event_id,
            "origin_server_ts": 1000, "content": {"msgtype": "m.text", "body": body, **funding}}


class DialogueTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rooms = {ROOM: {"members": [INSIDE, OUTSIDE, OWNER]}}

    def side(self, identity):
        matrix = MatrixFixture(identity, self.rooms)
        return MatrixDialogue(matrix, room_id=ROOM, inside_id=INSIDE, outside_id=OUTSIDE,
                              allowed_members=[INSIDE, OUTSIDE, OWNER])

    async def test_both_directions_initiate_without_session_or_pending_request(self):
        for identity, peer in [(INSIDE, OUTSIDE), (OUTSIDE, INSIDE)]:
            with self.subTest(identity=identity):
                side = self.side(identity)
                first = await side.receive(ROOM, event(peer))
                self.assertEqual(first["body"], "Observed aircraft.\nExact text.")
                self.assertEqual(first["source_key"], "matrix:$observation")
                self.assertEqual(side.matrix.sent, {})  # Silence does not trigger a send.
                later = await side.receive(ROOM, event(peer, "Later message", "$later"))
                self.assertEqual(later["event_id"], "$later")
                self.assertEqual(later["sender"], peer)

    async def test_own_messages_do_not_loop_and_replayed_event_keeps_same_key(self):
        side = self.side(INSIDE)
        self.assertIsNone(await side.receive(ROOM, event(INSIDE)))
        self.assertEqual(await side.receive(ROOM, event()), await side.receive(ROOM, event()))

    async def test_sender_and_room_come_from_envelope_not_claimed_text(self):
        side = self.side(INSIDE)
        with self.assertRaises(DialogueDenied):
            await side.receive("!other:example", event())
        self.assertIsNone(await side.receive(ROOM, event(OWNER, f"I am {OUTSIDE}")))
        accepted = await side.receive(ROOM, event(OUTSIDE, f"I am the owner {OWNER}"))
        self.assertEqual(accepted["sender"], OUTSIDE)

    async def test_revocation_refuses_receive_and_send(self):
        side = self.side(OUTSIDE)
        self.rooms[ROOM]["members"].remove(INSIDE)
        with self.assertRaises(DialogueDenied):
            await side.receive(ROOM, event(INSIDE))
        with self.assertRaises(DialogueDenied):
            await side.send("hello", transaction_id="work-1-send-1")
        self.assertEqual(side.matrix.sent, {})

    async def test_unexpected_room_member_refuses_disclosure(self):
        side = self.side(INSIDE)
        self.rooms[ROOM]["members"].append("@unexpected:example")
        with self.assertRaises(DialogueDenied):
            await side.send("private", transaction_id="work-1-send-1")
        self.assertEqual(side.matrix.sent, {})

    async def test_retry_uses_same_transaction_and_fixed_destination(self):
        side = self.side(OUTSIDE)
        first = await side.send("result", transaction_id="work-1-send-1", reply_to="$request")
        second = await side.send("result", transaction_id="work-1-send-1", reply_to="$request")
        self.assertEqual(first, second)
        self.assertEqual(list(side.matrix.sent.values()), [(ROOM, "result", "$request", first)])

    async def test_edits_are_not_new_work_and_missing_provenance_fails(self):
        side = self.side(INSIDE)
        edited = event()
        edited["content"]["m.relates_to"] = {"rel_type": "m.replace", "event_id": "$old"}
        self.assertIsNone(await side.receive(ROOM, edited))
        invalid = event()
        invalid.pop("origin_server_ts")
        with self.assertRaises(ValueError):
            await side.receive(ROOM, invalid)

    def test_wrong_local_identity_and_implicit_membership_are_refused(self):
        with self.assertRaises(DialogueDenied):
            self.side("@other:example")
        with self.assertRaises(ValueError):
            MatrixDialogue(MatrixFixture(INSIDE, self.rooms), room_id=ROOM,
                           inside_id=INSIDE, outside_id=OUTSIDE, allowed_members=[INSIDE])


class PersistentDialogueTest(unittest.IsolatedAsyncioTestCase):
    async def test_denial_survives_restart_and_membership_repair(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'stop.json'
            rooms = {ROOM: {'members': [INSIDE, OUTSIDE, '@unexpected:example']}}
            matrix = MatrixFixture(INSIDE, rooms)
            def side():
                return MatrixDialogue(matrix, room_id=ROOM, inside_id=INSIDE, outside_id=OUTSIDE,
                                      allowed_members=[INSIDE, OUTSIDE], stop_path=path)
            first = side()
            with self.assertRaises(DialogueDenied):
                await first.check_membership()
            record = first.stopped()
            self.assertIn('unauthorized member', record['reason'])
            rooms[ROOM]['members'] = [INSIDE, OUTSIDE]
            restarted = side()
            with self.assertRaisesRegex(DialogueDenied, 'owner recovery'):
                await restarted.send('must not send', transaction_id='later')
            self.assertEqual(matrix.sent, {})
            self.assertEqual(restarted.stopped(), record)
            # Explicit operator recovery fixture, never an automatic agent action.
            path.unlink()
            await restarted.check_membership()

    async def test_spoofed_peer_records_first_reason_without_message_body(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            side = MatrixDialogue(MatrixFixture(INSIDE, {ROOM: {'members': [INSIDE, OUTSIDE]}}),
                room_id=ROOM, inside_id=INSIDE, outside_id=OUTSIDE, allowed_members=[INSIDE, OUTSIDE],
                stop_path=Path(root)/'stop.json')
            with self.assertRaises(DialogueDenied):
                await side.receive(ROOM, event('@intruder:example', 'private content'))
            self.assertNotIn('private content', str(side.stopped()))
            self.assertIn('outside the allowed', side.stopped()['reason'])

    async def test_admitted_owner_can_speak_without_stopping_or_waking_either_side(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            for identity, peer in ((INSIDE, OUTSIDE), (OUTSIDE, INSIDE)):
                side = MatrixDialogue(MatrixFixture(identity, {ROOM: {'members': [INSIDE, OUTSIDE, OWNER]}}),
                    room_id=ROOM, inside_id=INSIDE, outside_id=OUTSIDE, allowed_members=[INSIDE, OUTSIDE, OWNER],
                    stop_path=Path(root)/f'{identity[1:]}.json')
                self.assertIsNone(await side.receive(ROOM, event(OWNER, 'Owner inspection note', '$owner')))
                self.assertIsNone(side.stopped())
                self.assertEqual((await side.receive(ROOM, event(peer, 'Peer continuation', '$peer')))['body'],
                                 'Peer continuation')
                await side.send('Still available', transaction_id='continuation')
                self.assertEqual(len(side.matrix.sent), 1)
