"""Normalização de URL, data e HTML (docs/arquitetura.md §5.2 e §6.1)."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {"gclid", "fbclid", "mc_cid", "mc_eid"}


def _host_mapped(host: str, host_map: dict) -> str:
    for src, dst in host_map.items():
        if host == src or host.endswith("." + src):
            return host[: len(host) - len(src)] + dst
    return host


def unwrap_url(url: str, rules: Optional[dict] = None) -> str:
    """Extrai a URL real de redirecionadores de feed (ex.: Folha: .../rss091/*https://...)."""
    marker = (rules or {}).get("unwrap_after")
    if marker and marker in url:
        inner = url.split(marker, 1)[1]
        if inner.startswith("http"):
            return inner
    return url


def canonicalize_url(url: str, rules: Optional[dict] = None) -> str:
    """https, host em minúsculas (+ host_map), sem fragmento, sem tracking."""
    rules = rules or {}
    url = unwrap_url(url, rules)
    parts = urlsplit(url.strip())
    host = _host_mapped(parts.netloc.lower(), rules.get("host_map", {}))
    strip = TRACKING_PARAMS | set(rules.get("strip_params", []))
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k not in strip
    ]
    return urlunsplit(("https", host, parts.path, urlencode(query), ""))


def is_excluded(url: str, rules: Optional[dict] = None) -> bool:
    path = urlsplit(url).path
    return any(frag in path for frag in (rules or {}).get("exclude_path", []))


def parse_date(raw: Optional[str]) -> Optional[datetime]:
    """Data RFC 822/ISO -> datetime com fuso em UTC. None se ausente/inválida.

    Sem fuso (ou '-0000') assume UTC, que é a convenção do RFC 2822.
    """
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "div", "li"):
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def strip_html(raw: Optional[str]) -> str:
    """Remove tags (<a>, <img>...) antes de qualquer embedding (§6.1 item 0.2)."""
    if not raw:
        return ""
    p = _Text()
    p.feed(raw)
    p.close()
    text = "".join(p.out)
    # HTMLParser ignora tags com nome inválido (ex.: <_cdata> do Nexo): varre o resto
    text = re.sub(r"<[^>]*>", " ", text)
    return " ".join(html.unescape(text).split())
