"""Candidatos a "mesmo fato" e julgamento pelo LLM local (§5.3 adaptado, ver README)."""
from __future__ import annotations

import httpx

from .judge import MODEL, same_fact

MAX_FALHAS_SEGUIDAS = 5
COS, HORAS = 0.90, 6  # candidatos: cosseno >= COS e <= HORAS entre publicações (0,88 até 05/10; subiu p/ reduzir a fila do juiz)

_CANDIDATES = """
  SELECT a.id ia, b.id ib, 1-(a.embedding<=>b.embedding) cos,
         abs(extract(epoch from a.published_at-b.published_at))/3600 dt,
         sa.name na, a.title ta, a.lede la, sb.name nb, b.title tb, b.lede lb
  FROM article a JOIN article b ON a.id<b.id AND a.source_id<>b.source_id
  JOIN source sa ON sa.id=a.source_id JOIN source sb ON sb.id=b.source_id
  WHERE a.embedding IS NOT NULL AND b.embedding IS NOT NULL
    AND NOT a.auto_generated AND NOT b.auto_generated
    AND 1-(a.embedding<=>b.embedding) >= %s
    AND abs(extract(epoch from a.published_at-b.published_at)) <= %s*3600
    AND (%s::float IS NULL OR (a.published_at > now() - make_interval(secs => %s*3600)
                               AND b.published_at > now() - make_interval(secs => %s*3600)))
    AND NOT EXISTS (SELECT 1 FROM pair_judgement j
                    WHERE j.article_a=a.id AND j.article_b=b.id AND j.model=%s)
  ORDER BY cos DESC LIMIT %s"""


def judge_candidates(conn, limit: int = 200, log=print, since_hours: float = None) -> int:
    rows = conn.execute(_CANDIDATES, (COS, HORAS, since_hours, since_hours, since_hours, MODEL, limit)).fetchall()
    done = fails = 0
    with httpx.Client(timeout=300) as c:
        for r in rows:
            try:
                ok, why = same_fact({"fonte": r["na"], "titulo": r["ta"], "chamada": r["la"]},
                                    {"fonte": r["nb"], "titulo": r["tb"], "chamada": r["lb"]}, c)
                fails = 0
            except httpx.HTTPError as exc:  # um timeout não pode perder o lote inteiro; o par fica na fila
                fails += 1
                log(f"  falha no par {r['ia']}/{r['ib']}: {type(exc).__name__}")
                if fails >= MAX_FALHAS_SEGUIDAS:
                    log("  Ollama parece fora do ar; interrompendo o lote")
                    break
                continue
            conn.execute("""INSERT INTO pair_judgement
                            (article_a, article_b, cosine, dt_hours, same_fact, reason, model)
                            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                         (r["ia"], r["ib"], r["cos"], r["dt"], ok, why, MODEL))
            done += 1
            if done % 20 == 0:
                log(f"  julgados {done}/{len(rows)}")
    return done
