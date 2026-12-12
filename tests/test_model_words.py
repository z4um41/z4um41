"""How the model API keeps a chat call's words (apis/model/db/004_call_text.sql)."""
import hashlib
import json
import unittest

from apis.model.app import words_parts


class WordsPartsTest(unittest.TestCase):
    def test_tools_first_then_messages_each_hashed_by_its_sorted_json(self):
        payload = {"tools": [{"type": "function", "function": {"name": "send_matrix"}}],
                   "messages": [{"role": "system", "content": "You are roe."}, {"content": "hi", "role": "user"}]}
        parts = words_parts(payload)
        self.assertEqual([(seq, role) for seq, role, _, _ in parts], [(0, "tools"), (1, "system"), (2, "user")])
        _, _, sha, text = parts[2]
        self.assertEqual(text, '{"content": "hi", "role": "user"}')
        self.assertEqual(sha, hashlib.sha256(text.encode()).hexdigest())

    def test_the_same_message_in_another_call_is_the_same_part(self):
        a = words_parts({"messages": [{"role": "system", "content": "same"}, {"role": "user", "content": "one"}]})
        b = words_parts({"messages": [{"content": "same", "role": "system"}, {"role": "user", "content": "two"}]})
        self.assertEqual(a[0][2], b[0][2])
        self.assertNotEqual(a[1][2], b[1][2])
        self.assertEqual(a[0][0], 1)


if __name__ == "__main__":
    unittest.main()
