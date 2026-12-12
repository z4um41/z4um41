"""Layered history for a model's context (the human, 2026-11-09): any history that fills a context, a session's dialogue
or a room's messages, is held as raw items and summaries of source-linked stretches, each made exactly once.

Each level keeps between one and two blocks of items: raw items at the bottom, then summaries. When a level reaches
two blocks, up to its oldest block becomes one summary at the level above (a smaller whole-item group when
the configured summary route cannot fit the block), stored and never redone, since what it covers
never changes. A context then holds a few long-span summaries, more recent shorter ones, and the latest raw items
verbatim, and grows only slowly however long the history is. The raw history is never changed; each summary
records what it covers, so it can always be opened down to the raw items. The block is in the being's
beings/<being>/runtime.json (history_block).
"""
from __future__ import annotations

from pathlib import Path
import json
from typing import Callable, Optional

from client.client import RequestUnfit

REPO = Path(__file__).resolve().parents[1]

SUMMARIZE = ("The following stretch contains {count} {kind} from {being}'s {side} history. "
             "{replacement} The requested output is one summary, about {words} words.")


def block_size(being: str) -> int:
    import runtime_config
    return int(runtime_config.being(being)["history_block"])


def positive_tokens(value, source: str) -> int:
    """A token budget as given, refused unless it is a positive integer (not a boolean, float or string)."""
    if type(value) is not int or value <= 0:
        raise ValueError(f"{source} must be a positive integer number of tokens, not {value!r}")
    return value


def context_budget(being: str, side: str) -> int:
    """The target tokens for a side's context (beings/<being>/runtime.json, context_budget_tokens), issue #30."""
    import runtime_config
    return positive_tokens(runtime_config.being(being)["context_budget_tokens"][side],
                           f"beings/{being}/runtime.json context_budget_tokens.{side}")


