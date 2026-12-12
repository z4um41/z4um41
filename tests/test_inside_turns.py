from tests.harness.memory import MemoryAccess
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from inside.runtime import TOOLS
from tests.harness.grants import provision_inside
from agent_context import SelfDescription, inspect_messages

ROOM = "!dm:zaum.ai"
DIALOGUE_ROOM = "!dialogue:zaum.ai"
SELF_ROOM = "!self:zaum.ai"
OUTSIDE_ID = "@roevweight-outside:zaum.ai"


class FakeMatrix:
    user_id = "@roevweight:zaum.ai"

    def __init__(self):
        self.sent = []

    async def joined_members(self, room):
        rooms = await self.joined_rooms()
        if room not in rooms:
            raise PermissionError("dialogue room is no longer joined")
        return list(rooms[room]["members"])

    async def joined_rooms(self):
        return {ROOM: {"label": None, "members": ["@owner:zaum.local", self.user_id]},
                DIALOGUE_ROOM: {"label": "internal", "members": [self.user_id, OUTSIDE_ID]},
                SELF_ROOM: {"label": "self", "members": [self.user_id]}}

    def msg(self, event_id, body, thread=None, reply_to=None, sender="@owner:zaum.local"):
        return {"room_id": ROOM, "event_id": event_id, "sender": sender, "ts": 1794190000000, "body": body,
                "thread": thread, "reply_to": reply_to, "edit": False}

    async def history(self, room_id):
        return [] if room_id in (DIALOGUE_ROOM, SELF_ROOM) else await self.recent(room_id)

    async def recent(self, room_id, limit=15):
        return [self.msg("$1", "what's on your For You?"), self.msg("$t2", "in a thread", thread="$1")]

    async def thread(self, room_id, root):
        return [self.msg("$1", "what's on your For You?"), self.msg("$t2", "in a thread", thread="$1")]

    async def event(self, room_id, event_id):
        return self.msg(event_id, "an older message")

    async def send(self, room_id, text, txn, reply_to=None, thread=None, extra=None):
        # Like Matrix: a repeated txn from the same account is shown once.
        if txn not in {t for _r, _x, t in self.sent}:
            self.sent.append((room_id, text, txn))
            self.relations = getattr(self, "relations", []) + [(reply_to, thread)]
        return "$sent"


class FakeBeing:
    def __init__(self, side="inside"):
        self.side = side
        self.grants = None
        self.sessions, self.turns, self.ended, self.recorded = {}, [], [], []

        self.queue, self.work = [], {}

    def tool_grants(self):
        if self.grants is None:
            raise RuntimeError("fixture has not provisioned grants")
        return json.loads(json.dumps(self.grants))

    def summaries(self, scope):
        return []

    def add_summary(self, *a, **k):
        return {"stored": True}

    def record_turn(self, record):
        self.recorded.append(record)
        return {"id": len(self.recorded)}

    # The queue and its work, as apis/being/app.py keeps them, for one worker.
    def enqueue(self, key, kind, payload):
        if any(e["source_key"] == key for e in self.queue):
            return {"id": None, "queued": False}
        self.queue.append({"id": len(self.queue) + 1, "source_key": key, "kind": kind, "taken_on_attempt": None,
                           "work_id": None, **payload})
        return {"id": len(self.queue), "queued": True}

    def claim(self, owner, wait_s):
        active = [w for w in self.work.values() if w["state"] in ("running", "retrying")]
        if active:
            w = active[0]
            w["attempt"] += 1
        elif any(e["work_id"] is None for e in self.queue):
            w = {"id": len(self.work) + 1, "attempt": 1, "messages": [], "steps": []}
            self.work[w["id"]] = w
        else:
            return None
        w["state"] = "running"
        pending = [e for e in self.queue if e["work_id"] is None]
        if self.side == "outside":
            pending = [] if active else pending[:1]
        for e in pending:
            if e["work_id"] is None:
                e["work_id"], e["taken_on_attempt"] = w["id"], w["attempt"]
        return {**json.loads(json.dumps(w)), "events": [dict(e) for e in self.queue if e["work_id"] == w["id"]]}

    def append_work(self, wid, owner, messages, steps, session_id=None):
        self.work[wid]["messages"] += json.loads(json.dumps(messages))
        self.work[wid]["steps"] += json.loads(json.dumps(steps))
        return {}

    def finish_work(self, wid, owner, outcome, note=None, error=None, retry_after_s=0):
        self.work[wid]["state"] = {"retry": "retrying"}.get(outcome, outcome)
        return {}

    def start_session(self, cause):
        sid = len(self.sessions) + 1
        self.sessions[sid] = cause
        return {"id": sid}

    def say(self, sid, body, refs=None):
        self.turns.append({"id": 100 + len(self.turns), "session_id": sid, "seq": len(self.turns) + 1,
                           "speaker": "inside", "body": body, "refs": refs or {}})
        return self.turns[-1]

    def session(self, sid):
        return {"session": {"ended_at": "x" if sid in self.ended else None},
                "turns": [t for t in self.turns if t["session_id"] == sid]}

    def end_session(self, sid, ending):
        self.ended.append(sid)
        return {}


class FakeModel:
    from tests.harness.admissions import admit_tool, start_tool, finish_tool
    from tests.quoted_model import quote
    def spend(self):
        return {"text": "the being today (UTC) $0.00."}

    def __init__(self, answers):
        self.answers, self.seen = list(answers), []
        self.offered_tools = []
        self.quote_requests = []

    def pointers(self):
        return {"pointers": {"inside": {"route": "huggingface/MiniMaxAI/MiniMax-M3", "fallbacks": []}},
                "how_to_change": "Post in #models."}

    def chat(self, messages, tools=None, **options):
        self.seen.append(json.loads(json.dumps(messages)))
        self.offered_tools.append([t["function"]["name"] for t in (tools or [])])
        return self.answers.pop(0)


