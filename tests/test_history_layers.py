import unittest

from history.layers import Layers


class Store:
    def __init__(self):
        self.rows = []

    def summaries(self, scope):
        return [dict(r) for r in self.rows if r["scope"] == scope]

    def add_summary(self, scope, level, covers, text, route=None, call_id=None):
        first = str(covers[0])
        if any(r["scope"] == scope and r["level"] == level and str(r["covers"][0]) == first for r in self.rows):
            return {"id": None, "stored": False}
        self.rows.append({"id": len(self.rows) + 1, "scope": scope, "level": level, "covers": covers, "text": text})
        return {"id": len(self.rows), "stored": True}


class Model:
    def __init__(self):
        self.calls = []

    def chat(self, messages, tools=None, kind="chat"):
        self.calls.append((kind, messages[1]["content"]))
        return {"call_id": len(self.calls), "route": "r", "message": {"content": f"summary {len(self.calls)}"}}


def items(n):
    return [{"key": i, "body": f"turn {i}"} for i in range(1, n + 1)]


class LayersTest(unittest.TestCase):
    def setUp(self):
        self.store, self.model = Store(), Model()
        self.layers = Layers("prime", "outside", self.store, self.model, block=2)

    def build(self, n):
        return self.layers.build("s", items(n), lambda i: i["body"])

    def test_raw_items_stay_raw_until_two_blocks(self):
        shown, raw = self.build(3)
        self.assertEqual((shown, [i["key"] for i in raw]), ([], [1, 2, 3]))
        self.assertEqual(self.model.calls, [])

    def test_at_two_blocks_the_oldest_block_becomes_one_summary_made_once(self):
        shown, raw = self.build(4)
        self.assertEqual([i["key"] for i in raw], [3, 4])
        self.assertEqual([(s["level"], s["covers"]) for s in shown], [(0, ["1", "2"])])
        self.assertEqual(self.model.calls, [("summary", "turn 1\n\n---\n\nturn 2")])
        self.build(5)
        self.assertEqual(len(self.model.calls), 1, "nothing is summarized again")

    def test_summaries_are_summarized_the_same_way_a_level_up(self):
        shown, raw = self.build(10)
        # raw 9-10; level 0: (1,2) (3,4) (5,6) (7,8): at four, the oldest two became one level-1 summary
        self.assertEqual([i["key"] for i in raw], [9, 10])
        self.assertEqual([(s["level"], len(s["covers"])) for s in shown], [(1, 2), (0, 2), (0, 2)])
        self.assertEqual([k for k, _ in self.model.calls], ["summary"] * 5)
        self.assertEqual(self.build(10), (shown, raw), "built again, nothing changes and nothing is rerun")
        self.assertEqual(len(self.model.calls), 5)


class SummaryRoomTest(unittest.TestCase):
    """Issue #30: each summary is told its room in the side's context, derived from context_budget_tokens."""

    def test_room_is_half_the_budget_over_the_slots_in_words(self):
        from history.layers import summary_room
        self.assertEqual(summary_room(32000, 10, 2), (40, 300))
        self.assertEqual(summary_room(64000, 10, 1), (20, 1200))
        self.assertEqual(summary_room(100, 50, 3), (300, 1), "never below one word")

    def test_the_summarizer_is_told_its_room_and_level_count(self):
        store, model = Store(), Model()
        seen = []
        model.chat = lambda messages, tools=None, kind="chat": (seen.append(messages[0]["content"]) or
                                                                {"call_id": 1, "route": "r",
                                                                 "message": {"content": "s"}})
        layers = Layers("prime", "outside", store, model, block=2, budget=8000)
        layers.build("s", items(4), lambda i: i["body"])
        self.assertEqual(seen[0],
            "The following stretch contains 2 messages from prime's outside history. "
            "These messages are leaving the raw section of this side's context; "
            "the summary takes their place there. The requested output is one summary, about 750 words.")
        layers._summarize(1, ["older summary", "next summary"], levels=2)
        self.assertEqual(seen[1],
            "The following stretch contains 2 summaries from prime's outside history. "
            "The summary takes the place of these summaries in this side's context. "
            "The requested output is one summary, about 375 words.")

    def test_invalid_budgets_are_refused_before_any_summary_call(self):
        from unittest import mock
        from history.layers import summary_room
        for bad in (0, -100, True, 1.5, "32000", None):
            with self.subTest(explicit=bad):
                if bad is None:
                    continue  # None means "read the setting", covered below
                with self.assertRaises(ValueError):
                    Layers("prime", "outside", Store(), Model(), block=2, budget=bad)
        with self.assertRaises(ValueError):
            summary_room(-100, 10, 1)
        for bad in (0, True, 2.5, "64000"):
            with self.subTest(configured=bad), \
                    mock.patch("runtime_config.being", return_value={"history_block": 2,
                                                                     "context_budget_tokens": {"outside": bad}}):
                model = Model()
                with self.assertRaises(ValueError):
                    Layers("prime", "outside", Store(), model).build("s", items(4), lambda i: i["body"])
                self.assertEqual(model.calls, [])

    def test_an_overlong_summary_is_stored_whole(self):
        store, model = Store(), Model()
        long = "word " * 5000
        model.chat = lambda messages, tools=None, kind="chat": {"call_id": 1, "route": "r",
                                                                "message": {"content": long}}
        Layers("prime", "outside", store, model, block=2, budget=8000).build("s", items(4), lambda i: i["body"])
        self.assertEqual(store.rows[0]["text"], long.strip(), "stored as written, never cut to the allowance")

    def test_the_budget_comes_from_the_beings_settings(self):
        layers = Layers("prime", "inside", Store(), Model())
        self.assertEqual((layers.block, layers.budget), (10, 32000))


if __name__ == "__main__":
    unittest.main()
