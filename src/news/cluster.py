"""Agrupa artigos em stories a partir dos pares aprovados pelo juiz.

Ligação completa: um artigo (ou grupo) só entra em outro se for aprovado contra TODOS os
membros. Um único falso positivo não arrasta mais um terceiro artigo para o grupo.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Set, Tuple

from .judge import MODEL

STORY_WINDOW_HOURS = 72


def complete_linkage(edges: Iterable[Tuple[int, int, float]]) -> List[Set[int]]:
    """edges: (a, b, cosseno) aprovados. Devolve grupos com >= 2 artigos."""
    approved: Set[Tuple[int, int]] = set()
    ordered = sorted(edges, key=lambda e: -e[2])
    for a, b, _ in ordered:
        approved.add((min(a, b), max(a, b)))
    group_of: Dict[int, Set[int]] = {}
    for a, b, _ in ordered:
        ga = group_of.setdefault(a, {a})
        gb = group_of.setdefault(b, {b})
        if ga is gb:
            continue
        if all((min(x, y), max(x, y)) in approved for x in ga for y in gb):
            merged = ga | gb
            for x in merged:
                group_of[x] = merged
    seen, groups = set(), []
    for g in group_of.values():
        if id(g) not in seen and len(g) >= 2:
            seen.add(id(g))
            groups.append(g)
    return groups


def rebuild_stories(conn) -> int:
    """Recria as stories a partir dos julgamentos. Idempotente."""
    edges = [(r["article_a"], r["article_b"], r["cosine"]) for r in conn.execute(
        "SELECT article_a, article_b, cosine FROM pair_judgement WHERE model=%s AND same_fact", (MODEL,))]
    groups = complete_linkage(edges)

    with conn.transaction():
        conn.execute("UPDATE article SET story_id=NULL")
        conn.execute("DELETE FROM story")
        for g in sorted(groups, key=lambda s: min(s)):
            ids = sorted(g)
            sid = conn.execute(
                """INSERT INTO story (first_seen_at, last_seen_at, article_count, distinct_source_count)
                   SELECT min(published_at), max(published_at), count(*), count(DISTINCT source_id)
                   FROM article WHERE id = ANY(%s) RETURNING id""", (ids,)).fetchone()["id"]
            conn.execute("UPDATE article SET story_id=%s WHERE id = ANY(%s)", (sid, ids))
        conn.execute("""UPDATE story s SET centroid=(SELECT avg(embedding) FROM article a WHERE a.story_id=s.id),
                        areas=(SELECT array_agg(DISTINCT ar) FROM article a JOIN source so ON so.id=a.source_id,
                               unnest(so.areas) ar WHERE a.story_id=s.id)""")
        conn.execute("""UPDATE story s SET title=(SELECT a.title FROM article a WHERE a.story_id=s.id
                        ORDER BY a.embedding <=> s.centroid LIMIT 1)""")
        conn.execute("""UPDATE story SET status = CASE
                        WHEN last_seen_at < now() - make_interval(hours => %s) THEN 'closed' ELSE 'open' END""",
                     (STORY_WINDOW_HOURS,))
    return len(groups)
