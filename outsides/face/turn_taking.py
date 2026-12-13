"""Rung 0 deterministic semantic turn-taking classifier (<1ms, zero inference).

Decides whether a streaming partial transcript represents a completed user turn
("reply"), an incomplete/mid-thought pause ("wait"), or empty/filler noise
("ignore") so ZAUM does not cut the speaker off mid-sentence or waste LLM/TTS
calls on hesitations.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

TurnAction = Literal["reply", "wait", "ignore"]

NATURAL_PAUSE_MS = 1200
LONG_SILENCE_MS = 3200

_WORD_RE = re.compile(r"[a-z0-9']+")

FILLER_WORDS = frozenset({
    "ah",
    "ahh",
    "eh",
    "er",
    "err",
    "hm",
    "hmm",
    "hmmm",
    "huh",
    "mhm",
    "mm",
    "mmm",
    "oh",
    "uh",
    "uhh",
    "uhm",
    "um",
    "umm",
})

SHORT_COMMANDS = frozenset({
    "bye",
    "cancel",
    "continue",
    "done",
    "go",
    "hello",
    "help",
    "hey",
    "hi",
    "nevermind",
    "no",
    "nope",
    "ok",
    "okay",
    "pause",
    "repeat",
    "resume",
    "skip",
    "stop",
    "thanks",
    "wait",
    "yeah",
    "yep",
    "yes",
})

TRAILING_CONTINUERS = frozenset({
    # Conjunctions & subordinators
    "although",
    "and",
    "because",
    "but",
    "if",
    "nor",
    "or",
    "since",
    "so",
    "than",
    "then",
    "though",
    "unless",
    "until",
    "whereas",
    "whether",
    "while",
    "yet",
    # Complementizers & relative pronouns
    "that",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "whose",
    # Prepositions
    "about",
    "after",
    "against",
    "around",
    "at",
    "before",
    "between",
    "by",
    "during",
    "for",
    "from",
    "in",
    "into",
    "like",
    "of",
    "on",
    "onto",
    "over",
    "through",
    "to",
    "toward",
    "towards",
    "under",
    "with",
    "within",
    "without",
    # Determiners / articles / possessives
    "a",
    "an",
    "any",
    "each",
    "every",
    "my",
    "our",
    "some",
    "the",
    "their",
    "these",
    "this",
    "those",
    "your",
    # Trailing auxiliaries / discourse hedges / hesitations
    "actually",
    "am",
    "are",
    "basically",
    "be",
    "been",
    "being",
    "can",
    "could",
    "had",
    "has",
    "have",
    "is",
    "just",
    "might",
    "must",
    "really",
    "should",
    "very",
    "was",
    "well",
    "were",
    "will",
    "would",
    *FILLER_WORDS,
})


@dataclass(frozen=True, slots=True)
class TurnDecision:
    action: TurnAction
    reason: str
    suggested_wait_ms: int = 0


def _remaining_wait_ms(silence_ms: int, target_ms: int) -> int:
    remaining = max(0, target_ms - max(0, silence_ms))
    if remaining == 0:
        return 0
    return min(1500, max(400, remaining))


def evaluate_turn_end(text: str, *, silence_ms: int = 0) -> TurnDecision:
    """Classify whether a streaming transcript is ready for a reply, should wait, or be ignored."""
    stripped = (text or "").strip()
    if not stripped:
        return TurnDecision(action="ignore", reason="empty", suggested_wait_ms=0)

    words = _WORD_RE.findall(stripped.lower())
    if not words:
        return TurnDecision(action="ignore", reason="non_verbal", suggested_wait_ms=0)

    if all(w in FILLER_WORDS for w in words):
        return TurnDecision(action="ignore", reason="filler_only", suggested_wait_ms=0)

    # Long silence overrides incomplete-clause holds once real words were spoken.
    if silence_ms >= LONG_SILENCE_MS:
        return TurnDecision(action="reply", reason="long_silence", suggested_wait_ms=0)

    # Trailing ellipsis or continuation punctuation signals an unfinished thought.
    if stripped.endswith("...") or stripped.endswith("…"):
        return TurnDecision(
            action="wait",
            reason="trailing_ellipsis",
            suggested_wait_ms=_remaining_wait_ms(silence_ms, LONG_SILENCE_MS),
        )
    if stripped[-1] in (",", ";", ":", "-", "—"):
        return TurnDecision(
            action="wait",
            reason="trailing_punctuation",
            suggested_wait_ms=_remaining_wait_ms(silence_ms, LONG_SILENCE_MS),
        )

    # Explicit terminal punctuation (?, !, or single period) completes the turn immediately.
    if stripped[-1] in ("?", "!", "."):
        return TurnDecision(action="reply", reason="terminal_punctuation", suggested_wait_ms=0)

    # Short standalone commands ("stop", "wait", "yes", "no", etc.) reply immediately.
    if len(words) == 1 and words[0] in SHORT_COMMANDS:
        return TurnDecision(action="reply", reason="short_command", suggested_wait_ms=0)

    # Trailing conjunction, preposition, determiner, or hesitation -> hold off.
    if words[-1] in TRAILING_CONTINUERS:
        return TurnDecision(
            action="wait",
            reason="trailing_continuer",
            suggested_wait_ms=_remaining_wait_ms(silence_ms, LONG_SILENCE_MS),
        )

    # Complete clause after natural pause -> reply.
    if silence_ms >= NATURAL_PAUSE_MS:
        return TurnDecision(action="reply", reason="complete_clause_pause", suggested_wait_ms=0)

    # Brief pause without terminal punctuation -> wait up to natural pause threshold.
    return TurnDecision(
        action="wait",
        reason="brief_pause",
        suggested_wait_ms=max(200, NATURAL_PAUSE_MS - max(0, silence_ms)),
    )
