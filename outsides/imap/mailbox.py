"""Read-only IMAP4_SSL mailbox reader."""
from __future__ import annotations

import imaplib
import re


class Mailbox:
    def __init__(self, host: str, port: int, account: str, password: str, folder: str, timeout_s: float):
        self.conn = imaplib.IMAP4_SSL(host, port, timeout=timeout_s)
        self.folder = folder
        try:
            self.conn.login(account, password)
        except imaplib.IMAP4.error as error:
            raise PermissionError(f"IMAP login refused for {account}: {error}") from error
        status, data = self.conn.select(folder, readonly=True)
        if status != "OK":
            raise RuntimeError(f"IMAP select {folder} failed: {data}")
        status, data = self.conn.response("UIDVALIDITY")
        if not data or data[0] is None:
            raise RuntimeError("IMAP server gave no UIDVALIDITY")
        self.uidvalidity = int(data[0])

    def newest(self) -> int:
        status, data = self.conn.status(self.folder, "(UIDNEXT)")
        found = status == "OK" and re.search(rb"UIDNEXT (\d+)", data[0])
        if not found:
            raise RuntimeError(f"IMAP status failed: {data}")
        return int(found.group(1)) - 1

    def after(self, uid: int, limit: int) -> list[int]:
        status, data = self.conn.uid("search", None, f"UID {uid + 1}:*")
        if status != "OK":
            raise RuntimeError(f"IMAP search failed: {data}")
        return sorted(u for u in (int(x) for x in data[0].split()) if u > uid)[:limit]

    def fetch(self, uid: int) -> bytes:
        status, data = self.conn.uid("fetch", str(uid), "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            raise RuntimeError(f"IMAP fetch {uid} failed: {status}")
        if not re.search(rb"UID %d\b" % uid, data[0][0]) and not any(
            isinstance(d, bytes) and re.search(rb"UID %d\b" % uid, d) for d in data
        ):
            raise RuntimeError(f"IMAP returned another message for UID {uid}")
        return data[0][1]

    def close(self) -> None:
        try:
            self.conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
