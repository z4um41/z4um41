"""The scripted inference seam and network guard, against the real Inside and Outside loops (#94, slice 1)."""
from tests.harness.memory import MemoryAccess
import socket
import ssl
import tempfile
import unittest
import urllib.request
from pathlib import Path

from tests.harness.inference import (ScriptMismatch, ScriptedModel, Step, answer, calls, kind_is, offers_tool,
                                     text_contains, withholds_tool)
from tests.harness.network import NetworkBlocked, no_network


class ScriptedModelTest(unittest.TestCase):
    def test_a_matching_request_gets_the_scripted_decision_in_the_production_envelope(self):
        m = ScriptedModel("envelope", [Step("first", answer("hello"), expect=[text_contains("hi"), kind_is("chat")])])
        r = m.chat([{"role": "user", "content": "hi there"}], [])
        self.assertEqual(r["message"]["content"], "hello")
        self.assertEqual((r["call_id"], r["finish_reason"], r["cost_usd"]), (1, "stop", 0.0))
        m.assert_complete()

    def test_a_mismatch_is_sticky_even_if_the_caller_swallows_it(self):
        m = ScriptedModel("swallowed", [Step("wants-tool", answer("x"), expect=[offers_tool("sky_now")])])
        try:
            m.chat([{"role": "user", "content": "q"}], tools=[])
        except ScriptMismatch:
            pass  # a production loop would catch this and carry on
        with self.assertRaisesRegex(AssertionError, "wants-tool.*not offered"):
            m.assert_complete()

    def test_an_exhausted_script_and_an_unscripted_api_call_fail(self):
        m = ScriptedModel("exhausted", [])
        with self.assertRaises(ScriptMismatch):
            m.chat([{"role": "user", "content": "q"}])
        with self.assertRaises(ScriptMismatch):
            m.replay(1, "some/route")
        with self.assertRaisesRegex(AssertionError, "script is exhausted.*unscripted model API call 'replay'"):
            m.assert_complete()

    def test_unconsumed_steps_fail(self):
        m = ScriptedModel("unconsumed", [Step("never", answer("x"))])
        with self.assertRaisesRegex(AssertionError, r"never requested: \['never'\]"):
            m.assert_complete()


class ScriptedModelReviewTest(unittest.TestCase):
    """codex-maker's #100 review: a raising predicate, a malformed step and repeated calls."""

    def test_a_predicate_that_raises_is_a_sticky_failure_even_if_swallowed(self):
        def needs_missing_field(request):
            return request["no such field"]
        m = ScriptedModel("raising-predicate", [Step("four-field-check", answer("x"), expect=[needs_missing_field])])
        try:
            m.chat([{"role": "user", "content": "q"}])
        except Exception:
            pass  # production loops catch model errors
        with self.assertRaisesRegex(AssertionError, "four-field-check.*needs_missing_field.*raised KeyError"):
            m.assert_complete()

    def test_a_malformed_step_cannot_pass(self):
        for bad in (Step("neither"), Step("both", answer("x"), error=RuntimeError("boom"))):
            with self.subTest(step=bad.name):
                m = ScriptedModel("malformed", [bad])
                try:
                    m.chat([{"role": "user", "content": "q"}])
                except Exception:
                    pass
                with self.assertRaisesRegex(AssertionError, "malformed"):
                    m.assert_complete()

    def test_an_intentional_scripted_error_is_not_a_harness_failure(self):
        m = ScriptedModel("intentional", [Step("provider-down", error=ConnectionError("scripted outage"))])
        with self.assertRaises(ConnectionError):
            m.chat([{"role": "user", "content": "q"}])
        m.assert_complete()

    def test_repeated_tool_calls_get_distinct_invocation_ids_across_rounds(self):
        m = ScriptedModel("repeated-research", [Step("one", calls(("recall", {}))), Step("two", calls(("recall", {})))])
        first = m.chat([{"role": "user", "content": "q"}])["message"]["tool_calls"][0]["id"]
        second = m.chat([{"role": "user", "content": "q"}])["message"]["tool_calls"][0]["id"]
        self.assertNotEqual(first, second)
        self.assertEqual((first, second), ("r1-call-recall-0", "r2-call-recall-0"))
        m.assert_complete()


class InsideSeamTest(unittest.TestCase):
    """The real inside runtime, through the existing constructor seam, with the existing inside test doubles."""

    def test_a_matrix_wake_reply_through_the_scripted_seam(self):
        from tests.quoted_model import QuotedModel as ScriptedModel
        from tests.harness.grants import provision_inside
        from tests.test_inside_turns import CFG, MESSAGE, ROOM, FakeBeing, FakeMatrix, take
        model = ScriptedModel("inside-reply", [
            Step("reply", calls(("send_matrix", {"room_id": ROOM, "reply_to": "$1", "text": "Hello there."})), expect=[offers_tool("send_matrix")]),
            Step("done", answer(""))])
        matrix, being = FakeMatrix(), FakeBeing()
        state = Path(tempfile.mkdtemp()) / "state.json"
        with no_network():
            take(provision_inside(CFG, matrix, being, model, state, memory=MemoryAccess((matrix).user_id)), being, {"kind": "matrix", **MESSAGE})
        self.assertEqual([(r, t) for r, t, _ in matrix.sent], [(ROOM, "Hello there.")])
        model.assert_complete()

    def test_a_private_wake_withholds_reply(self):
        from tests.quoted_model import QuotedModel as ScriptedModel
        from tests.harness.grants import provision_inside
        from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, take
        model = ScriptedModel("inside-private", [Step("note", answer("noted"), expect=[withholds_tool("reply")])])
        matrix, being = FakeMatrix(), FakeBeing()
        with no_network():
            take(provision_inside(CFG, matrix, being, model, Path(tempfile.mkdtemp()) / "s.json", memory=MemoryAccess((matrix).user_id)), being,
                 {"kind": "scheduled", "id": 20, "n": 1, "text": "hourly look"})
        self.assertEqual(matrix.sent, [])
        model.assert_complete()


