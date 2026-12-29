"""Unit tests for intent-gated barge-in backchannel classification."""
from __future__ import annotations

import pytest

from outsides.face.twilio import is_backchannel


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "mm-hmm",
        "uh-huh",
        "yeah",
        "yes.",
        "okay",
        "right",
        "got it",
        "makes sense",
        "oh yeah",
        "yeah right",
        "um",
        "hmm",
        "cool!",
        "thanks",
    ],
)
def test_backchannels_do_not_interrupt(text: str):
    assert is_backchannel(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "wait",
        "hold on a second",
        "stop talking",
        "actually I meant the other one",
        "no that's not right",
        "can I ask you something",
        "call Ryan at 310 497 5112",
        "switch to a different voice now",
    ],
)
def test_real_interruptions_do_interrupt(text: str):
    assert is_backchannel(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "stop",
        "stop stop",
        "no no stop stop",
        "shush",
        "be quiet",
        "pause",
        "hold on",
        "wait a second",
    ],
)
def test_shush_cues_clear_silently_without_reply(text: str):
    from outsides.face.twilio import classify_overlap_action

    assert classify_overlap_action(text) == "shush"
