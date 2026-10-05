"""Estágio 2 — extração do corpo (§5.2). Respeita robots.txt."""
from __future__ import annotations

import json
import re
from typing import Optional
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura

from .boilerplate import AUTO_GENERATED_PATTERN, clean_body, is_auto_generated
from .collector import USER_AGENT

PARTIAL_BELOW = 400     # chars: abaixo disso o corpo é tratado como parcial
LD_JSON_RE = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S | re.I)
ARTICLE_TYPES = {"NewsArticle", "Article", "ReportageNewsArticle", "OpinionNewsArticle",
                 "BlogPosting", "LiveBlogPosting", "WebPage"}
NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


class Robots:
    def __init__(self, client: httpx.Client) -> None:
        self._client, self._cache = client, {}

    def allowed(self, url: str) -> bool:
        p = urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._cache:
            rp = RobotFileParser()
            try:
                r = self._client.get(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except httpx.HTTPError:
                rp.parse([])
            self._cache[base] = rp
        return self._cache[base].can_fetch(USER_AGENT, url)


def _nodes(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _nodes(v)
    elif isinstance(o, list):
        for v in o:
            yield from _nodes(v)


def paywall_declared(html: str) -> bool:
    """O editor declara o artigo como pago (schema.org isAccessibleForFree=false).

    Só conta nos nós de artigo do JSON-LD, e só se todos concordarem. É uma declaração, não prova de que o corpo
    veio truncado: Folha e Gazeta declaram em todas as páginas (paywall medido).
    """
    values = []
    for block in LD_JSON_RE.findall(html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _nodes(data):
            t = node.get("@type")
            types = set(t) if isinstance(t, list) else {t}
            if types & ARTICLE_TYPES and "isAccessibleForFree" in node:
                values.append(str(node["isAccessibleForFree"]).lower())
    # marcação contraditória (ex.: CartaCapital: True e false no mesmo artigo) = não declarado
    return bool(values) and all(v == "false" for v in values)


def body_from_next_data(html: str) -> Optional[str]:
    """Fallback p/ sites Next.js (ex.: Nexo): corpo em props.pageProps.post.content."""
    m = NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        content = json.loads(m.group(1))["props"]["pageProps"]["post"]["content"]
    except (ValueError, KeyError, TypeError):
        return None
    return trafilatura.extract(f"<html><body>{content}</body></html>") if content else None


def extract_body(html: str) -> Optional[str]:
    return trafilatura.extract(html, include_comments=False) or body_from_next_data(html)


def classify(body: Optional[str]) -> str:
    """Completude do texto: full | partial | failed. Paywall é campo à parte."""
    if not body:
        return "failed"
    return "partial" if len(body) < PARTIAL_BELOW else "full"


def extract_pending(conn, limit: int = 100) -> int:
    rows = conn.execute(
        "SELECT a.id, a.source_id, a.url_original, so.name source_name FROM article a "
        "JOIN source so ON so.id=a.source_id WHERE a.body_status='pending' ORDER BY a.fetched_at LIMIT %s", (limit,)).fetchall()
    done = 0
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        robots = Robots(client)
        for r in rows:
            body, paywall = None, False
            if robots.allowed(r["url_original"]):
                try:
                    resp = client.get(r["url_original"])
                    resp.raise_for_status()  # 403/anti-bot: não gravar a página de erro como corpo
                    body, paywall = extract_body(resp.text), paywall_declared(resp.text)
                except httpx.HTTPError:
                    body = None
            clean = clean_body(r["source_name"], body)
            conn.execute("UPDATE article SET body=%s, body_raw=%s, body_status=%s, paywall_declared=%s, auto_generated=%s "
                         "WHERE id=%s", (clean, body, classify(clean), paywall, is_auto_generated(body), r["id"]))
            done += 1
    return done


def reclean_bodies(conn) -> int:
    """Refaz a limpeza dos corpos já gravados (sem baixar nada). Devolve quantos mudaram."""
    conn.execute("UPDATE article SET body_raw=body WHERE body_raw IS NULL AND body IS NOT NULL")
    conn.execute("UPDATE article SET auto_generated = (body_raw ~ %s) WHERE body_raw IS NOT NULL",
                 (AUTO_GENERATED_PATTERN,))
    rows = conn.execute("""SELECT a.id, a.body, a.body_raw, a.body_status, so.name source_name FROM article a
                           JOIN source so ON so.id=a.source_id WHERE a.body_raw IS NOT NULL""").fetchall()
    changed = 0
    for r in rows:
        new = clean_body(r["source_name"], r["body_raw"])
        if new != r["body"]:
            status = classify(new) if r["body_status"] in ("full", "partial", "failed") else r["body_status"]
            conn.execute("UPDATE article SET body=%s, body_status=%s, simhash=NULL WHERE id=%s", (new, status, r["id"]))
            changed += 1
    return changed