class NetworkGuardTest(unittest.TestCase):
    def guarded(self, cls, sock, use):
        """Runs `use(sock)` inside no_network with every real send/connect on `cls` stubbed beforehand, as a
        pre-existing pooled connection would hold them, so nothing can leave even if the guard missed."""
        reached, saved = [], {}
        for name in ("connect", "connect_ex", "send", "sendall", "sendto", "sendmsg", "sendfile"):
            if hasattr(cls, name):
                saved[name] = vars(cls).get(name)
                setattr(cls, name, lambda self, *a, _n=name, **k: reached.append(_n))
        try:
            with self.assertRaises(NetworkBlocked):
                with no_network() as attempts:
                    try:
                        use(sock)
                    except Exception:
                        pass  # caught by the caller: must still fail the run
            self.assertEqual(len(attempts), 1)
        finally:
            for name, real in saved.items():
                delattr(cls, name) if real is None else setattr(cls, name, real)
            sock.close()
        for name in saved:
            self.assertNotIn("<lambda>", getattr(cls, name).__qualname__, "the guard restored every method")
        self.assertEqual(reached, [], "the stubbed real method must never be reached")

    def test_every_send_on_an_open_tcp_or_udp_socket_is_refused(self):
        uses = {"send": lambda s: s.send(b"x"), "sendall": lambda s: s.sendall(b"x"),
                "sendto": lambda s: s.sendto(b"x", ("192.0.2.1", 9)),
                "sendfile": lambda s: s.sendfile(open(__file__, "rb"))}
        if hasattr(socket.socket, "sendmsg"):
            uses["sendmsg"] = lambda s: s.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            for name, use in uses.items():
                with self.subTest(kind=kind, method=name):
                    self.guarded(socket.socket, socket.socket(socket.AF_INET, kind), use)

    def test_sends_on_an_open_tls_socket_are_refused(self):
        tls = lambda: ssl.create_default_context().wrap_socket(socket.socket(socket.AF_INET), server_hostname="x.test",
                                                               do_handshake_on_connect=False)
        for name in ("send", "sendall"):
            with self.subTest(method=name):
                self.guarded(ssl.SSLSocket, tls(), lambda s, n=name: getattr(s, n)(b"x"))

    def test_direct_dns_helpers_are_refused(self):
        for name, arg in (("gethostbyname", "example.test"), ("gethostbyname_ex", "example.test"),
                          ("gethostbyaddr", "192.0.2.1"), ("getnameinfo", ("192.0.2.1", 80)),
                          ("getaddrinfo", "example.test")):
            with self.subTest(helper=name):
                with self.assertRaises(NetworkBlocked):
                    with no_network():
                        try:
                            getattr(socket, name)(arg) if name != "getnameinfo" else socket.getnameinfo(arg, 0)
                        except Exception:
                            pass

    def test_the_guard_restores_every_method_it_shadowed(self):
        names = ("connect", "connect_ex", "send", "sendall", "sendto", "sendmsg", "sendfile")
        before = {(c, n): (n in vars(c), getattr(c, n, None)) for c in (socket.socket, ssl.SSLSocket) for n in names}
        dns = {n: getattr(socket, n) for n in ("getaddrinfo", "gethostbyname", "create_connection")}
        with no_network():
            pass
        after = {(c, n): (n in vars(c), getattr(c, n, None)) for c in (socket.socket, ssl.SSLSocket) for n in names}
        self.assertEqual(before, after)
        self.assertEqual(dns, {n: getattr(socket, n) for n in dns})

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "no Unix-domain sockets on this platform")
    def test_local_unix_ipc_still_works(self):
        a, b = socket.socketpair(socket.AF_UNIX)
        try:
            with no_network() as attempts:
                a.sendall(b"ping")
                a.send(b"!")
                self.assertEqual(b.recv(5), b"ping!")
            self.assertEqual(attempts, [])
        finally:
            a.close()
            b.close()

    def test_network_use_is_refused_and_still_fails_if_caught(self):
        with self.assertRaises(NetworkBlocked):
            with no_network():
                try:
                    urllib.request.urlopen("http://example.test/", timeout=1)
                except Exception:
                    pass  # production code catching the error must not hide the attempt


if __name__ == "__main__":
    unittest.main()