def call(name, **args):
    return {"call_id": 1, "cost_usd": 0.001, "message": {"content": "", "tool_calls": [
        {"id": f"c-{name}", "function": {"name": name, "arguments": json.dumps(args)}}]}}


DONE = {"call_id": 2, "cost_usd": 0.001, "message": {"content": "", "tool_calls": []}}
ANSWER = {"call_id": 3, "cost_usd": 0.001, "message": {"content": "Five videos, mostly cooking.", "tool_calls": []}}
ACCOUNTS = Path(tempfile.mkdtemp()) / "accounts.json"
ACCOUNTS.write_text(json.dumps({"granted_by": "The center", "said": [{"on": "2026-11-09", "words": "use them"}],
                                "accounts": [{"handle": "@one", "what": "an account", "facts": ["a fact"]}]}))
CFG = {"installation_file": str(Path(__file__).resolve().parents[1] / "installation.example.json"),
       "place": {"above": ["{center}'s primary"], "beside": ["a sibling"]},
       "being": "e2e_inside", "outside": "fixture-outside", "outside_host": "localhost",
       "accounts_file": str(ACCOUNTS), "outside_about": "inside.registered_outside",
       "outside_facts": {"source": "fixture"},
       "store_about": " and your shared inside store",
       "origin_file": "/nonexistent"}


SELF_FILE = ACCOUNTS.parent / "self.json"
SelfDescription(SELF_FILE, CFG["being"], "inside").initialize("Test self")
CFG.update(initial_matrix_cursor="fixture-birth-cursor", max_output_tokens={"chat": 256, "summary": 128}, self_file=str(SELF_FILE), tool_grants=[t["function"]["name"] for t in TOOLS],
           dialogue={"room_id": DIALOGUE_ROOM, "inside_id": FakeMatrix.user_id, "outside_id": OUTSIDE_ID,
                     "allowed_members": [FakeMatrix.user_id, OUTSIDE_ID]},
           self_room={"room_id": SELF_ROOM, "allowed_members": [FakeMatrix.user_id]})

MESSAGE = {"room_id": ROOM, "event_id": "$1", "sender": "@owner:zaum.local", "thread": None, "reply_to": None}


def take(i, being, *events):
    """Queues the events, takes the work and runs one attempt of it, as the worker does."""
    for e in events:
        being.enqueue(f"{e['kind']}:{e.get('event_id') or e.get('id')}", e["kind"], e)
    work = being.claim(i.owner, 0)
    outcome, _record = asyncio.run(i.turn(work))
    being.finish_work(work["id"], i.owner, outcome)
    return outcome


