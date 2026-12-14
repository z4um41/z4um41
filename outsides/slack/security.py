"""Slack request verification, bot-token enforcement, release gate, and trusted link rules."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import re
import time
from typing import Iterable, Mapping, Sequence
from urllib.parse import urlparse


class SlackSecurityError(ValueError):
    """Raised when a Slack request, token, or link rule violates safety invariants."""


_BOT_TOKEN_RE = re.compile(r"^(?:xoxe\.)?xoxb-[A-Za-z0-9-]+$")
_HOSTNAME_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_QUANTIFIER_RE = re.compile(r"\{(\d+)(?:,(\d*))?\}")
_GROUP_REPEAT_RE = re.compile(r"\)\s*\{")
_FORBIDDEN_REGEX_TOKENS_RE = re.compile(r"\(\?|\\[0-9]|\\[bBkpPu]")
_URL_RE = re.compile(r"https?://[^\s<>()\"']+")
MAX_URL_CHARS = 600


def validate_bot_token(token: str) -> str:
    """Enforce that agents post as their own bot token (xoxb-), never as a human user token."""
    cleaned = token.strip()
    if not _BOT_TOKEN_RE.match(cleaned):
        raise SlackSecurityError(
            "Slack agent token must be a bot token (xoxb-... or xoxe.xoxb-...); agents never post as a person"
        )
    return cleaned


def verify_slack_signature(
    *,
    signing_secret: str,
    timestamp: str,
    raw_body: bytes,
    signature: str,
    now_ts: float | None = None,
    max_skew_seconds: int = 300,
) -> bool:
    """Verify Slack v0 HMAC-SHA256 request signature with replay window protection."""
    if not signing_secret or not timestamp or not signature:
        return False
    try:
        ts_val = int(timestamp)
    except ValueError:
        return False
    now = time.time() if now_ts is None else now_ts
    if abs(now - ts_val) > max_skew_seconds:
        return False
    basestring = f"v0:{timestamp}:".encode("utf-8") + raw_body
    digest = hmac.new(signing_secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    expected = f"v0={digest}"
    return hmac.compare_digest(expected, signature)


@dataclass(frozen=True)
class LinkRule:
    """Admin-configured trusted URL rule with ReDoS-safe bounded regex path."""

    rule_id: str
    host: str
    path: str
    purpose: str
    added_by: str = "admin"


def check_link_host(host: str) -> str | None:
    if _HOSTNAME_RE.match(host):
        return None
    return "host must be a single lower-case hostname (e.g. docs.example.com)"


def check_link_path(path: str) -> str | None:
    if len(path) < 1 or len(path) > 400:
        return "path must be 1 to 400 characters"
    if path.startswith("/") or path.startswith("^"):
        return "path starts after the host's leading /"
    unescaped_stars = re.sub(r"\\[*+]", "", path)
    if "*" in unescaped_stars or "+" in unescaped_stars:
        return "path must use bounded {m,n} counts instead of unbounded * or +"
    if _FORBIDDEN_REGEX_TOKENS_RE.search(path):
        return "path may not use lookarounds, named groups, backreferences, or word boundaries"
    if _GROUP_REPEAT_RE.search(path):
        return "do not repeat a parenthesized group with {m,n}; repeat a character class instead"
    if "$" in path.replace(r"\$", ""):
        return "path must not include $; patterns are anchored to end automatically"
    for match in _QUANTIFIER_RE.finditer(path):
        hi = int(match.group(1)) if match.group(2) is None else (
            999999 if match.group(2) == "" else int(match.group(2))
        )
        if hi > 300:
            return "every {m,n} quantifier upper bound must be at most 300"
    try:
        re.compile(f"^(?:{path})$")
    except re.error:
        return "path is not a valid regular expression"
    return None


class TrustedLinkPolicy:
    """Allowlist policy: only link URLs returned in tool url fields or matching trusted rules."""

    def __init__(self, rules: Sequence[LinkRule] = ()) -> None:
        self._rules: list[tuple[LinkRule, re.Pattern[str]]] = []
        for rule in rules:
            self.add_rule(rule)

    def add_rule(self, rule: LinkRule) -> None:
        err = check_link_host(rule.host) or check_link_path(rule.path)
        if err:
            raise SlackSecurityError(f"Invalid link rule {rule.rule_id}: {err}")
        escaped_host = re.escape(rule.host)
        compiled = re.compile(f"^https://{escaped_host}/(?:{rule.path})$")
        self._rules.append((rule, compiled))

    @property
    def rules(self) -> tuple[LinkRule, ...]:
        return tuple(r for r, _ in self._rules)

    def is_allowed(self, url: str, *, tool_result_urls: Iterable[str] = ()) -> bool:
        cleaned = url.strip()
        if not cleaned or len(cleaned) > MAX_URL_CHARS:
            return False
        parsed = urlparse(cleaned)
        if parsed.scheme != "https":
            return False
        if cleaned in set(tool_result_urls):
            return True
        return any(pattern.match(cleaned) is not None for _, pattern in self._rules)

    def sanitize_text_links(
        self,
        text: str,
        *,
        tool_result_urls: Iterable[str] = (),
    ) -> tuple[str, list[str]]:
        """Strip untrusted links from outbound text, returning (sanitized_text, hidden_urls)."""
        allowed_set = set(tool_result_urls)
        hidden: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            raw_url = match.group(0).rstrip(".,;:!?")
            if self.is_allowed(raw_url, tool_result_urls=allowed_set):
                return match.group(0)
            hidden.append(raw_url)
            return "[untrusted link hidden]"

        return _URL_RE.sub(_replace, text), hidden


class ReleaseGate:
    """Routes unreleased corporate agents to a designated test channel until explicitly released."""

    def __init__(
        self,
        *,
        released_agents: Iterable[str] = (),
        test_channel: str,
    ) -> None:
        if not test_channel.strip():
            raise SlackSecurityError("ReleaseGate requires a non-empty test_channel")
        self._released = {a.strip().lower() for a in released_agents if a.strip()}
        self.test_channel = test_channel.strip()

    def is_released(self, agent_name: str) -> bool:
        return agent_name.strip().lower() in self._released

    def resolve_destination(
        self,
        *,
        agent_name: str,
        target_channel: str,
        text: str,
        thread_ts: str | None = None,
    ) -> dict[str, str | None]:
        """Return actual channel, thread_ts, and text after applying the release gate."""
        if self.is_released(agent_name):
            return {
                "channel": target_channel,
                "thread_ts": thread_ts,
                "text": text,
                "rerouted": None,
            }
        banner = f"[shadow:{agent_name} -> {target_channel}]"
        return {
            "channel": self.test_channel,
            "thread_ts": None,
            "text": f"{banner}\n{text}",
            "rerouted": target_channel,
        }


def mrkdwn_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_link(url: str, title: str) -> str:
    return f"<{url}|{mrkdwn_escape(title)}>"


def build_draft_action_blocks(
    *,
    action_id: str,
    summary: str,
    preview: str,
) -> list[dict[str, object]]:
    """Build Block Kit Confirm/Edit/Skip blocks for human-approved external writes."""
    return [
        {
            "type": "section",
            "block_id": f"zaum_draft_note_{action_id}",
            "text": {
                "type": "mrkdwn",
                "text": f"*{mrkdwn_escape(summary)}*\n>{mrkdwn_escape(preview)}",
                "verbatim": True,
            },
        },
        {
            "type": "actions",
            "block_id": f"zaum_draft_buttons_{action_id}",
            "elements": [
                {
                    "type": "button",
                    "action_id": "zaum_confirm",
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "Confirm"},
                    "value": action_id,
                },
                {
                    "type": "button",
                    "action_id": "zaum_edit",
                    "text": {"type": "plain_text", "text": "Edit"},
                    "value": action_id,
                },
                {
                    "type": "button",
                    "action_id": "zaum_skip",
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "Skip"},
                    "value": action_id,
                },
            ],
        },
    ]
