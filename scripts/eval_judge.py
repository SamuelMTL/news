"""Mede o juiz local contra o gabarito rotulado à mão."""
import csv
import json
import sys
import time

import httpx

from news.db import connect
from news.judge import same_fact

conn = connect()
sims = json.load(open("data/.pairs_sim.json"))
rows = [r for r in csv.DictReader(open("data/reference_pairs_rotulado.csv", encoding="utf-8-sig"))
        if r["mesmo_fato"] in ("0", "1")]

def art(i):
    r = conn.execute("select a.title, a.lede, s.name from article a join source s on s.id=a.source_id where a.id=%s", (i,)).fetchone()
    return {"fonte": r["name"], "titulo": r["title"], "chamada": r["lede"]}

res, t0 = [], time.time()
with httpx.Client(timeout=180) as c:
    for r in rows:
        pred, why = same_fact(art(r["id_a"]), art(r["id_b"]), c)
        res.append({"y": r["mesmo_fato"] == "1", "pred": pred, "cos": sims[f"{r['id_a']}-{r['id_b']}"],
                    "ta": r["titulo_a"][:45], "tb": r["titulo_b"][:45], "why": why})
json.dump(res, open("/tmp/judge_res.json", "w"), ensure_ascii=False)
tp = sum(x["y"] and x["pred"] for x in res); fp = sum(not x["y"] and x["pred"] for x in res)
fn = sum(x["y"] and not x["pred"] for x in res); tn = sum(not x["y"] and not x["pred"] for x in res)
print(f"{len(res)} pares em {time.time()-t0:.0f}s | TP={tp} FP={fp} FN={fn} TN={tn}")
print(f"precisão={tp/(tp+fp) if tp+fp else 0:.2f} recall={tp/(tp+fn):.2f}")
for x in res:
    if x["y"] != x["pred"]:
        print(f"ERRO ({'FP' if x['pred'] else 'FN'}) cos={x['cos']:.3f}: {x['ta']} | {x['tb']}\n    -> {x['why']}")
