import base64
import json
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from client.signing import (CERT, CERT_SIGNATURE, MAX_CERT_S, Refused, SessionCredential, Verifier,
                               certificate_bytes)


def device():
    """A software stand-in for a TPM key: P-256, signing r||s as Windows CNG does."""
    key = ec.generate_private_key(ec.SECP256R1())
    spki = base64.b64encode(key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode()

    def sign(message: bytes) -> bytes:
        r, s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return spki, sign


class CertificateTest(unittest.TestCase):
    def setUp(self):
        self.spki, self.dev_sign = device()
        self.verifier = Verifier(sides={}, being="roevweight", devices={self.spki: "outside"})

    def cred(self, side="outside", being="roevweight", lifetime=3600):
        return SessionCredential(being, side, self.spki, self.dev_sign, lifetime_s=lifetime)

    def test_certified_session_key_is_the_devices_side(self):
        h = self.cred().sign("GET", "/turns", b"", now=10_000)
        self.assertEqual(self.verifier.verify(h, "GET", "/turns", b"", now=10_000), "outside")

    def test_session_key_renews_before_expiry(self):
        c = self.cred(lifetime=7200)
        first = c.sign("GET", "/turns", b"", now=10_000)[CERT]
        self.assertEqual(c.sign("GET", "/turns", b"", now=10_000 + 3000)[CERT], first)
        renewed = c.sign("GET", "/turns", b"", now=10_000 + 6500)
        self.assertNotEqual(renewed[CERT], first)
        self.assertEqual(self.verifier.verify(renewed, "GET", "/turns", b"", now=10_000 + 6500), "outside")

    def test_expired_certificate_refused(self):
        h = self.cred(lifetime=3600).sign("GET", "/turns", b"", now=10_000)
        with self.assertRaisesRegex(Refused, "not valid now|from the server's clock"):
            self.verifier.verify(h, "GET", "/turns", b"", now=10_000 + 3700)

    def test_unknown_or_removed_device_refused(self):
        h = self.cred().sign("GET", "/turns", b"", now=10_000)
        with self.assertRaisesRegex(Refused, "unknown or removed device"):
            Verifier(sides={}, being="roevweight", devices={}).verify(h, "GET", "/turns", b"", now=10_000)

    def test_certificate_for_another_side_or_being_refused(self):
        for kw in ({"side": "inside"}, {"being": "zaumai"}):
            h = self.cred(**kw).sign("GET", "/turns", b"", now=10_000)
            with self.assertRaisesRegex(Refused, "certificate is for"):
                self.verifier.verify(h, "GET", "/turns", b"", now=10_000)

    def test_certificate_signed_by_another_device_refused(self):
        h = self.cred().sign("GET", "/turns", b"", now=10_000)
        _, other_sign = device()
        h[CERT_SIGNATURE] = base64.b64encode(other_sign(base64.b64decode(h[CERT]))).decode()
        with self.assertRaisesRegex(Refused, "bad certificate signature"):
            self.verifier.verify(h, "GET", "/turns", b"", now=10_000)

    def test_certificate_lifetime_over_limit_refused(self):
        h = self.cred().sign("GET", "/turns", b"", now=10_000)
        cert = json.loads(base64.b64decode(h[CERT]))
        long = certificate_bytes("roevweight", "outside", cert["session_key"], 0, MAX_CERT_S + 1)
        h[CERT], h[CERT_SIGNATURE] = base64.b64encode(long).decode(), base64.b64encode(self.dev_sign(long)).decode()
        with self.assertRaisesRegex(Refused, "valid for more than"):
            self.verifier.verify(h, "GET", "/turns", b"", now=10_000)

    def test_request_signed_by_another_session_key_refused(self):
        a = self.cred().sign("GET", "/turns", b"", now=10_000)
        b = self.cred().sign("GET", "/turns", b"", now=10_000)
        a[CERT], a[CERT_SIGNATURE] = b[CERT], b[CERT_SIGNATURE]
        with self.assertRaisesRegex(Refused, "not signed by the certified session key"):
            self.verifier.verify(a, "GET", "/turns", b"", now=10_000)

    def test_lifetime_over_limit_cannot_be_issued(self):
        with self.assertRaises(ValueError):
            self.cred(lifetime=MAX_CERT_S + 1)


if __name__ == "__main__":
    unittest.main()
