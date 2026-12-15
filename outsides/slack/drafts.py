"""Slack draft approval lifecycle, private-turn isolation, full-text blocks, and web/Slack sync."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
import secrets
from typing import Any

SLACK_SECTION_LIMIT = 2900


def split_full_slack_text(text: str, *, limit: int = SLACK_SECTION_LIMIT) -> list[str]:
    """Split long replies/drafts into clean <=2900-char chunks so Slack shows full text (no 'See more')."""
    cleaned = text.strip()
    if not cleaned:
        return [""]
    if len(cleaned) <= limit:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        window = remaining[:limit]
        split_at = window.rfind("\n\n")
        if split_at < limit // 3:
            split_at = window.rfind("\n")
        if split_at < limit // 3:
            split_at = window.rfind(" ")
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def render_full_slack_blocks(
    text: str,
    *,
    draft_id: str | None = None,
    include_buttons: bool = False,
) -> list[dict[str, Any]]:
    """Render full text across multiple Slack section blocks, optionally with Confirm/Edit/Skip buttons."""
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": chunk}}
        for chunk in split_full_slack_text(text)
    ]
    if include_buttons and draft_id:
        blocks.append({
            "type": "actions",
            "block_id": f"draft_actions_{draft_id}",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Confirm"},
                    "style": "primary",
                    "action_id": "zaum_draft_confirm",
                    "value": draft_id,
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Edit"},
                    "action_id": "zaum_draft_edit",
                    "value": draft_id,
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Skip"},
                    "style": "danger",
                    "action_id": "zaum_draft_skip",
                    "value": draft_id,
                },
            ],
        })
    return blocks


@dataclass
class PendingDraft:
    draft_id: str
    person_id: str
    turn_id: str
    target_channel: str
    body: str
    private_dm_channel: str
    status: str = "pending"  # pending | confirmed | edited | skipped
    decided_by: str | None = None
    decided_via: str | None = None  # slack | web
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    decided_at: str | None = None


class DraftApprovalStore:
    """Tracks per-(person, turn) drafts with private-turn isolation and Slack/web decision sync."""

    def __init__(self) -> None:
        self._drafts: dict[str, PendingDraft] = {}

    def create(
        self,
        *,
        person_id: str,
        turn_id: str,
        target_channel: str,
        body: str,
        private_dm_channel: str,
        draft_id: str | None = None,
    ) -> PendingDraft:
        if not private_dm_channel.startswith("D"):
            raise ValueError("Unconfirmed drafts must stay strictly in the writer's private DM channel")
        did = draft_id or f"drf_{secrets.token_hex(6)}"
        draft = PendingDraft(
            draft_id=did,
            person_id=person_id,
            turn_id=turn_id,
            target_channel=target_channel,
            body=body,
            private_dm_channel=private_dm_channel,
        )
        self._drafts[did] = draft
        return draft

    def get(self, draft_id: str) -> PendingDraft | None:
        return self._drafts.get(draft_id)

    def list_pending(self, *, person_id: str | None = None, turn_id: str | None = None) -> list[PendingDraft]:
        out: list[PendingDraft] = []
        for d in self._drafts.values():
            if d.status != "pending":
                continue
            if person_id is not None and d.person_id != person_id:
                continue
            if turn_id is not None and d.turn_id != turn_id:
                continue
            out.append(d)
        return out

    def decide(
        self,
        draft_id: str,
        *,
        decision: str,
        actor: str,
        source: str = "slack",
        edited_body: str | None = None,
    ) -> PendingDraft:
        draft = self._drafts.get(draft_id)
        if draft is None:
            raise KeyError(f"Unknown draft_id: {draft_id}")
        if decision not in ("confirmed", "edited", "skipped"):
            raise ValueError(f"Unsupported draft decision: {decision}")
        if source not in ("slack", "web"):
            raise ValueError(f"Unsupported decision source: {source}")
        if draft.status != "pending":
            return draft
        if edited_body is not None and decision == "edited":
            draft.body = edited_body
        draft.status = decision
        draft.decided_by = actor
        draft.decided_via = source
        draft.decided_at = datetime.now(timezone.utc).isoformat()
        return draft

    def blocks_for_reply(self, reply_text: str, *, person_id: str) -> list[dict[str, Any]]:
        """Render full reply blocks and attach buttons for any pending draft named in the reply."""
        named_draft: PendingDraft | None = None
        for match in re.finditer(r"\b(drf_[a-zA-Z0-9_-]{4,32})\b", reply_text):
            cand = self._drafts.get(match.group(1))
            if cand is not None and cand.status == "pending" and cand.person_id == person_id:
                named_draft = cand
                break
        return render_full_slack_blocks(
            reply_text,
            draft_id=named_draft.draft_id if named_draft else None,
            include_buttons=named_draft is not None,
        )
