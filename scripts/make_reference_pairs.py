"""Gera pares de artigos (de fontes distintas) para rotular à mão: 1 = mesmo fato, 0 = não.

Amostra estratificada por similaridade para cobrir a região onde o limiar decide.
A similaridade fica fora do CSV para não ancorar quem rotula; vai em data/.pairs_sim.json.
"""
import csv
import json
import random

from news.db import connect

BANDS = [(0.95, 1.01, 8), (0.90, 0.95, 14), (0.85, 0.90, 14), (0.80, 0.85, 12), (0.75, 0.80, 8)]
rng = random.Random(42)
conn = connect()

pairs, sims = [], {}
for lo, hi, n in BANDS:
    rows = conn.execute("""
        SELECT a.id ia, b.id ib, 1-(a.embedding<=>b.embedding) sim,
               sa.name na, a.title ta, left(a.lede,200) la,
               sb.name nb, b.title tb, left(b.lede,200) lb
        FROM article a JOIN article b ON a.id<b.id AND a.source_id<>b.source_id
        JOIN source sa ON sa.id=a.source_id JOIN source sb ON sb.id=b.source_id
        WHERE 1-(a.embedding<=>b.embedding) >= %s AND 1-(a.embedding<=>b.embedding) < %s""",
        (lo, hi)).fetchall()
    # no máx. 1 par por artigo, para a amostra não se concentrar numa notícia só
    rng.shuffle(rows)
    used, picked = set(), []
    for r in rows:
        if r["ia"] in used or r["ib"] in used:
            continue
        used |= {r["ia"], r["ib"]}
        picked.append(r)
        if len(picked) == n:
            break
    pairs += picked

rng.shuffle(pairs)
with open("data/reference_pairs.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["id_a", "id_b", "fonte_a", "titulo_a", "chamada_a", "fonte_b", "titulo_b", "chamada_b", "mesmo_fato"])
    for r in pairs:
        w.writerow([r["ia"], r["ib"], r["na"], r["ta"], r["la"], r["nb"], r["tb"], r["lb"], ""])
        sims[f'{r["ia"]}-{r["ib"]}'] = round(r["sim"], 4)
json.dump(sims, open("data/.pairs_sim.json", "w"))
print(len(pairs), "pares")
