"""Stored rolling Slack message window (20-40 messages) with rolled-off summaries."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class SlackWindowMessage:
    ts: str
    user: str
    text: str
    thread_ts: str | None = None


@dataclass
class ChannelWindowState:
    messages: list[SlackWindowMessage] = field(default_factory=list)
    rolled_off_summary: str = ""
    rolled_off_count: int = 0


def _default_summarizer(previous_summary: str, rolled_off: list[SlackWindowMessage]) -> str:
    snippets = [f"{m.user}: {m.text.strip()[:120]}" for m in rolled_off if m.text.strip()]
    chunk = "; ".join(snippets[:8])
    if len(snippets) > 8:
        chunk += f" (+{len(snippets) - 8} more)"
    if previous_summary:
        combined = f"{previous_summary}\n- {chunk}" if chunk else previous_summary
        return combined[-1600:]
    return f"- {chunk}" if chunk else ""


class RollingSlackWindow:
    """Bounded per-channel/thread rolling window keeping 20-40 recent messages + rolled-off summary."""

    def __init__(
        self,
        *,
        min_keep: int = 20,
        max_messages: int = 40,
        summarizer: Callable[[str, list[SlackWindowMessage]], str] = _default_summarizer,
    ) -> None:
        if min_keep < 1 or max_messages <= min_keep:
            raise ValueError("Require 1 <= min_keep < max_messages")
        self.min_keep = min_keep
        self.max_messages = max_messages
        self._summarizer = summarizer
        self._channels: dict[str, ChannelWindowState] = {}

    def append(self, channel_key: str, msg: SlackWindowMessage) -> ChannelWindowState:
        state = self._channels.setdefault(channel_key, ChannelWindowState())
        if any(existing.ts == msg.ts for existing in state.messages):
            return state
        state.messages.append(msg)
        if len(state.messages) > self.max_messages:
            cut = len(state.messages) - self.min_keep
            rolled = state.messages[:cut]
            state.messages = state.messages[cut:]
            state.rolled_off_summary = self._summarizer(state.rolled_off_summary, rolled)
            state.rolled_off_count += len(rolled)
        return state

    def get(self, channel_key: str) -> ChannelWindowState:
        return self._channels.get(channel_key, ChannelWindowState())

    def render_context(self, channel_key: str) -> dict[str, Any]:
        state = self.get(channel_key)
        return {
            "channel_key": channel_key,
            "rolled_off_count": state.rolled_off_count,
            "rolled_off_summary": state.rolled_off_summary,
            "messages": [
                {"ts": m.ts, "user": m.user, "text": m.text, "thread_ts": m.thread_ts}
                for m in state.messages
            ],
        }