class InsideTurnTest(unittest.TestCase):
    def setUp(self):
        self.matrix, self.being = FakeMatrix(), FakeBeing()
        self.state = Path(tempfile.mkdtemp()) / "state.json"

    def inside(self, answers):
        self.model = FakeModel(answers)
        return provision_inside(CFG, self.matrix, self.being, self.model, self.state, memory=MemoryAccess((self.matrix).user_id))

    def test_a_matrix_message_can_message_the_outside_without_a_session(self):
        i = self.inside([call("ask_outside", request="Read my For You feed, 5 videos."), DONE])
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.assertEqual(self.matrix.sent[0][:2], (DIALOGUE_ROOM, "Read my For You feed, 5 videos."))
        self.assertEqual(self.being.sessions, {})
        self.assertIsNone(json.loads(self.state.read_text()).get("session_id"))
        first = self.model.seen[0]
        self.assertEqual(inspect_messages(first)["situation"]["incoming"][0]["event_id"], "$1")
        self.assertIn("huggingface/MiniMaxAI/MiniMax-M3", first[0]["content"])
        self.assertIn("Post in #models.", first[0]["content"])
        [turn] = self.being.recorded
        self.assertEqual((turn["outcome"], turn["session_id"]), ("ended", None))
        self.assertEqual(turn["trigger"]["events"][0]["event_id"], "$1")
        self.assertEqual(turn["work_id"], 1)
        self.assertEqual(turn["steps"][1]["tool"]["name"], "ask_outside")
        self.assertIn("Read my For You feed", turn["steps"][1]["tool"]["arguments"])

    def test_outside_dialogue_can_lead_to_matrix_and_silence_without_closing(self):
        i = self.inside([call("ask_outside", request="Read my feed."), DONE,
                         call("send_matrix", room_id=ROOM, text="Five videos, mostly cooking."), DONE])
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        take(i, self.being, {"kind": "dialogue", "event_id": "$outside", "room_id": DIALOGUE_ROOM,
                             "sender": OUTSIDE_ID, "body": "Five videos: ..."})
        self.assertEqual([(r, x) for r, x, _t in self.matrix.sent],
                         [(DIALOGUE_ROOM, "Read my feed."), (ROOM, "Five videos, mostly cooking.")])
        self.assertEqual(self.being.ended, [])
        self.assertEqual(self.being.sessions, {})
        self.assertNotIn("reply", self.model.offered_tools[0])
        self.assertTrue(all("reply" not in names for names in self.model.offered_tools[2:]))
        self.assertTrue(all("end_session" not in names for names in self.model.offered_tools))
        self.assertIn("Five videos", inspect_messages(self.model.seen[2])["situation"]["incoming"][0]["body"])
        self.assertEqual(self.matrix.sent[1][2], "e2e_inside-w2-s1")
        self.assertEqual([t["session_id"] for t in self.being.recorded], [None, None])

    def test_historical_outside_answer_retains_the_matrix_message_it_answers(self):
        # Issue #70: skywatch's admission run (work 2016-2018) and the human's 2026-11-12 question: the turn an outside
        # answer woke could not tell who had asked or where, and the answer reached no one.
        i = self.inside([DONE])
        # Seed pre-migration history; new requests no longer write this format.
        asked = self.being.say(1, "Look at the sky now.", {"asked_for": [{"room_id": ROOM, "event_id": "$1", "sender": "@human:zaum.ai"}]})
        self.assertEqual(asked["refs"], {"asked_for": [{"room_id": ROOM, "event_id": "$1", "sender": "@human:zaum.ai"}]})
        self.being.turns.append({"id": 9, "session_id": 1, "seq": 2, "speaker": "outside", "body": "N123 at 38,000 ft",
                                 "refs": {"answers": [asked["id"]]}})
        from apis.being.app import _event
        from datetime import datetime, timezone
        queued = _event({"id": 777, "kind": "outside", "source_key": "legacy:9", "taken_on_attempt": 1,
                         "queued_at": datetime.now(timezone.utc), "payload": {
                             "id": 9, "session_id": 1, "body": "N123 at 38,000 ft"}})
        take(i, self.being, queued)
        wake = inspect_messages(self.model.seen[-1])["situation"]["answering"]
        self.assertEqual(wake, [{"outside_event_id": 9, "request_id": asked["id"], "asked_for": asked["refs"]["asked_for"]}])
        self.assertEqual(self.matrix.sent, [], "a fact for the being, not a send on its behalf")

    def test_historical_interleaved_requests_keep_recorded_causality(self):
        # codex-maker's #73 review: A asked, the outside starts on A, B asked meanwhile, answer A, then answer B.
        i = self.inside([DONE, DONE])
        original_rooms = self.matrix.joined_rooms
        async def joined():
            return {**await original_rooms(), "!other:zaum.ai": {"label": "peer", "members": [self.matrix.user_id, "@peer:zaum.ai"]}}
        self.matrix.joined_rooms = joined
        self.being.say(1, "A", {"asked_for": [{"room_id": ROOM, "event_id": "$1", "sender": "@human:zaum.ai"}]})
        self.being.say(1, "B", {"asked_for": [{"room_id": "!other:zaum.ai", "event_id": "$2", "sender": "@peer:zaum.ai"}]})
        a_id, b_id = self.being.turns[0]["id"], self.being.turns[1]["id"]
        self.being.turns.append({"id": 9, "session_id": 1, "seq": 3, "speaker": "outside", "body": "answer A",
                                 "refs": {"answers": [a_id]}})
        take(i, self.being, {"kind": "outside", "id": 9, "session_id": 1, "body": "answer A"})
        wake_a = inspect_messages(self.model.seen[-1])["situation"]["answering"]
        self.assertEqual(wake_a[0]["request_id"], a_id)
        self.assertEqual(wake_a[0]["asked_for"][0]["event_id"], "$1")
        self.being.turns.append({"id": 10, "session_id": 1, "seq": 4, "speaker": "outside", "body": "answer B",
                                 "refs": {"answers": [b_id]}})
        take(i, self.being, {"kind": "outside", "id": 10, "session_id": 1, "body": "answer B"})
        wake_b = inspect_messages(self.model.seen[-1])["situation"]["answering"]
        self.assertEqual(wake_b[0]["request_id"], b_id)
        self.assertEqual(wake_b[0]["asked_for"][0]["event_id"], "$2")

    def test_an_answer_without_the_outsides_record_names_no_request(self):
        i = self.inside([call("ask_outside", request="A"), DONE, DONE])
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.being.turns.append({"id": 9, "session_id": 1, "seq": 2, "speaker": "outside", "body": "older answer"})
        take(i, self.being, {"kind": "outside", "id": 9, "session_id": 1, "body": "older answer"})
        self.assertEqual(inspect_messages(self.model.seen[-1])["situation"]["answering"], [])

    def test_a_request_made_on_a_private_wake_names_no_asker(self):
        i = self.inside([call("ask_outside", request="Check the receiver."), DONE, DONE])
        take(i, self.being, {"kind": "scheduled", "id": 20, "n": 1, "text": "hourly look"})
        result = inspect_messages(self.model.seen[1])["results"][0]
        self.assertEqual(json.loads(result["output"])["asked_for"], [])
        self.assertEqual(self.being.sessions, {})
        self.being.turns.append({"id": 9, "session_id": 1, "seq": 2, "speaker": "outside", "body": "all well"})
        take(i, self.being, {"kind": "outside", "id": 9, "session_id": 1, "body": "all well"})
        self.assertEqual(inspect_messages(self.model.seen[-1])["situation"]["answering"], [])

    def test_private_schedule_offers_explicit_send_but_not_reply(self):
        i = self.inside([call("send_matrix", room_id=ROOM, text="A composed report"), DONE])
        take(i, self.being, {"kind": "scheduled", "id": 20, "n": 1,
                             "text": "Daily summary is due"})
        for offered in self.model.offered_tools:
            self.assertNotIn("reply", offered)
            self.assertIn("send_matrix", offered)
        self.assertEqual([text for _, text, _ in self.matrix.sent], ["A composed report"])
        models = [step["model"] for step in self.being.recorded[0]["steps"] if "model" in step]
        self.assertEqual([m["tools"] for m in models], self.model.offered_tools)
        self.assertNotIn("reply", [t["function"]["name"] for t in i.tools])

    def test_mixed_schedule_and_matrix_keep_the_real_reply_target(self):
        i = self.inside([call("send_matrix", room_id=ROOM, reply_to="$1", text="Answer to the human"), DONE])
        take(i, self.being, {"kind": "matrix", **MESSAGE},
             {"kind": "scheduled", "id": 20, "n": 1, "text": "Private reminder"})
        self.assertNotIn("reply", self.model.offered_tools[0])
        self.assertEqual(self.matrix.relations, [("$1", None)])

    def test_private_turn_rejects_stale_reply_without_guessing_destination(self):
        i = self.inside([call("reply", text="Do not send this"), DONE])
        take(i, self.being, {"kind": "scheduled", "id": 20, "n": 1, "text": "Private reminder"})
        self.assertEqual(self.matrix.sent, [])
        self.assertIn("not available for this engagement", inspect_messages(self.model.seen[1])["results"][0]["output"])

    def test_send_without_room_has_no_implicit_destination(self):
        i = self.inside([call('send_matrix', text='No destination'), DONE])
        self.assertEqual(take(i, self.being, {'kind': 'matrix', **MESSAGE}), 'ended')
        self.assertEqual(self.matrix.sent, [])
        result = inspect_messages(self.model.seen[1])['results'][0]
        self.assertEqual(result['status'], 'error')
        self.assertIn('room_id', result['output'])

    def test_it_cannot_speak_in_a_room_it_is_not_in(self):
        i = self.inside([call("send_matrix", room_id="!other:zaum.ai", text="hi"), DONE])
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.assertEqual(self.matrix.sent, [])
        self.assertIn("is not one of your rooms", self.model.seen[1][-1]["content"])


