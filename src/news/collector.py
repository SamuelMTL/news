"""Estágio 1 — coleta (§5.1): GET condicional, circuit breaker, fetch_log."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
from psycopg.types.json import Jsonb

from urllib.parse import urlsplit

from .feed import parse_feed
from .normalize import canonicalize_url

USER_AGENT = "news-aggregator/0.1 (+https://github.com/SamuelMTL/news; contato: samuel.mtl11@gmail.com)"
MAX_BACKOFF_MINUTES = 24 * 60
CONCURRENCY = 10
SHORTENERS = {"bbc.in", "bit.ly", "t.co", "ow.ly", "tinyurl.com", "glo.bo", "is.gd", "buff.ly"}


async def resolve_shorteners(client: httpx.AsyncClient, entries, url_rules: dict) -> None:
    """Resolve links curtos (1 salto, sem seguir) e recanoniza; falha mantém o original."""
    for e in entries:
        if urlsplit(e.url_canonical).netloc.lower() not in SHORTENERS:
            continue
        try:
            r = await client.head(e.url_original, follow_redirects=False)
            target = r.headers.get("location")
        except httpx.HTTPError:
            continue
        if r.is_redirect and target:
            e.url_original = target
            e.url_canonical = canonicalize_url(target, url_rules)


def next_interval(base_minutes: int, failures: int) -> int:
    """Circuit breaker: dobra o intervalo a cada falha consecutiva, com teto."""
    return min(base_minutes * (2 ** min(failures, 10)), MAX_BACKOFF_MINUTES)


def _due_sources(conn):
    return conn.execute(
        "SELECT * FROM source WHERE active AND next_poll_at <= now() ORDER BY next_poll_at"
    ).fetchall()


def _insert_entries(conn, source_id: int, entries) -> int:
    new = 0
    for e in entries:
        cur = conn.execute(
            """INSERT INTO article (source_id, url_canonical, url_original, title, lede,
                                    authors, published_at, published_inferred)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (url_canonical) DO NOTHING""",
            (source_id, e.url_canonical, e.url_original, e.title, e.lede,
             e.authors, e.published_at, e.published_inferred),
        )
        new += cur.rowcount
    return new


async def _poll(client: httpx.AsyncClient, sem, conn, src) -> None:
    started = datetime.now(timezone.utc)
    headers = {"User-Agent": USER_AGENT}
    if src["etag"]:
        headers["If-None-Match"] = src["etag"]
    if src["last_modified"]:
        headers["If-Modified-Since"] = src["last_modified"]

    status = seen = new = error = None
    interval = src["poll_interval_minutes"]
    try:
        async with sem:
            resp = await client.get(src["feed_url"], headers=headers)
        status = resp.status_code
        if status == 304:
            seen = new = 0
        else:
            resp.raise_for_status()
            entries = parse_feed(resp.content, src["field_map"], src["url_rules"])
            await resolve_shorteners(client, entries, src["url_rules"])
            seen = len(entries)
            new = _insert_entries(conn, src["id"], entries)
            ttl = next((e.ttl_minutes for e in entries if e.ttl_minutes), None)
            if ttl:  # §6.1 item 0.7
                interval = ttl
            conn.execute("UPDATE source SET etag=%s, last_modified=%s WHERE id=%s",
                         (resp.headers.get("etag"), resp.headers.get("last-modified"), src["id"]))
    except Exception as exc:  # noqa: BLE001 — qualquer falha conta para o breaker
        error = f"{type(exc).__name__}: {exc}"[:500]

    if error:
        failures = src["consecutive_failures"] + 1
        conn.execute(
            """UPDATE source SET consecutive_failures=%s, last_error=%s,
                      next_poll_at=now() + make_interval(mins => %s) WHERE id=%s""",
            (failures, error, next_interval(interval, failures), src["id"]))
    else:
        conn.execute(
            """UPDATE source SET consecutive_failures=0, last_error=NULL, last_ok_at=now(),
                      poll_interval_minutes=%s,
                      next_poll_at=now() + make_interval(mins => %s) WHERE id=%s""",
            (interval, interval, src["id"]))
    conn.execute(
        """INSERT INTO fetch_log (source_id, started_at, http_status, items_seen, items_new, error)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (src["id"], started, status, seen, new, error))


async def collect_once(conn) -> int:
    sources = _due_sources(conn)
    sem = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        await asyncio.gather(*(_poll(client, sem, conn, s) for s in sources))
    return len(sources)
