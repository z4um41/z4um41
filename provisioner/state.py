"""Cross-process serialization of birth and root lifecycle operations."""
from contextlib import contextmanager
import fcntl
from functools import wraps
import os
import re


def name(being):
    if not isinstance(being, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', being):
        raise ValueError('Invalid being name')
    return being


@contextmanager
def locked(root, being):
    directory = root / name(being)
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory / 'operation.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def serialized(method):
    @wraps(method)
    def call(self, being, *args, **kwargs):
        with locked(self.root, being):
            return method(self, being, *args, **kwargs)
    return call