class ReadingToolsTest(unittest.TestCase):
    def setUp(self):
        self.matrix, self.being = FakeMatrix(), FakeBeing()
        self.state = Path(tempfile.mkdtemp()) / "state.json"
        self.repo = Path(tempfile.mkdtemp())
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "BEINGS.md").write_text("# Beings")
        (self.repo / ".git").mkdir()

    def run_tool(self, name, **args):
        i = provision_inside({**CFG, "repo_dir": str(self.repo)}, self.matrix, self.being, FakeModel([]), self.state, memory=MemoryAccess((self.matrix).user_id))
        i.rooms = {ROOM: {"label": None, "members": []}}
        return i, asyncio.run(i._tool(name, args, []))

    def test_read_repo_is_not_available_even_with_a_repository_config(self):
        with self.assertRaisesRegex(PermissionError, "not available"):
            self.run_tool("read_repo", path="docs/BEINGS.md")

    def test_legacy_archive_dispatch_is_not_an_available_tool(self):
        with self.assertRaisesRegex(PermissionError, "not available"):
            self.run_tool("search_archive", query="salmon roe")
        self.assertEqual(self.being.sessions, {})
        self.assertEqual(self.being.turns, [])


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.matrix, self.being = FakeMatrix(), FakeBeing()
        self.state = Path(tempfile.mkdtemp()) / "state.json"

    def test_explicit_reply_is_sent_and_closing_words_stay_local(self):
        model = FakeModel([call("send_matrix", room_id=ROOM, reply_to="$t2", thread="$1", text="Five videos, mostly cooking."),
                           {"call_id": 5, "cost_usd": 0, "message": {"content": "Ask me for more.", "tool_calls": []}}])
        i = provision_inside(CFG, self.matrix, self.being, model, self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "matrix", **MESSAGE, "event_id": "$t2", "thread": "$1"})
        self.assertEqual([(r, x) for r, x, _t in self.matrix.sent],
                         [(ROOM, "Five videos, mostly cooking.")])
        self.assertEqual(self.matrix.relations, [("$t2", "$1")])
        self.assertEqual(self.being.recorded[0]["note"], "Ask me for more.")

    def test_closing_words_are_local_for_matrix_and_dialogue_wakes(self):
        for event in ({"kind": "matrix", **MESSAGE},
                      {"kind": "dialogue", "event_id": "$outside", "room_id": DIALOGUE_ROOM,
                       "sender": OUTSIDE_ID, "body": "The human asked what is on today", "thread": None}):
            with self.subTest(kind=event['kind']):
                matrix, being = FakeMatrix(), FakeBeing()
                i = provision_inside(CFG, matrix, being, FakeModel([ANSWER]), self.state,
                                     memory=MemoryAccess(matrix.user_id))
                self.assertEqual(take(i, being, event), 'ended')
                self.assertEqual(matrix.sent, [])
                self.assertEqual(being.recorded[0]['note'], ANSWER['message']['content'])
                self.assertFalse(any('delivery' in step for step in being.work[1]['steps']))

    def test_doing_nothing_sends_nothing(self):
        i = provision_inside(CFG, self.matrix, self.being, FakeModel([ANSWER]),
                             self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.assertEqual(self.matrix.sent, [])
        self.assertEqual(self.being.recorded[0]["note"], ANSWER['message']['content'])

    def test_when_only_the_outside_woke_it_the_answer_stays_with_the_inside(self):
        self.state.write_text(json.dumps({"session_id": 1}))
        self.being.sessions[1] = {}
        i = provision_inside(CFG, self.matrix, self.being, FakeModel([ANSWER, ANSWER]), self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "outside", "id": 9, "session_id": 1, "body": "opened"})
        self.assertEqual((self.being.turns, self.matrix.sent), ([], []))

    def test_a_turn_may_end_with_a_session_open_and_nothing_asked(self):
        self.state.write_text(json.dumps({"session_id": 1}))
        self.being.sessions[1] = {}
        thinking = {"call_id": 4, "cost_usd": 0, "message": {"content": "Nothing to do with that.", "tool_calls": []}}
        model = FakeModel([thinking])
        i = provision_inside(CFG, self.matrix, self.being, model, self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "outside", "id": 9, "session_id": 1, "body": "opened"})
        self.assertEqual((len(model.seen), self.being.turns, self.matrix.sent), (1, [], []))
        self.assertEqual(self.being.recorded[0]["outcome"], "ended")

    def test_text_without_tools_ends_turn_whatever_woke_it(self):
        for event in ({"kind": "matrix", **MESSAGE}, {"kind": "outside", "id": 9, "session_id": 1, "body": "opened"}):
            being, matrix = FakeBeing(), FakeMatrix()
            being.sessions[1] = {}
            model = FakeModel([ANSWER])
            i = provision_inside(CFG, matrix, being, model, Path(tempfile.mkdtemp()) / "state.json", memory=MemoryAccess((matrix).user_id))
            take(i, being, event)
            self.assertEqual((len(model.seen), matrix.sent, being.turns), (1, [], []), "one model call, nothing sent")
            self.assertEqual(being.recorded[0]["note"], ANSWER['message']['content'])
            self.assertEqual(being.recorded[0]["outcome"], "ended")

    def test_nothing_written_is_silence(self):
        i = provision_inside(CFG, self.matrix, self.being, FakeModel([DONE]), self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.assertEqual(self.matrix.sent, [])


class DialogueTest(unittest.TestCase):
    def test_an_unanswered_request_is_said_to_be_waiting(self):
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        state.write_text(json.dumps({"session_id": 1}))
        being.sessions[1] = {}
        being.turns += [{"id": 1, "session_id": 1, "seq": 1, "speaker": "inside", "body": "search"},
                        {"id": 2, "session_id": 1, "seq": 2, "speaker": "outside", "body": "nothing to add",
                         "refs": {"tools_run": []}},
                        {"id": 3, "session_id": 1, "seq": 3, "speaker": "inside", "body": "confirm?"}]
        model = FakeModel([DONE])
        i = provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess((matrix).user_id))
        take(i, being, {"kind": "outside", "id": 2, "session_id": 1, "body": "nothing to add"})
        situation = inspect_messages(model.seen[0])["situation"]
        self.assertEqual(situation["incoming"][0]["id"], 2)
        self.assertEqual(situation["unanswered_tail"]["request_ids"], [3])

    def test_wake_index_distinguishes_new_matrix_from_unanswered_dialogue(self):
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        state.write_text(json.dumps({"session_id": 1}))
        being.sessions[1] = {}
        being.turns = [
            {"id": 1, "session_id": 1, "seq": 1, "speaker": "outside", "body": "old result"},
            {"id": 2, "session_id": 1, "seq": 2, "speaker": "inside", "body": "first request"},
            {"id": 3, "session_id": 1, "seq": 3, "speaker": "inside", "body": "second request"},
        ]
        model = FakeModel([DONE])
        i = provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess((matrix).user_id))
        take(i, being, {"kind": "matrix", **MESSAGE, "sender": "@peer:zaum.ai"})
        situation = inspect_messages(model.seen[0])["situation"]
        self.assertEqual(situation["incoming"][0]["sender"], "@peer:zaum.ai")
        self.assertNotIn("implicit_reply_event", situation)
        self.assertEqual(situation["unanswered_tail"], {"request_ids": [2, 3], "worker_state": "unknown"})
        self.assertEqual([t["body"] for w in situation["conversations"] if w['scope'] == 'dialogue:session:1' for t in w["recent"]],
                         ["old result", "first request", "second request"])
        self.assertEqual(len(being.turns), 3)
        self.assertEqual(matrix.sent, [])

    def test_private_answer_is_not_an_implicit_publication(self):
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        being.sessions[1] = {}
        being.turns = [
            {"id": 1, "session_id": 1, "seq": 1, "speaker": "inside", "body": "report"},
            {"id": 2, "session_id": 1, "seq": 2, "speaker": "outside", "body": "the report"},
        ]
        model = FakeModel([ANSWER])
        i = provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess((matrix).user_id))
        take(i, being, {"kind": "outside", "id": 2, "session_id": 1, "body": "the report"})
        situation = inspect_messages(model.seen[0])["situation"]
        self.assertEqual(situation["incoming"][0]["id"], 2)
        self.assertEqual(situation["unanswered_tail"]["request_ids"], [])
        self.assertNotIn("implicit_reply_event", situation)
        self.assertNotIn("assistant_text", situation["delivery"])
        self.assertEqual(matrix.sent, [])
        self.assertEqual(being.recorded[-1]["note"], ANSWER["message"]["content"])


