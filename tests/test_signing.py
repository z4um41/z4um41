import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from client.signing import NONCE, SIGNATURE, TIME, Refused, Verifier, public_b64, sign


class SigningTest(unittest.TestCase):
    def setUp(self):
        self.inside, self.stranger = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.verifier = Verifier({public_b64(self.inside): "inside"})

    def test_a_known_key_is_its_side(self):
        h = sign(self.inside, "POST", "/sessions", b'{"a":1}', now=1000)
        self.assertEqual(self.verifier.verify(h, "POST", "/sessions", b'{"a":1}', now=1000), "inside")

    def test_unknown_key_refused(self):
        h = sign(self.stranger, "GET", "/turns", b"", now=1000)
        with self.assertRaisesRegex(Refused, "unknown key"):
            self.verifier.verify(h, "GET", "/turns", b"", now=1000)

    def test_changed_body_path_or_method_refused(self):
        h = sign(self.inside, "POST", "/sessions/1/turns", b'{"body":"x"}', now=1000)
        for method, target, body in (("POST", "/sessions/1/turns", b'{"body":"y"}'),
                                     ("POST", "/sessions/2/turns", b'{"body":"x"}'),
                                     ("PUT", "/sessions/1/turns", b'{"body":"x"}')):
            with self.assertRaisesRegex(Refused, "bad signature"):
                Verifier(dict(self.verifier.sides)).verify(h, method, target, body, now=1000)

    def test_query_is_signed(self):
        h = sign(self.inside, "GET", "/turns?after=1&wait=5", b"", now=1000)
        with self.assertRaisesRegex(Refused, "bad signature"):
            self.verifier.verify(h, "GET", "/turns?after=0&wait=5", b"", now=1000)

    def test_old_or_future_timestamp_refused(self):
        for skew in (-61, 61):
            h = sign(self.inside, "GET", "/turns", b"", now=1000)
            with self.assertRaisesRegex(Refused, "from the server's clock"):
                self.verifier.verify(h, "GET", "/turns", b"", now=1000 + skew)

    def test_replay_refused(self):
        h = sign(self.inside, "GET", "/turns", b"", now=1000)
        self.verifier.verify(h, "GET", "/turns", b"", now=1000)
        with self.assertRaisesRegex(Refused, "nonce already used"):
            self.verifier.verify(h, "GET", "/turns", b"", now=1001)

    def test_missing_header_refused(self):
        h = sign(self.inside, "GET", "/turns", b"", now=1000)
        for name in (TIME, NONCE, SIGNATURE):
            partial = {k: v for k, v in h.items() if k != name}
            with self.assertRaisesRegex(Refused, "missing header"):
                self.verifier.verify(partial, "GET", "/turns", b"", now=1000)


if __name__ == "__main__":
    unittest.main()
