"""Zero-setup public-website auto-ingestor for business rep knowledge (SSRF-safe, stdlib HTML parser)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import Path
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template"})
_SITEMAP_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.IGNORECASE)


class _TextAndLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if low == "title":
            self._in_title = True
        elif low == "a":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self.links.append(v.strip())

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif low == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        else:
            self.text_parts.append(cleaned)


def validate_public_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Validate an http(s) URL and block loopback, link-local, metadata, and private IPs."""
    url = raw_url.strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("URL must be a valid http:// or https:// address")
    host = parsed.hostname.lower()
    if host in ("localhost", "metadata.google.internal") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Blocked non-public host: {host}")

    def _check_ip(addr_str: str) -> None:
        ip = ipaddress.ip_address(addr_str)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError(f"Blocked non-public IP address: {addr_str}")

    try:
        _check_ip(host)
    except ValueError as exc:
        if "Blocked non-public IP" in str(exc):
            raise
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
                for info in infos:
                    _check_ip(info[4][0])
            except socket.gaierror:
                pass
    return url.rstrip("/")


def extract_page_text(html: str, *, max_chars: int = 8000) -> tuple[str, str, list[str]]:
    parser = _TextAndLinkParser()
    parser.feed(html)
    title = " ".join(parser.title_parts).strip()[:160]
    body = " ".join(parser.text_parts).strip()[:max_chars]
    return title, body, parser.links


@dataclass(frozen=True)
class IngestedPage:
    url: str
    title: str
    text: str


class PublicSiteKnowledgeStore:
    """Persists ingested public-website knowledge so browser, app, and POTS channels share one brain."""

    def __init__(self, memory_dir: Path | None = None) -> None:
        self.memory_dir = Path(memory_dir) if memory_dir is not None else None
        self._path = (self.memory_dir / "site_knowledge.json") if self.memory_dir is not None else None
        self.site_url: str = ""
        self.ingested_at: str | None = None
        self.pages: list[IngestedPage] = []
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        self.site_url = str(raw.get("site_url") or "")
        self.ingested_at = raw.get("ingested_at")
        self.pages = [
            IngestedPage(
                url=str(p.get("url") or ""),
                title=str(p.get("title") or ""),
                text=str(p.get("text") or ""),
            )
            for p in (raw.get("pages") or [])
            if isinstance(p, dict) and p.get("url")
        ]

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "site_url": self.site_url,
            "ingested_at": self.ingested_at,
            "pages": [{"url": p.url, "title": p.title, "text": p.text} for p in self.pages],
        }
        self._path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def summary(self) -> dict[str, Any]:
        return {
            "site_url": self.site_url or None,
            "ingested_at": self.ingested_at,
            "pages_ingested": len(self.pages),
            "pages": [{"url": p.url, "title": p.title, "chars": len(p.text)} for p in self.pages],
        }

    def render_prompt_section(self, *, max_chars: int = 3200) -> str:
        if not self.pages:
            return ""
        lines = [
            f"Public Website Knowledge (auto-ingested from {self.site_url}):",
            "Use these facts to represent the business accurately across browser chat, voice, mobile app, and phone calls. "
            "Never invent prices, hours, or policies not grounded here.",
        ]
        used = 0
        for p in self.pages:
            snippet = f"- {p.title or p.url} ({p.url}): {p.text[:500]}"
            if used + len(snippet) > max_chars:
                break
            lines.append(snippet)
            used += len(snippet)
        return "\n".join(lines)

    async def ingest(
        self,
        raw_url: str,
        *,
        max_pages: int = 20,
        max_chars_per_page: int = 6000,
        transport: httpx.AsyncBaseTransport | None = None,
        resolve_dns: bool = True,
    ) -> dict[str, Any]:
        base_url = validate_public_url(raw_url, resolve_dns=resolve_dns)
        parsed_base = urlsplit(base_url)
        origin = f"{parsed_base.scheme}://{parsed_base.netloc}"

        headers = {"User-Agent": "OpenAgentSiteIngestor/1.0 (+public-docs)"}
        async with httpx.AsyncClient(transport=transport, timeout=12.0, follow_redirects=True, headers=headers) as client:
            rp = RobotFileParser()
            try:
                r_rob = await client.get(f"{origin}/robots.txt")
                if r_rob.status_code == 200:
                    rp.parse(r_rob.text.splitlines())
                else:
                    rp.parse([])
            except Exception:
                rp.parse([])

            queue: list[str] = [base_url]
            # Try sitemap.xml for fast structured page discovery
            try:
                r_sm = await client.get(f"{origin}/sitemap.xml")
                if r_sm.status_code == 200:
                    for loc in _SITEMAP_LOC_RE.findall(r_sm.text)[: max_pages * 2]:
                        if loc.startswith(origin) and loc not in queue:
                            queue.append(loc)
            except Exception:
                pass

            visited: set[str] = set()
            collected: list[IngestedPage] = []
            while queue and len(collected) < max_pages:
                cur = queue.pop(0).split("#", 1)[0].rstrip("/")
                if not cur or cur in visited or not cur.startswith(origin):
                    continue
                visited.add(cur)
                if not rp.can_fetch("*", cur):
                    continue
                try:
                    resp = await client.get(cur)
                except Exception:
                    continue
                ctype = resp.headers.get("content-type", "").lower()
                if resp.status_code != 200 or ("html" not in ctype and "text/plain" not in ctype):
                    continue
                title, body, links = extract_page_text(resp.text, max_chars=max_chars_per_page)
                if body:
                    collected.append(IngestedPage(url=cur, title=title, text=body))
                for href in links:
                    nxt = urljoin(cur + "/", href).split("#", 1)[0].rstrip("/")
                    if nxt.startswith(origin) and nxt not in visited and nxt not in queue and len(queue) < max_pages * 3:
                        queue.append(nxt)

        self.site_url = base_url
        self.ingested_at = datetime.now(timezone.utc).isoformat()
        self.pages = collected
        self._save()
        return self.summary()
