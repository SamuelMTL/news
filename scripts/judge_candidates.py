"""Julga com o LLM local todos os pares candidatos (cosseno >= COS e <= HORAS entre publicações)."""
import sys
import time

import httpx

from news.db import connect
from news.judge import MODEL, same_fact

COS, HORAS = 0.88, 6
conn = connect()
conn.execute("""CREATE TABLE IF NOT EXISTS pair_judgement (
  article_a BIGINT NOT NULL REFERENCES article(id) ON DELETE CASCADE,
  article_b BIGINT NOT NULL REFERENCES article(id) ON DELETE CASCADE,
  cosine REAL NOT NULL, dt_hours REAL NOT NULL, same_fact BOOLEAN NOT NULL, reason TEXT,
  model TEXT NOT NULL, judged_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (article_a, article_b, model))""")

cands = conn.execute("""
  SELECT a.id ia, b.id ib, 1-(a.embedding<=>b.embedding) cos,
         abs(extract(epoch from a.published_at-b.published_at))/3600 dt,
         sa.name na, a.title ta, a.lede la, sb.name nb, b.title tb, b.lede lb
  FROM article a JOIN article b ON a.id<b.id AND a.source_id<>b.source_id
  JOIN source sa ON sa.id=a.source_id JOIN source sb ON sb.id=b.source_id
  WHERE 1-(a.embedding<=>b.embedding) >= %s
    AND abs(extract(epoch from a.published_at-b.published_at)) <= %s*3600
    AND NOT EXISTS (SELECT 1 FROM pair_judgement j WHERE j.article_a=a.id AND j.article_b=b.id AND j.model=%s)
  ORDER BY cos DESC""", (COS, HORAS, MODEL)).fetchall()
print(f"{len(cands)} candidatos", flush=True)

t0 = time.time()
with httpx.Client(timeout=180) as c:
    for n, r in enumerate(cands, 1):
        try:
            ok, why = same_fact({"fonte": r["na"], "titulo": r["ta"], "chamada": r["la"]},
                                {"fonte": r["nb"], "titulo": r["tb"], "chamada": r["lb"]}, c)
        except Exception as e:  # noqa: BLE001 — um erro não derruba as horas já gastas
            print("erro", r["ia"], r["ib"], e, flush=True)
            continue
        conn.execute("INSERT INTO pair_judgement VALUES (%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT DO NOTHING",
                     (r["ia"], r["ib"], r["cos"], r["dt"], ok, why, MODEL))
        if n % 20 == 0:
            print(f"{n}/{len(cands)} ({time.time()-t0:.0f}s)", flush=True)
print("fim", flush=True)
