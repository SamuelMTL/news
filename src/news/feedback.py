"""Lê o feedback dado na UI (tabela feedback): resumo no terminal e exportação em CSV."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Optional

from .classify import AREAS

EXPORT = Path(__file__).resolve().parents[2] / "data" / "feedback.csv"

_ROWS = """SELECT f.id, f.created_at, f.story_id, f.kind, f.verdict, f.article_id, f.area,
                  f.story_title, a.title article_title, so.name source_name,
                  (SELECT s.areas FROM story s WHERE s.id=f.story_id) areas_hoje
           FROM feedback f LEFT JOIN article a ON a.id=f.article_id LEFT JOIN source so ON so.id=a.source_id
           WHERE f.created_at >= now() - %s * interval '1 hour'
           ORDER BY f.created_at"""


def _rows(conn, since_hours: Optional[float]):
    return conn.execute(_ROWS, (since_hours if since_hours else 24 * 365 * 10,)).fetchall()


def report(conn, since_hours: Optional[float] = None, log=print) -> None:
    rows = _rows(conn, since_hours)
    if not rows:
        log("nenhum feedback no período")
        return
    n_stories = len({r["story_id"] for r in rows})
    log(f"{len(rows)} avaliações em {n_stories} stories"
        f" ({rows[0]['created_at']:%d/%m %H:%M} a {rows[-1]['created_at']:%d/%m %H:%M})\n")

    g = [r for r in rows if r["kind"] == "grouping"]
    gno = [r for r in g if r["verdict"] == "no"]
    log(f"AGRUPAMENTO: {len(g) - len(gno)} ✓ / {len(gno)} ✗ ({len({r['story_id'] for r in g})} stories)")
    for r in gno:
        log(f"  ✗ [{r['source_name']}] {r['article_title']}  ← story {r['story_id']}: {r['story_title']}")

    legado = [r for r in rows if r["kind"] == "area" and r["area"] not in AREAS]
    a = [r for r in rows if r["kind"] == "area" and r["area"] in AREAS]
    if legado:
        log(f"\n(ignorando {len(legado)} avaliações de áreas antigas: {', '.join(sorted({r['area'] for r in legado}))})")
    log(f"\nÁREA: {sum(r['verdict'] == 'ok' for r in a)} ✓ / {sum(r['verdict'] == 'no' for r in a)} ✗")
    by: dict = {}
    for r in a:
        by.setdefault(r["area"], [0, 0])[r["verdict"] == "no"] += 1
    for area, (ok, no) in sorted(by.items(), key=lambda kv: -sum(kv[1])):
        log(f"  {area:<24} ✓{ok:<4} ✗{no:<3} acerto {ok / (ok + no):.0%}")
    no_rows = [r for r in a if r["verdict"] == "no"]
    if no_rows:
        still = [r for r in no_rows if r["area"] in (r["areas_hoje"] or [])]
        log(f"  ✗ ainda presentes hoje: {len(still)} de {len(no_rows)} (o resto foi corrigido por reclassificação)")
        for r in still:
            log(f"    ✗ {r['area']}: {(r['story_title'] or '')[:80]}  (hoje: {', '.join(r['areas_hoje'])})")

    m = [r for r in rows if r["kind"] == "area_missing" and r["verdict"] == "ok"]
    if m:
        pend = [r for r in m if r["area"] not in (r["areas_hoje"] or [])]
        log(f"\nFALTOU ÁREA: {len(m)} indicações; {len(pend)} ainda faltam hoje")
        for r in pend:
            log(f"    + {r['area']}: {(r['story_title'] or '')[:80]}  (hoje: {', '.join(r['areas_hoje'] or [])})")


def export(conn, path: Path = EXPORT, since_hours: Optional[float] = None) -> int:
    rows = _rows(conn, since_hours)
    cols = ["id", "created_at", "story_id", "kind", "verdict", "area", "article_id", "source_name",
            "article_title", "story_title", "areas_hoje"]
    path.parent.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([",".join(r[c]) if c == "areas_hoje" and r[c] else r[c] for c in cols])
    return len(rows)
