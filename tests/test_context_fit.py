"""Tests for unified model context-fit gate and navigable large listings (Batch 3)."""
from __future__ import annotations

from inside.context_fit import fit_document_for_model, fit_listing_for_model


def test_fit_document_preserves_full_text_when_within_budget():
    doc = "# Release Notes\nAll services are healthy and ready."
    res = fit_document_for_model(doc, budget_tokens=500, source_id="doc-1", detail_tool="read_document_slice")
    assert res.truncated is False
    assert res.text == doc
    assert res.omitted_chars == 0


def test_fit_document_returns_navigable_head_outline_tail_when_over_budget():
    sections = [f"# Section {i}\n" + ("Detailed operational specification text. " * 40) for i in range(1, 8)]
    big_doc = "\n\n".join(sections)
    res = fit_document_for_model(
        big_doc,
        budget_tokens=400,
        source_id="notion:page-9",
        source_url="https://example.com/docs/spec",
        detail_tool="read_notion_block",
    )
    assert res.truncated is True
    assert res.omitted_chars > 0
    assert "# Section 1" in res.text
    assert "read_notion_block" in res.text
    assert "https://example.com/docs/spec" in res.text
    assert len(res.outline) == 7


def test_fit_listing_keeps_links_and_returns_next_offset_when_over_budget():
    items = [
        {"id": f"doc-{i}", "title": f"Architecture Doc {i}", "url": f"https://example.com/doc/{i}", "summary": "Summary " * 15}
        for i in range(60)
    ]
    res = fit_listing_for_model(items, budget_tokens=300, detail_tool="get_drive_file")
    assert res["truncated"] is True
    assert 0 < res["shown_count"] < 60
    assert res["next_offset"] == res["shown_count"]
    assert res["detail_tool"] == "get_drive_file"
    assert res["items"][0]["url"] == "https://example.com/doc/0"