def summary_room(budget: int, block: int, levels: int) -> tuple[int, int]:
    """(slots, words) for one summary of one history: an advisory allowance, not token accounting. Heuristics, both
    stated here: the history's summaries get half the side's target, shown at most two blocks per level, and a token
    is taken as three quarters of a word."""
    positive_tokens(budget, "context budget")
    slots = 2 * block * max(1, levels)
    return slots, max(1, (budget // 2) // slots * 3 // 4)


class Layers:
    """One history's summaries for one side, kept through its being's API and made with the side's summary
    pointer in the model API."""

    def __init__(self, being: str, side: str, client, model, block: Optional[int] = None,
                 budget: Optional[int] = None, max_output_tokens: Optional[int] = None) -> None:
        self.being, self.side, self.client, self.model = being, side, client, model
        self.max_output_tokens = (None if max_output_tokens is None else
                                 positive_tokens(max_output_tokens, "summary max_output_tokens"))
        self.block = block or block_size(being)
        self.budget = (context_budget(being, side) if budget is None
                       else positive_tokens(budget, "Layers budget"))

    def _summarize(self, level: int, texts: list[str], levels: int = 1) -> tuple[str, dict]:
        _, words = summary_room(self.budget, self.block, levels)
        kind = "messages" if level == 0 else "summaries"
        replacement = (
            "These messages are leaving the raw section of this side's context; "
            "the summary takes their place there." if level == 0 else
            "The summary takes the place of these summaries in this side's context."
        )
        system = SUMMARIZE.format(count=len(texts), kind=kind, being=self.being,
                                  side=self.side, replacement=replacement, words=words)
        options = {} if self.max_output_tokens is None else {"max_tokens": self.max_output_tokens}
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": "\n\n---\n\n".join(texts)}]
        if self.max_output_tokens is not None:
            quote = self.model.quote(messages, kind="summary", **options)
            entries = quote.get('quotes') if isinstance(quote, dict) else None
            if not isinstance(entries, list) or not entries:
                raise ValueError('summary quote must contain per-route measurements')
            if not any(isinstance(e.get('fit'), dict) and e['fit'].get('fits') is True for e in entries):
                raise RequestUnfit('No summary route can take these complete source items',
                                   {'unfit': True, 'attempts': entries})
        r = self.model.chat(messages, kind="summary", **options)
        if r.get("finish_reason") == "length":
            raise RuntimeError("summary reached its output/context limit; raw history remains unsummarized")
        text = ((r.get("message") or {}).get("content") or "").strip()
        if not text:
            raise RuntimeError(f"the summary model returned no text (call {r.get('call_id')})")
        return text, r

    def _batch(self, level, items, render, levels):
        """Try smaller groups only on measured overflow. Never split a source item."""
        count = len(items)
        minimum = 1 if level == 0 else 2
        if count < minimum:
            raise ValueError("merging summary layers requires at least two children")
        while True:
            chunk = items[:count]
            try:
                text, response = self._summarize(level, [render(item) for item in chunk], levels)
                return chunk, text, response
            except RequestUnfit as error:
                if count == minimum or not any(a.get('unfit') == 'overflow' for a in error.body.get('attempts', [])):
                    raise
                count = max(minimum, count // 2)

    def coarsen(self, scope, summaries, recent):
        """Summarize an older prefix under chat pressure; retain the newest raw item."""
        if len(recent) < 2:
            raise ValueError('history coarsening retains at least the newest raw item')
        count = min(self.block, len(recent) - 1)
        chunk, text, response = self._batch(0, recent[:count],
            lambda item: json.dumps(item, ensure_ascii=False),
            1 + max((s['level'] for s in summaries), default=0))
        covers = [str(item['key']) for item in chunk]
        self.client.add_summary(scope, 0, covers, text, response.get('route'), response.get('call_id'))
        stored = [s for s in self.client.summaries(scope) if s['level'] == 0 and s['covers'] == covers]
        if len(stored) != 1:
            raise ValueError('pressure summary did not persist its exact source span')
        return [*summaries, stored[0]], recent[len(chunk):]

    def coarsen_summaries(self, scope, summaries, recent):
        """Merge same-level children while preserving every expansion link."""
        groups = {level: [s for s in summaries if s['level'] == level]
                  for level in sorted({s['level'] for s in summaries}, reverse=True)}
        children = next((group for group in groups.values() if len(group) >= 2), None)
        if children is None:
            raise ValueError('no same-level summary pair to coarsen')
        level = children[0]['level'] + 1
        chunk, text, response = self._batch(level, children[:max(2, self.block)],
                                            lambda child: child['text'], level + 1)
        covers = [str(child['id']) for child in chunk]
        self.client.add_summary(scope, level, covers, text, response.get('route'), response.get('call_id'))
        stored = [s for s in self.client.summaries(scope) if s['level'] == level and s['covers'] == covers]
        if len(stored) != 1:
            raise ValueError('pressure summary did not persist its exact child span')
        selected = set(covers)
        remaining = [s for s in summaries if str(s['id']) not in selected]
        # Longest-span layers first, matching build's presentation order.
        return sorted([*remaining, stored[0]], key=lambda s: -s['level']), recent

    def build(self, scope: str, items: list[dict], render: Callable[[dict], str]) -> tuple[list[dict], list[dict]]:
        """Brings the scope's summaries up to date, then returns (summaries to show, oldest first by span, longest
        span first) and the raw items still shown verbatim. Each item needs a `key`, unique and stable in the
        scope; items are oldest first."""
        b = self.block
        summaries = self.client.summaries(scope)
        covered = {str(k) for s in summaries if s["level"] == 0 for k in s["covers"]}
        raw = [i for i in items if str(i["key"]) not in covered]
        levels = 1 + max((s["level"] for s in summaries), default=0)
        while len(raw) >= 2 * b:
            chunk, text, r = self._batch(0, raw[:b], render, levels)
            self.client.add_summary(scope, 0, [str(i["key"]) for i in chunk], text, r.get("route"), r.get("call_id"))
            raw = raw[len(chunk):]
        level = 0
        while True:
            summaries = self.client.summaries(scope)
            above = {str(k) for s in summaries if s["level"] == level + 1 for k in s["covers"]}
            open_here = [s for s in summaries if s["level"] == level and str(s["id"]) not in above]
            if not open_here:
                break
            if len(open_here) >= 2 * b:
                chunk, text, r = self._batch(level + 1, open_here[:max(2, b)], lambda s: s["text"], max(levels, level + 2))
                self.client.add_summary(scope, level + 1, [str(s["id"]) for s in chunk], text, r.get("route"),
                                        r.get("call_id"))
                continue
            level += 1
        summaries = self.client.summaries(scope)
        shown = []
        for lvl in sorted({s["level"] for s in summaries}, reverse=True):
            above = {str(k) for s in summaries if s["level"] == lvl + 1 for k in s["covers"]}
            shown += [s for s in summaries if s["level"] == lvl and str(s["id"]) not in above]
        return shown, raw


def render_summaries(shown: list[dict]) -> str:
    """Summaries as text for a context, each marked with its span."""
    return "\n\n".join(f"(summary {s['id']}, level {s['level']}, of {len(s['covers'])} "
                       f"{'items' if s['level'] == 0 else 'summaries'})\n{s['text']}" for s in shown)