class ThreadTest(unittest.TestCase):
    def setUp(self):
        self.matrix, self.being = FakeMatrix(), FakeBeing()
        self.state = Path(tempfile.mkdtemp()) / "state.json"

    def test_waking_thread_and_room_keep_whole_histories_and_reply_targets(self):
        model = FakeModel([DONE])
        i = provision_inside(CFG, self.matrix, self.being, model, self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "matrix", **MESSAGE, "event_id": "$t2", "thread": "$1"},
             {"kind": "matrix", **MESSAGE, "event_id": "$r3", "reply_to": "$old"})
        situation = inspect_messages(model.seen[0])["situation"]
        main, thread = [w for w in situation["conversations"] if w.get("room_id") == ROOM]
        self.assertTrue(main['waking'] and thread['waking'])
        self.assertTrue(thread['recent'][-1]['waking'])
        self.assertEqual(thread["thread"], "$1")
        self.assertEqual([m["event_id"] for m in thread["recent"]], ["$1", "$t2"])
        self.assertIsNone(main["thread"])
        self.assertNotIn("$t2", [m["event_id"] for m in main["recent"]])
        self.assertEqual(situation["reply_targets"][0]["event_id"], "$old")
        self.assertEqual(situation["reply_targets"][0]["body"], "an older message")

    def test_send_matrix_replies_and_posts_in_threads(self):
        model = FakeModel([call("send_matrix", room_id=ROOM, text="yes", reply_to="$1", thread="$1"), DONE])
        i = provision_inside(CFG, self.matrix, self.being, model, self.state, memory=MemoryAccess((self.matrix).user_id))
        take(i, self.being, {"kind": "matrix", **MESSAGE})
        self.assertEqual(self.matrix.relations, [("$1", "$1")])


