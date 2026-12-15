"""Corporate Slack Agent Outside for ZAUM (severable outside)."""
from .app import create_slack_app
from .drafts import DraftApprovalStore, PendingDraft, render_full_slack_blocks, split_full_slack_text
from .prime_messages import PrimeMessageApprovalError, PrimeMessageBroker, PrimeUser
from .security import (
    LinkRule,
    ReleaseGate,
    SlackSecurityError,
    TrustedLinkPolicy,
    validate_bot_token,
    verify_slack_signature,
)
from .window import ChannelWindowState, RollingSlackWindow, SlackWindowMessage

__all__ = [
    "ChannelWindowState",
    "DraftApprovalStore",
    "LinkRule",
    "PendingDraft",
    "PrimeMessageApprovalError",
    "PrimeMessageBroker",
    "PrimeUser",
    "ReleaseGate",
    "RollingSlackWindow",
    "SlackSecurityError",
    "SlackWindowMessage",
    "TrustedLinkPolicy",
    "create_slack_app",
    "render_full_slack_blocks",
    "split_full_slack_text",
    "validate_bot_token",
    "verify_slack_signature",
]
