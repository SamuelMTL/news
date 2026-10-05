"""Página de revisão do juiz local: todos os pares aprovados + amostra dos rejeitados.

A decisão do juiz fica fora da página (data/.review_verdicts.json) para não ancorar quem revisa.
Pares que você já rotulou à mão são pulados: o gabarito deles já existe.
"""
import csv
import glob
import json
import os
import random

from news.db import connect

MODEL = os.environ.get("NEWS_JUDGE_MODEL", "qwen2.5:7b")
TAG = os.environ.get("REVIEW_TAG", "")  # sufixo p/ não colidir com a rodada anterior
MIN_COS_ALL = float(os.environ.get("MIN_COS_ALL", "2"))  # rejeitados com cos >= isto entram todos
N_REJEITADOS = int(os.environ.get("N_REJEITADOS", "40"))
rng = random.Random(7)
conn = connect()
done = {f'{r["id_a"]}-{r["id_b"]}'
        for path in ("data/reference_pairs_rotulado.csv", "data/revisao_juiz_rotulado.csv")
        for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["mesmo_fato"] in ("0", "1")}

rows = conn.execute("""SELECT j.*, a.title ta, a.lede la, a.url_original ua, a.published_at pa, sa.name na,
                              b.title tb, b.lede lb, b.url_original ub, b.published_at pb, sb.name nb
    FROM pair_judgement j JOIN article a ON a.id=j.article_a JOIN article b ON b.id=j.article_b
    JOIN source sa ON sa.id=a.source_id JOIN source sb ON sb.id=b.source_id
    WHERE j.model=%s""", (MODEL,)).fetchall()
rows = [r for r in rows if f'{r["article_a"]}-{r["article_b"]}' not in done]
yes = [r for r in rows if r["same_fact"]]
no = [r for r in rows if not r["same_fact"]]
top = [r for r in no if r["cosine"] >= MIN_COS_ALL]
rest = [r for r in no if r["cosine"] < MIN_COS_ALL]
rng.shuffle(rest)
chosen = yes + top + rest[:N_REJEITADOS]
rng.shuffle(chosen)

def art(n, t, l, u, d):
    return {"fonte": n, "titulo": t, "chamada": l or "", "url": u, "data": d.strftime("%d/%m %H:%M")}

pairs, verdicts = [], {}
for r in chosen:
    key = f'{r["article_a"]}-{r["article_b"]}'
    pairs.append({"key": key, "a": {"id": r["article_a"], **art(r["na"], r["ta"], r["la"], r["ua"], r["pa"])},
                  "b": {"id": r["article_b"], **art(r["nb"], r["tb"], r["lb"], r["ub"], r["pb"])}})
    verdicts[key] = {"juiz": r["same_fact"], "cos": r["cosine"], "dt": r["dt_hours"]}
json.dump(verdicts, open(f"data/.review_verdicts{TAG}.json", "w"))

html = (open("scripts/rotular_template.html", encoding="utf-8").read()
        .replace("__PAIRS__", json.dumps(pairs, ensure_ascii=False))
        .replace("__STORE__", f"news-revisao-v1{TAG}").replace("__OUT__", f"revisao_juiz_rotulado{TAG}.csv"))
open(f"data/revisar{TAG}.html", "w", encoding="utf-8").write(html)
print(f"{len(yes)} aprovados + {len(top)} rejeitados cos>={MIN_COS_ALL} (todos) + {min(N_REJEITADOS, len(rest))} sorteados de {len(rest)} = {len(pairs)} pares -> data/revisar{TAG}.html")