class MatrixShapeTest(unittest.TestCase):
    def test_messages_carry_their_thread_and_reply_and_lose_the_quoted_fallback(self):
        from inside.matrix import message, new_messages
        reply = message(ROOM, {"event_id": "$r", "sender": "@a", "content": {"body": "> <@b> hi\n\nhello",
                        "m.relates_to": {"m.in_reply_to": {"event_id": "$x"}}}})
        self.assertEqual((reply["reply_to"], reply["thread"], reply["body"]), ("$x", None, "hello"))
        threaded = message(ROOM, {"event_id": "$t", "sender": "@a", "content": {"body": "in thread",
                           "m.relates_to": {"rel_type": "m.thread", "event_id": "$root", "is_falling_back": True,
                                            "m.in_reply_to": {"event_id": "$latest"}}}})
        self.assertEqual((threaded["thread"], threaded["reply_to"]), ("$root", None))
        sync = {"rooms": {"join": {ROOM: {"timeline": {"events": [
            {"type": "m.room.message", "event_id": "$t", "sender": "@a", "origin_server_ts": 2,
             "content": {"body": "x", "m.relates_to": {"rel_type": "m.thread", "event_id": "$root"}}},
            {"type": "m.room.message", "event_id": "$e", "sender": "@a", "origin_server_ts": 3,
             "content": {"body": "* x", "m.relates_to": {"rel_type": "m.replace", "event_id": "$t"}}}]}}}}}
        self.assertEqual([m["event_id"] for m in new_messages(sync, "@me")], ["$t"], "threads wake; edits do not")

    def test_send_builds_the_relation(self):
        from inside.matrix import Matrix
        m = Matrix("https://example.test", "tok", "@me")
        sent = []

        async def req(method, path, **kw):
            if method == "GET" and "/event/" in path:
                return {"event_id": "$x", "sender": "@a", "content": {"body": "q", "m.relates_to": {
                    "rel_type": "m.thread", "event_id": "$root"}}}
            sent.append(kw["json"])
            return {"event_id": "$new"}
        m._req = req
        asyncio.run(m.send(ROOM, "a", "t1", reply_to="$x"))
        self.assertEqual(sent[0]["m.relates_to"], {"rel_type": "m.thread", "event_id": "$root",
                                                   "is_falling_back": False, "m.in_reply_to": {"event_id": "$x"}})
        self.assertEqual(sent[0]["m.mentions"], {"user_ids": ["@a"]})

    def test_a_reply_to_a_threads_first_message_goes_into_the_thread(self):
        from inside.matrix import Matrix
        m = Matrix("https://example.test", "tok", "@me")
        sent = []

        async def req(method, path, **kw):
            if "/event/" in path:
                return {"event_id": "$root", "sender": "@a", "content": {"body": "root"}}
            if "/relations/" in path:
                return {"chunk": [{"event_id": "$child"}]}
            sent.append(kw["json"])
            return {"event_id": "$new"}
        m._req = req
        asyncio.run(m.send(ROOM, "a", "t1", reply_to="$root"))
        self.assertEqual(sent[0]["m.relates_to"], {"rel_type": "m.thread", "event_id": "$root",
                                                   "is_falling_back": False, "m.in_reply_to": {"event_id": "$root"}})


class CenterTest(unittest.TestCase):
    def test_center_identity_stays_without_static_owner_text(self):
        i = provision_inside(CFG, FakeMatrix(), FakeBeing(), FakeModel([]), Path(tempfile.mkdtemp()) / "state.json", memory=MemoryAccess((FakeMatrix()).user_id))
        facts = asyncio.run(i._context())
        self.assertEqual(facts["installation"]["center"]["name"], "Owner")
        self.assertNotIn("purpose", facts["installation"])
        self.assertNotIn("owner_messages", facts)


class SyncGapTest(unittest.TestCase):
    def test_a_limited_timeline_is_named_with_where_to_page_back_from(self):
        from inside.matrix import limited_rooms, wanted
        sync = {"rooms": {"join": {ROOM: {"timeline": {"limited": True, "prev_batch": "p1", "events": []}},
                                   "!quiet": {"timeline": {"limited": False, "events": []}}}}}
        self.assertEqual(limited_rooms(sync), [(ROOM, "p1")])
        events = [{"type": "m.room.message", "event_id": "$a", "sender": "@b", "content": {"body": "hi"}},
                  {"type": "m.room.message", "event_id": "$m", "sender": "@me", "content": {"body": "mine"}}]
        self.assertEqual([m["event_id"] for m in wanted(ROOM, events, "@me")], ["$a"])


