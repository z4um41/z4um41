"""Read-only IMAP watcher posting raw mail facts inward unjudged to Zaum API."""
from __future__ import annotations

import json
import logging
from typing import Any

from outsides.common import ZaumOutsideClient
from .mailbox import Mailbox
from .message import mail_event
from .store import Store

log = logging.getLogger("zaum.outside.imap")


class ImapOutside:
    def __init__(
        self,
        client: ZaumOutsideClient,
        store: Store,
        *,
        account: str,
        folder: str = "INBOX",
        batch: int = 20,
        text_chars: int = 4000,
        credential_name: str = "imap-mailbox",
    ):
        self.client = client
        self.store = store
        self.account = account
        self.folder = folder
        self.batch = batch
        self.text_chars = text_chars
        self.credential_name = credential_name

    async def release_imap_credentials(self) -> dict[str, Any]:
        rel = await self.client.release_credential(self.credential_name)
        return rel["value"]

    async def poll_once(self, mailbox: Mailbox) -> int:
        cursor = self.store.cursor(self.account, self.folder)
        if cursor is None or cursor["uidvalidity"] != mailbox.uidvalidity:
            self.store.advance(self.account, self.folder, mailbox.uidvalidity, mailbox.newest())
            log.info("imap cursor initialized at present uidvalidity=%s", mailbox.uidvalidity)
            return 0
        uids = mailbox.after(cursor["uid"], self.batch)
        if not uids:
            return 0
        events = [
            mail_event(
                mailbox.fetch(uid),
                account=self.account,
                id=f"{mailbox.uidvalidity}:{uid}",
                text_chars=self.text_chars,
            )
            for uid in uids
        ]
        txn_id = f"mail.{mailbox.uidvalidity}.{uids[0]}-{uids[-1]}"
        receipt = await self.client.post_dialogue(json.dumps({"events": events}, ensure_ascii=False), transaction_id=txn_id)
        self.store.advance(self.account, self.folder, mailbox.uidvalidity, uids[-1])
        log.info("posted %d imap messages as %s", len(uids), receipt.get("event_id"))
        return len(uids)
