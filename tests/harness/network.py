"""Fail any network use during a harness run (#94, slice 1).

Inside `no_network()`, a socket connection, any send on a socket (including one opened before the guard, such
as a pooled HTTP connection, plain or TLS), or a DNS lookup raises `NetworkBlocked` and is recorded, so a
scenario fails even if production code caught the error. Unix-domain sockets used by the test process itself
are allowed (local IPC); TCP/UDP to any host, including localhost, is not.

Guarded: `socket.socket` and `ssl.SSLSocket` connect, connect_ex, send, sendall, sendto, sendmsg and sendfile
(each where the platform has it; Windows has no sendmsg or AF_UNIX); `socket.create_connection`, `getaddrinfo`,
`gethostbyname`, `gethostbyname_ex`, `gethostbyaddr` and `getnameinfo`.

Coverage limit: this patches Python's `socket` and `ssl` modules in the current process. It does not isolate
subprocesses, C extensions that open or use sockets without those modules, or the operating system.
Scenarios must not start subprocesses that reach the network.
"""
from __future__ import annotations

import contextlib
import socket
import ssl


class NetworkBlocked(AssertionError):
    """Production code tried to reach the network during an offline harness run."""


_INHERITED = object()
AF_UNIX = getattr(socket, "AF_UNIX", None)
SOCKET_METHODS = ("connect", "connect_ex", "send", "sendall", "sendto", "sendmsg", "sendfile")
MODULE_FUNCTIONS = ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                    "getnameinfo")


def _describe(name, args):
    if name in ("connect", "connect_ex") and args:
        return f"{name} {args[0]!r}"
    if name == "sendto" and len(args) >= 2:
        return f"sendto {args[-1]!r}"
    return name


@contextlib.contextmanager
def no_network(attempts: list | None = None):
    attempts = [] if attempts is None else attempts
    saved = []

    def refuse(what):
        attempts.append(what)
        raise NetworkBlocked(f"network use during an offline harness run: {what}")

    def guarded(cls, name, real):
        def method(self, *args, **kwargs):
            if AF_UNIX is not None and self.family == AF_UNIX:
                return real(self, *args, **kwargs)
            refuse(_describe(name, args))
        return method

    # Both classes are shadowed, so a subclass override (ssl.SSLSocket.sendall) can't bypass the guard; methods
    # inherited from the C base `_socket.socket` are shadowed on the Python class and the shadow removed after.
    for cls in (socket.socket, ssl.SSLSocket):
        for name in SOCKET_METHODS:
            if hasattr(cls, name):
                saved.append((cls, name, vars(cls).get(name, _INHERITED)))
                setattr(cls, name, guarded(cls, name, getattr(cls, name)))
    for name in MODULE_FUNCTIONS:
        if hasattr(socket, name):
            saved.append((socket, name, getattr(socket, name)))
            setattr(socket, name, lambda first=None, *a, _n=name, **k: refuse(f"{_n} {first!r}"))
    try:
        yield attempts
    finally:
        for owner, name, real in reversed(saved):
            if real is _INHERITED:
                delattr(owner, name)
            else:
                setattr(owner, name, real)
    if attempts:
        raise NetworkBlocked(f"{len(attempts)} network attempt(s) during an offline harness run: {attempts}")
