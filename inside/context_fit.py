"""Single unified model context-fit gate and navigable large-read/listing formatter.

Principle: never apply arbitrary hidden character cutoffs between outsides and insides.
Deliver full text whole whenever it fits the active model's token budget; only when a
read genuinely exceeds the budget, return a structured navigable view with headings,
links, and an explicit detail-fetch hint.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Mapping, Sequence


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (~3.5 chars/token for mixed prose/code/JSON)."""
    if not text:
        return 0
    return int(math.ceil(len(text) / 3.5))


@dataclass(frozen=True)
class FitResult:
    text: str
    truncated: bool
    estimated_tokens: int
    budget_tokens: int
    total_chars: int
    omitted_chars: int = 0
    outline: tuple[str, ...] = ()
    detail_hint: str | None = None


def fit_document_for_model(
    text: str,
    *,
    budget_tokens: int,
    source_id: str = "",
    source_url: str | None = None,
    detail_tool: str | None = None,
) -> FitResult:
    """Return full document text if it fits budget_tokens; otherwise return navigable head+outline+tail."""
    if budget_tokens < 64:
        raise ValueError("budget_tokens must be >= 64")
    est = estimate_tokens(text)
    if est <= budget_tokens:
        return FitResult(
            text=text,
            truncated=False,
            estimated_tokens=est,
            budget_tokens=budget_tokens,
            total_chars=len(text),
        )

    headings = tuple(
        m.group(0).strip()[:120]
        for m in re.finditer(r"(?m)^#{1,4}\s+.+$", text)
    )[:20]

    max_chars = int(budget_tokens * 3.5)
    head_chars = int(max_chars * 0.6)
    tail_chars = int(max_chars * 0.25)
    head = text[:head_chars].rstrip()
    tail = text[-tail_chars:].lstrip() if tail_chars > 0 else ""
    omitted = max(0, len(text) - len(head) - len(tail))

    notice_parts = [f"[Context-fit gate: {omitted} chars omitted to fit {budget_tokens} token budget"]
    if source_id:
        notice_parts.append(f"source={source_id}")
    if source_url:
        notice_parts.append(f"url={source_url}")
    if detail_tool:
        notice_parts.append(f"use `{detail_tool}` with offset/section to inspect omitted parts")
    notice = "; ".join(notice_parts) + "]"

    outline_block = ""
    if headings:
        outline_block = "\n\nSection outline:\n" + "\n".join(f"- {h}" for h in headings)

    assembled = f"{head}\n\n{notice}{outline_block}\n\n{tail}".strip()
    return FitResult(
        text=assembled,
        truncated=True,
        estimated_tokens=estimate_tokens(assembled),
        budget_tokens=budget_tokens,
        total_chars=len(text),
        omitted_chars=omitted,
        outline=headings,
        detail_hint=detail_tool,
    )


def fit_listing_for_model(
    items: Sequence[Mapping[str, Any]],
    *,
    budget_tokens: int,
    detail_tool: str,
    title_key: str = "title",
    id_key: str = "id",
    url_key: str = "url",
    summary_key: str = "summary",
) -> dict[str, Any]:
    """Format a potentially large connector listing (Drive, Notion, GitHub, Granola) within token budget."""
    if budget_tokens < 64:
        raise ValueError("budget_tokens must be >= 64")
    shown: list[dict[str, Any]] = []
    used_tokens = 0
    for idx, item in enumerate(items):
        entry = {
            "id": str(item.get(id_key) or idx),
            "title": str(item.get(title_key) or "(untitled)"),
            "url": item.get(url_key),
            "summary": str(item.get(summary_key) or "")[:200],
        }
        entry_tokens = estimate_tokens(f"{entry['id']} {entry['title']} {entry['url'] or ''} {entry['summary']}") + 6
        if shown and used_tokens + entry_tokens > budget_tokens:
            return {
                "items": shown,
                "total_count": len(items),
                "shown_count": len(shown),
                "truncated": True,
                "next_offset": idx,
                "detail_tool": detail_tool,
            }
        shown.append(entry)
        used_tokens += entry_tokens

    return {
        "items": shown,
        "total_count": len(items),
        "shown_count": len(shown),
        "truncated": False,
        "next_offset": None,
        "detail_tool": detail_tool,
    }
