from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import yaml
from psycopg.types.json import Jsonb

from .analysis import analyze_pending, refresh_coverage
from .cluster import rebuild_stories
from .collector import collect_once
from .db import connect
from .embed import embed_pending
from .feedback import export as export_feedback, report as report_feedback
from .extract import extract_pending, reclean_bodies
from .classify import classify_pending
from .pairs import judge_candidates
from .simhash import backfill as simhash_backfill

SOURCES_FILE = Path(__file__).resolve().parents[2] / "sources.yaml"


def seed(conn) -> int:
    data = yaml.safe_load(SOURCES_FILE.read_text(encoding="utf-8"))
    for s in data["sources"]:
        conn.execute(
            """INSERT INTO source (name, homepage, feed_url, areas, outlet_type, is_agency,
                                   field_map, url_rules)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (feed_url) DO UPDATE SET name=EXCLUDED.name, areas=EXCLUDED.areas,
                 outlet_type=EXCLUDED.outlet_type, is_agency=EXCLUDED.is_agency, field_map=EXCLUDED.field_map,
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


def show(conn, story_id: int) -> None:
    st = conn.execute("SELECT * FROM story WHERE id=%s", (story_id,)).fetchone()
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM source")}
    an = conn.execute("SELECT * FROM story_analysis WHERE story_id=%s", (story_id,)).fetchone()
    print(f"STORY {story_id}: {st['title']}  ({st['article_count']} artigos, {st['distinct_source_count']} fontes)")
    if not an:
        print("  (sem análise)")
        return
    base = ", ".join(f"{names[b['source_id']]}={b['base']}" + (" (paywall declarado: texto pode estar truncado)"
                     if b.get("paywall_declarado") else "") for b in an["text_basis"])
    print(f"  texto analisado: {base} | trechos descartados por não serem literais: {an['dropped_quotes']}")
    print("\n  CONSENSO")
    for c in an["consensus"]:
        print(f"   - {c['fato']}  [{', '.join(names[x] for x in c['fontes'])}]")
    print("  DIVERGÊNCIAS")
    for d in an["divergences"]:
        print(f"   - {d['tema']}")
        for p in d["posicoes"]:
            print(f"       {names[p['source_id']]}: {p['resumo']}")
    print("  EXCLUSIVAS")
    for e in an["exclusives"]:
        print(f"   - [{names[e['source_id']]}] {e['afirmacao']}")
    print("  ENQUADRAMENTO")
    for f in an["framing"]:
        print(f"   {names[f['source_id']]}: léxico={f['lexico']} vozes={f['vozes_citadas']} omissões={f['omissoes']}")
    if an["coverage_gap"]["fontes"]:
        print("  NÃO APARECEM NA STORY (publicavam na janela): " + ", ".join(g["nome"] for g in an["coverage_gap"]["fontes"]))


def main() -> None:
    ap = argparse.ArgumentParser(prog="news")
    ap.add_argument("cmd", choices=["seed", "collect", "extract", "embed", "simhash", "clean", "judge", "cluster", "analyze", "classify", "feedback", "show", "web", "run", "stats"])
    ap.add_argument("story_id", nargs="?", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--since-hours", type=float, default=None,
                    help="judge: só pares em que os dois artigos foram publicados nas últimas N horas; feedback: só avaliações do período")
    ap.add_argument("--coverage", action="store_true",
                    help="analyze: só recalcula a cobertura por fonte das análises existentes (sem LLM)")
    ap.add_argument("--with-llm", action="store_true",
                    help="run: também julga pares e analisa stories a cada ciclo (mantém o Ollama carregado)")
    args = ap.parse_args()
    if args.cmd == "web":
        import uvicorn
        uvicorn.run("news.web.app:app", host="127.0.0.1", port=8000)
        return
    conn = connect()
    if args.cmd == "seed":
        print(f"{seed(conn)} fontes cadastradas")
    elif args.cmd == "collect":
        print(f"{asyncio.run(collect_once(conn))} fontes consultadas")
    elif args.cmd == "extract":
        print(f"{extract_pending(conn)} artigos extraídos")
    elif args.cmd == "embed":
        print(f"{embed_pending(conn)} artigos com embedding")
    elif args.cmd == "clean":
        n = reclean_bodies(conn)
        simhash_backfill(conn)
        print(f"{n} corpos limpos; {rebuild_stories(conn)} stories reagrupadas")
    elif args.cmd == "simhash":
        print(f"{simhash_backfill(conn)} hashes calculados; {rebuild_stories(conn)} stories reagrupadas")
    elif args.cmd == "judge":
        print(f"{judge_candidates(conn, limit=100000, since_hours=args.since_hours)} pares julgados; {rebuild_stories(conn)} stories")
        print(f"{classify_pending(conn)} stories classificadas")  # story nova/renomeada ainda não tem área
    elif args.cmd == "cluster":
        print(f"{rebuild_stories(conn)} stories")
    elif args.cmd == "analyze" and args.coverage:
        total, changed = refresh_coverage(conn)
        print(f"{total} análises; cobertura alterada em {changed}")
    elif args.cmd == "analyze":
        print(f"{analyze_pending(conn, limit=100000, force=args.force)} stories analisadas")
    elif args.cmd == "classify":
        print(f"{classify_pending(conn, force=args.force)} stories classificadas")
    elif args.cmd == "feedback":
        report_feedback(conn, args.since_hours)
        print(f"\n{export_feedback(conn, since_hours=args.since_hours)} linhas exportadas")
    elif args.cmd == "show":
        show(conn, args.story_id)
    elif args.cmd == "stats":
        stats(conn)
    else:  # run: loop simples; estágios independentes, a fila é o banco (§2)
        while True:
            asyncio.run(collect_once(conn))
            extract_pending(conn)
            embed_pending(conn)
            simhash_backfill(conn)
            if args.with_llm:
                try:  # Ollama fora do ar não pode derrubar a coleta
                    if judge_candidates(conn, limit=50):
                        rebuild_stories(conn)
                    classify_pending(conn, limit=5)
                    analyze_pending(conn, limit=2)
                except Exception as exc:  # noqa: BLE001
                    print(f"juiz indisponível: {exc}", flush=True)
            time.sleep(60)


if __name__ == "__main__":
    main()
