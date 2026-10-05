"""Parsing de feed -> entradas normalizadas, guiado por source.field_map."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

import feedparser

from .normalize import canonicalize_url, is_excluded, parse_date, strip_html, unwrap_url

# nome no field_map -> chave do feedparser
FIELD_KEYS = {
    "description": "summary",
    "summary": "summary",
    "atom_subtitle": "subtitle",
    "content": "content",
}


@dataclass
class Entry:
    url_original: str
    url_canonical: str
    title: str
    lede: str
    published_at: datetime
    published_inferred: bool
    authors: List[str]
    ttl_minutes: Optional[int] = None


def _field(entry, name: str) -> str:
    key = FIELD_KEYS.get(name, name)
    val = entry.get(key)
    if isinstance(val, list):  # content[0].value
        val = val[0].get("value") if val else None
    return strip_html(val)


def _canonical_source(entry, field_map: dict) -> str:
    """guid só vale como URL se isPermaLink != false (§6.1 item 0.3)."""
    if field_map.get("canonical") != "link" and entry.get("guidislink") and entry.get("id"):
        return entry["id"]
    return entry.get("link") or entry.get("id") or ""


def parse_feed(content: bytes, field_map: dict, url_rules: dict,
               now: Optional[datetime] = None) -> List[Entry]:
    now = now or datetime.now(timezone.utc)
    parsed = feedparser.parse(content)
    ttl = parsed.feed.get("ttl")
    ttl_minutes = int(ttl) if str(ttl or "").isdigit() else None

    entries = []
    for e in parsed.entries:
        raw_url = _canonical_source(e, field_map)
        if not raw_url or not e.get("title"):
            continue
        if is_excluded(raw_url, url_rules):  # ex.: /live/ da BBC
            continue
        # published_parsed do feedparser já é UTC, mas lemos a string crua
        # para manter o fuso declarado sob nosso controle.
        published = parse_date(e.get("published") or e.get("updated"))
        entries.append(Entry(
            url_original=unwrap_url(e.get("link") or raw_url, url_rules),
            url_canonical=canonicalize_url(raw_url, url_rules),
            title=strip_html(e["title"]),
            lede=_field(e, field_map.get("lede", "description")),
            published_at=published or now,
            published_inferred=published is None,
            authors=[a.get("name") for a in e.get("authors", []) if a.get("name")],
            ttl_minutes=ttl_minutes,
        ))
    return entries
