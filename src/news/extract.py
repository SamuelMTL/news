"""Estágio 2 — extração do corpo (§5.2). Respeita robots.txt."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura

from .collector import USER_AGENT

PARTIAL_BELOW = 400     # chars: abaixo disso o corpo é tratado como parcial
PAYWALL_RATIO = 0.25    # vs. mediana da fonte, só com amostra suficiente
MIN_SAMPLES = 20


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


def classify(body: Optional[str], median_len: Optional[float], samples: int) -> str:
    if not body:
        return "failed"
    if samples >= MIN_SAMPLES and median_len and len(body) < PAYWALL_RATIO * median_len:
        return "paywalled"
    return "partial" if len(body) < PARTIAL_BELOW else "full"


def _source_stats(conn, source_id: int):
    row = conn.execute(
        """SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY length(body)) AS med, count(*) AS n
           FROM article WHERE source_id=%s AND body_status='full'""", (source_id,)).fetchone()
    return row["med"], row["n"]


def extract_pending(conn, limit: int = 100) -> int:
    rows = conn.execute(
        "SELECT id, source_id, url_original FROM article WHERE body_status='pending' "
        "ORDER BY fetched_at LIMIT %s", (limit,)).fetchall()
    done = 0
    with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        robots = Robots(client)
        for r in rows:
            body = None
            if robots.allowed(r["url_original"]):
                try:
                    resp = client.get(r["url_original"])
                    resp.raise_for_status()  # 403/anti-bot: não gravar a página de erro como corpo
                    body = trafilatura.extract(resp.text, include_comments=False)
                except httpx.HTTPError:
                    body = None
            med, n = _source_stats(conn, r["source_id"])
            conn.execute("UPDATE article SET body=%s, body_status=%s WHERE id=%s",
                         (body, classify(body, med, n), r["id"]))
            done += 1
    return done
