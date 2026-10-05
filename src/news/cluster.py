"""Agrupa artigos em stories a partir dos pares aprovados pelo juiz.

Ligação completa: um artigo (ou grupo) só entra em outro se for aprovado contra TODOS os
membros. Um único falso positivo não arrasta mais um terceiro artigo para o grupo.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Set, Tuple

from .judge import MODEL
from .simhash import find_republications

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


def match_existing(groups: List[Set[int]], old: Dict[int, int]) -> List[int]:
    """Para cada grupo, o id da story existente com mais artigos em comum (ou 0 se não houver).

    Cada story antiga é reaproveitada por no máximo um grupo, para o id e a análise já
    gerada sobreviverem a um reagrupamento.
    """
    claimed: Set[int] = set()
    result = [0] * len(groups)
    for i in sorted(range(len(groups)), key=lambda i: (-len(groups[i]), min(groups[i]))):
        votes: Dict[int, int] = {}
        for art in groups[i]:
            if art in old:
                votes[old[art]] = votes.get(old[art], 0) + 1
        for sid in sorted(votes, key=lambda k: (-votes[k], k)):
            if sid not in claimed:
                claimed.add(sid)
                result[i] = sid
                break
    return result


def _mark_republications(conn) -> None:
    """Dentro de cada story, marca cópias (quase) idênticas de outro veículo; não contam como fonte distinta."""
    conn.execute("UPDATE article SET republication_of=NULL WHERE republication_of IS NOT NULL")
    rows = conn.execute("""SELECT id, story_id, source_id, published_at, simhash, body FROM article
                           WHERE story_id IS NOT NULL AND simhash IS NOT NULL""").fetchall()
    by_story: Dict[int, list] = {}
    for r in rows:
        by_story.setdefault(r["story_id"], []).append(r)
    for items in by_story.values():
        for copy_id, original_id in find_republications(items).items():
            conn.execute("UPDATE article SET republication_of=%s WHERE id=%s", (original_id, copy_id))


def rebuild_stories(conn) -> int:
    """Atualiza as stories a partir dos julgamentos, preservando ids. Idempotente."""
    edges = [(r["article_a"], r["article_b"], r["cosine"]) for r in conn.execute(
        "SELECT article_a, article_b, cosine FROM pair_judgement WHERE model=%s AND same_fact", (MODEL,))]
    groups = complete_linkage(edges)
    old = {r["id"]: r["story_id"] for r in conn.execute(
        "SELECT id, story_id FROM article WHERE story_id IS NOT NULL")}
    reuse = match_existing(groups, old)

    with conn.transaction():
        conn.execute("UPDATE article SET story_id=NULL WHERE story_id IS NOT NULL")
        keep = []
        for g, sid in zip(groups, reuse):
            if not sid:
                sid = conn.execute("INSERT INTO story (first_seen_at, last_seen_at) VALUES (now(), now()) "
                                   "RETURNING id").fetchone()["id"]
            keep.append(sid)
            conn.execute("UPDATE article SET story_id=%s WHERE id = ANY(%s)", (sid, sorted(g)))
        conn.execute("DELETE FROM story WHERE id <> ALL(%s)", (keep,))
        _mark_republications(conn)
        conn.execute("""UPDATE story s SET first_seen_at=x.f, last_seen_at=x.l, article_count=x.n,
                               distinct_source_count=x.d
                        FROM (SELECT story_id, min(published_at) f, max(published_at) l, count(*) n,
                                     count(DISTINCT source_id) FILTER (WHERE republication_of IS NULL) d
                              FROM article WHERE story_id IS NOT NULL
                              GROUP BY story_id) x WHERE x.story_id=s.id""")
        conn.execute("""UPDATE story s SET centroid=(SELECT avg(embedding) FROM article a WHERE a.story_id=s.id),
                        areas=(SELECT array_agg(DISTINCT ar) FROM article a JOIN source so ON so.id=a.source_id,
                               unnest(so.areas) ar WHERE a.story_id=s.id)""")
        conn.execute("""UPDATE story s SET title=(SELECT a.title FROM article a WHERE a.story_id=s.id
                        ORDER BY a.embedding <=> s.centroid LIMIT 1)""")
        conn.execute("""UPDATE story SET status = CASE
                        WHEN last_seen_at < now() - make_interval(hours => %s) THEN 'closed' ELSE 'open' END""",
                     (STORY_WINDOW_HOURS,))
    return len(groups)