class ScheduleTest(unittest.TestCase):
    def test_own_scheduled_messages_wake_and_other_own_messages_do_not(self):
        from inside.matrix import new_messages
        sync = {"rooms": {"join": {ROOM: {"timeline": {"events": [
            {"type": "m.room.message", "event_id": "$s", "sender": "@me", "origin_server_ts": 1,
             "content": {"body": "check TikTok", "zaum.scheduled": 4}},
            {"type": "m.room.message", "event_id": "$o", "sender": "@me", "origin_server_ts": 2,
             "content": {"body": "my own reply"}}]}}}}}
        got = new_messages(sync, "@me")
        self.assertEqual([(m["event_id"], m["scheduled"]) for m in got], [("$s", 4)])

    def test_the_loop_delivers_due_messages_marked_and_records_them(self):
        from inside import runtime
        matrix, being = FakeMatrix(), FakeBeing()
        delivered, sent_extra = [], []
        being.due_schedule = lambda: [{"id": 4, "room_id": SELF_ROOM, "text": "check TikTok", "sent_count": 2}]
        being.schedule_sent = lambda sid, event: delivered.append((sid, event)) or {}

        async def send(room_id, text, txn, reply_to=None, thread=None, extra=None):
            sent_extra.append((txn, extra))
            return "$delivered"
        matrix.send = send
        i = provision_inside(CFG, matrix, being, FakeModel([]), Path(tempfile.mkdtemp()) / "state.json", memory=MemoryAccess((matrix).user_id))

        async def go():
            real = asyncio.sleep
            calls = []

            async def once(s):
                calls.append(s)
                if len(calls) > 1:
                    raise asyncio.CancelledError
            runtime.asyncio.sleep = once
            try:
                await i.schedule_loop()
            except asyncio.CancelledError:
                pass
            finally:
                runtime.asyncio.sleep = real
        asyncio.run(go())
        self.assertEqual(sent_extra[0], ("e2e_inside-sched-4-3", {"zaum.scheduled": 4}))
        self.assertEqual(delivered[0], (4, "$delivered"))


class ResumeTest(unittest.TestCase):
    def test_a_retry_continues_after_what_was_already_done(self):
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        answers = [call("send_matrix", room_id=ROOM, text="Reading now."), ConnectionError("504"),
                   call("update_self", text="Retry continued"), DONE]
        model = FakeModel([])
        seen = []

        def chat(messages, tools=None, **options):
            seen.append(json.loads(json.dumps(messages)))
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        model.chat = chat
        i = provision_inside({**CFG, "repo_dir": tempfile.mkdtemp()}, matrix, being, model, state, memory=MemoryAccess((matrix).user_id))
        self.assertEqual(take(i, being, {"kind": "matrix", **MESSAGE}), "retry")
        self.assertEqual(being.work[1]["state"], "retrying")
        # Something new arrives while the turn waits to be retried; it joins the turn.
        being.enqueue("matrix:$2", "matrix", {"kind": "matrix", **MESSAGE, "event_id": "$2"})
        self.assertEqual(take(i, being), "ended")
        self.assertEqual(len(matrix.sent), 1, "the message sent before the failure is not sent again")
        resumed = seen[2]
        self.assertIn("Sent in", inspect_messages(resumed)["results"][0]["output"])
        self.assertEqual([e["event_id"] for e in inspect_messages(resumed)["situation"]["incoming"]], ["$1", "$2"])
        self.assertEqual([r["outcome"] for r in being.recorded], ["model_unreachable", "ended"])
        self.assertEqual(being.work[1]["state"], "ended")

    def test_a_tool_call_left_unfinished_runs_on_resume_with_the_same_send_id(self):
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        model = FakeModel([DONE])
        i = provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess((matrix).user_id))
        being.enqueue("matrix:$1", "matrix", {"kind": "matrix", **MESSAGE})
        work = being.claim(i.owner, 0)
        # The last attempt saved the model's request to send, then stopped before the send was saved.
        asked = {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {
            "name": "send_matrix", "arguments": json.dumps({"room_id": ROOM, "text": "hi"})}}]}
        being.append_work(1, i.owner, [{"role": "user", "content": "x"}, asked], [{"model": {}}])
        asyncio.run(matrix.send(ROOM, "hi", "e2e_inside-w1-s1"))
        being.finish_work(1, i.owner, "retry")
        work = being.claim(i.owner, 0)
        outcome, record = asyncio.run(i.turn(work))
        self.assertEqual(outcome, "ended", record["error"])
        self.assertTrue(next(s["tool"]["result"] for s in record["steps"] if "tool" in s).startswith("Sent in"))
        self.assertEqual(len(matrix.sent), 1, "Matrix shows the repeated send once")


if __name__ == "__main__":
    unittest.main()


