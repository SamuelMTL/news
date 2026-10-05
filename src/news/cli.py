from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import yaml
from psycopg.types.json import Jsonb

from .cluster import rebuild_stories
from .collector import collect_once
from .db import connect
from .embed import embed_pending
from .extract import extract_pending
from .pairs import judge_candidates

SOURCES_FILE = Path(__file__).resolve().parents[2] / "sources.yaml"


def seed(conn) -> int:
    data = yaml.safe_load(SOURCES_FILE.read_text(encoding="utf-8"))
    for s in data["sources"]:
        conn.execute(
            """INSERT INTO source (name, homepage, feed_url, areas, outlet_type, is_agency,
                                   field_map, url_rules)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (feed_url) DO UPDATE SET name=EXCLUDED.name, areas=EXCLUDED.areas,
                 outlet_type=EXCLUDED.outlet_type, field_map=EXCLUDED.field_map,
                 url_rules=EXCLUDED.url_rules""",
            (s["name"], s["homepage"], s["feed_url"], s.get("areas", []), s.get("outlet_type"),
             s.get("is_agency", False), Jsonb(s.get("field_map", {})), Jsonb(s.get("url_rules", {}))))
    return len(data["sources"])


def stats(conn) -> None:
    rows = conn.execute(
        """SELECT s.name, s.consecutive_failures AS fails, count(a.id) AS articles,
                  count(*) FILTER (WHERE a.body_status='pending') AS pending, s.last_error
           FROM source s LEFT JOIN article a ON a.source_id=s.id
           GROUP BY s.id ORDER BY s.name""").fetchall()
    for r in rows:
        flag = "!!" if r["fails"] else "ok"
        print(f"{flag} {r['name']:<28} artigos={r['articles']:<5} pendentes={r['pending']:<4}"
              f" {r['last_error'] or ''}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="news")
    ap.add_argument("cmd", choices=["seed", "collect", "extract", "embed", "judge", "cluster", "run", "stats"])
    args = ap.parse_args()
    conn = connect()
    if args.cmd == "seed":
        print(f"{seed(conn)} fontes cadastradas")
    elif args.cmd == "collect":
        print(f"{asyncio.run(collect_once(conn))} fontes consultadas")
    elif args.cmd == "extract":
        print(f"{extract_pending(conn)} artigos extraídos")
    elif args.cmd == "embed":
        print(f"{embed_pending(conn)} artigos com embedding")
    elif args.cmd == "judge":
        print(f"{judge_candidates(conn, limit=100000)} pares julgados")
    elif args.cmd == "cluster":
        print(f"{rebuild_stories(conn)} stories")
    elif args.cmd == "stats":
        stats(conn)
    else:  # run: loop simples; estágios independentes, a fila é o banco (§2)
        while True:
            asyncio.run(collect_once(conn))
            extract_pending(conn)
            embed_pending(conn)
            try:  # Ollama fora do ar não pode derrubar a coleta
                if judge_candidates(conn, limit=50):
                    rebuild_stories(conn)
            except Exception as exc:  # noqa: BLE001
                print(f"juiz indisponível: {exc}", flush=True)
            time.sleep(60)


if __name__ == "__main__":
    main()
