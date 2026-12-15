"""Tests for brand-neutral embeddable /widget.js and SSRF-safe public-site auto-ingestor."""
from __future__ import annotations

import asyncio
from pathlib import Path
import httpx
import pytest
from starlette.testclient import TestClient

from outsides.face.app import create_face_app
from outsides.face.brain import PersonalFaceBrain
from outsides.face.site_ingest import PublicSiteKnowledgeStore, validate_public_url


def test_validate_public_url_blocks_ssrf_targets():
    assert validate_public_url("https://acme.example.com/", resolve_dns=False) == "https://acme.example.com"
    for bad in (
        "http://127.0.0.1:8000",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.5/internal",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            validate_public_url(bad, resolve_dns=False)


def test_public_site_ingestor_crawls_respects_robots_and_feeds_brain_prompt(tmp_path: Path):
    pages = {
        "https://acme.example.com/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private\n"),
        "https://acme.example.com/sitemap.xml": (
            200,
            "application/xml",
            "<urlset><url><loc>https://acme.example.com/pricing</loc></url><url><loc>https://acme.example.com/private</loc></url></urlset>",
        ),
        "https://acme.example.com": (
            200,
            "text/html",
            "<html><head><title>Acme Co</title><script>bad()</script></head><body><h1>Welcome to Acme</h1><p>Open Mon-Fri 9am-5pm.</p><a href='/about'>About</a></body></html>",
        ),
        "https://acme.example.com/pricing": (
            200,
            "text/html",
            "<html><head><title>Pricing</title></head><body><p>Starter plan is $29/mo.</p></body></html>",
        ),
        "https://acme.example.com/about": (
            200,
            "text/html",
            "<html><head><title>About Acme</title></head><body><p>We build widgets in Oregon.</p></body></html>",
        ),
        "https://acme.example.com/private": (
            200,
            "text/html",
            "<html><body><p>SECRET_INTERNAL_DO_NOT_INGEST</p></body></html>",
        ),
    }

    def handler(req: httpx.Request) -> httpx.Response:
        key = str(req.url).rstrip("/")
        if key in pages:
            st, ct, body = pages[key]
            return httpx.Response(st, headers={"content-type": ct}, text=body)
        return httpx.Response(404)

    store = PublicSiteKnowledgeStore(memory_dir=tmp_path)
    summary = asyncio.run(
        store.ingest(
            "https://acme.example.com",
            max_pages=10,
            transport=httpx.MockTransport(handler),
            resolve_dns=False,
        )
    )
    assert summary["pages_ingested"] == 3
    urls = {p["url"] for p in summary["pages"]}
    assert urls == {
        "https://acme.example.com",
        "https://acme.example.com/pricing",
        "https://acme.example.com/about",
    }

    brain = PersonalFaceBrain(memory_dir=tmp_path, provider="none")
    prompt = brain._build_system_prompt(())
    assert "Public Website Knowledge (auto-ingested from https://acme.example.com)" in prompt
    assert "Starter plan is $29/mo" in prompt
    assert "SECRET_INTERNAL_DO_NOT_INGEST" not in prompt


def test_face_app_serves_brand_neutral_widget_js_and_site_endpoints(tmp_path: Path):
    brain = PersonalFaceBrain(memory_dir=tmp_path, provider="none")
    app = create_face_app(brain=brain)
    client = TestClient(app)

    r_js = client.get("/widget.js")
    assert r_js.status_code == 200
    assert "javascript" in r_js.headers["content-type"]
    assert r_js.headers.get("access-control-allow-origin") == "*"
    assert "/ws/voice?mode=contextual" in r_js.text

    r_k = client.get("/v1/face/site-knowledge")
    assert r_k.status_code == 200
    assert r_k.json()["pages_ingested"] == 0

    r_bad = client.post("/v1/face/site-ingest", json={"url": "http://127.0.0.1:8000"})
    assert r_bad.status_code == 400