class ShownTest(unittest.TestCase):
    """What is shown by default is limited in length, says so, and says how to read the rest."""

    def test_a_long_turn_is_shown_by_its_start_with_its_length_and_how_to_read_on(self):
        from inside.runtime import _turn_text
        turn = {"id": 168, "seq": 25, "speaker": "inside", "body": "x" * 50, "refs": {}}
        self.assertEqual(_turn_text(turn, 100), "[25] inside: " + "x" * 50)
        text = _turn_text(turn, 20)
        self.assertTrue(text.startswith("[25] inside: " + "x" * 20 + "\n[Shown: the first 20 of 50 characters"))
        self.assertIn("SELECT substr(body, 21, 20) FROM being.dialogue WHERE id = 168", text)

    def test_a_turn_says_when_it_was_said_in_utc(self):
        # Roe's inside restated a six-hour-old outside report as new on 2026-11-13; each turn now carries its time.
        from inside.runtime import _turn_text
        turn = {"id": 1, "seq": 284, "speaker": "outside", "body": "Following 6.", "refs": {"tools_run": ["touch"]},
                "created_at": "2026-11-13T08:06:52.580051-08:00"}
        self.assertEqual(_turn_text(turn, 100), "[284] 2026-11-13 16:06:52 UTC outside (ran touch): Following 6.")

    def test_a_request_every_route_refuses_for_its_size_is_not_an_outage(self):
        from inside.runtime import too_large
        refused = 'HTTP 502: {"attempts":[{"route":"a","status":413},{"route":"b","status":413}]}'
        self.assertTrue(too_large(refused))
        self.assertFalse(too_large(refused.replace('"status":413}]', '"status":503}]')))
        self.assertFalse(too_large("connection refused"))


class RecallTest(unittest.TestCase):
    """Its own memory is open to an inside on any waking, without asking its outside."""

    def test_recall_searches_its_store_and_shows_the_passage_and_where_to_read_it_whole(self):
        being, matrix = FakeBeing(), FakeMatrix()
        asked = []
        long = "x" * 900 + " the Goodyear blimp came by " + "y" * 900
        being.query_store = lambda sql, params=None: (asked.append((sql, params)), {"rows": [
            {"source": "being.dialogue", "id": 7, "at": "2026-11-10T23:00:00+00:00", "what": "session 1, turn 3, outside",
             "text": long}]})[1]
        model = FakeModel([call("recall", words="Goodyear blimp"), ANSWER])
        i = provision_inside(CFG, matrix, being, model, Path(tempfile.mkdtemp()) / "state.json", memory=MemoryAccess((matrix).user_id))
        take(i, being, {"kind": "matrix", **MESSAGE})
        result = inspect_messages(model.seen[1])["results"][0]["output"]
        self.assertIn("being.dialogue id 7, 1828 characters", result)
        self.assertIn("the Goodyear blimp came by", result)
        self.assertLess(len(result), 1500, "the passage, not the whole")
        self.assertIn("strpos(lower(body), lower($1))", asked[0][0])
        self.assertEqual(asked[0][1], ["Goodyear blimp"])
        self.assertEqual((matrix.sent, being.turns), ([], []), "looking sends nothing and asks nothing of the outside")
        being.query_store = lambda sql, params=None: (asked.append((sql, params)), {"rows": []})[1]
        self.assertIn("Nothing in your memory holds", i._recall("it's", "'; DROP TABLE being.dialogue; --"))
        self.assertEqual(asked[-1][1], ["it's", "'; DROP TABLE being.dialogue; --"])



class SavedAnswerTest(unittest.TestCase):
    def test_saved_closing_text_never_sends_and_new_input_is_not_lost(self):
        import copy
        for delivered in (False, True):
            for new_input in (False, True):
                with self.subTest(historical_delivery=delivered, new_input=new_input):
                    matrix, being = FakeMatrix(), FakeBeing()
                    state = Path(tempfile.mkdtemp()) / 'state.json'
                    later = {"call_id": 4, "cost_usd": 0,
                             "message": {"content": "Second note.", "tool_calls": []}}
                    model = FakeModel([ANSWER, later])
                    i = provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess(matrix.user_id))
                    self.assertEqual(take(i, being, {"kind": "matrix", **MESSAGE}), 'ended')
                    if delivered:
                        being.work[1]['steps'].append({'delivery': {'room_id': ROOM,
                            'reply_to': '$1', 'event': '$historical', 'text': ANSWER['message']['content']}})
                    historical = copy.deepcopy(being.work[1]['steps'])
                    being.work[1]['state'] = 'retrying'
                    if new_input:
                        being.enqueue('matrix:$2', 'matrix', {"kind": "matrix", **MESSAGE, 'event_id': '$2'})
                    self.assertEqual(take(i, being), 'ended')
                    self.assertEqual(matrix.sent, [])
                    self.assertEqual(len(model.seen), 2 if new_input else 1)
                    self.assertEqual(being.recorded[-1]['note'], 'Second note.' if new_input else ANSWER['message']['content'])
                    self.assertEqual(being.work[1]['steps'][:len(historical)], historical)

    def test_send_definition_is_exactly_the_main_grant_definition(self):
        import ast
        from inside.runtime import TOOLS
        from inside.extensions import definition_sha256
        # Pin the reviewed main baseline so a later branch merge cannot weaken this check.
        baseline_source = Path('tests/fixtures/send_matrix_definition.txt').read_text().rstrip('\n')
        baseline = ast.literal_eval(baseline_source)
        def definition(text):
            tree = ast.parse(text)
            assignment = next(n for n in tree.body if isinstance(n, ast.Assign)
                              and any(isinstance(t, ast.Name) and t.id == 'TOOLS' for t in n.targets))
            for node in assignment.value.elts:
                if isinstance(node, ast.Dict):
                    tool = ast.literal_eval(node)
                    if tool['function']['name'] == 'send_matrix':
                        return ast.get_source_segment(text, node), tool
        current_source, current = definition(Path('inside/runtime.py').read_text())
        self.assertEqual(current_source, baseline_source)
        self.assertEqual(current, baseline)
        self.assertEqual(definition_sha256(current), '28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295')
        self.assertNotIn('reply', {t['function']['name'] for t in TOOLS})
        self.assertIn('ask_outside', {t['function']['name'] for t in TOOLS})
