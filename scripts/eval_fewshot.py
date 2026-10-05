"""Few-shot vs. prompt base, com split: exemplos só da metade 'treino', medição só na metade 'teste'."""
import csv
import json
import os
import random
import time

import httpx

from news.db import connect
from news.judge import same_fact

conn = connect()
labels = {}
for path in ("data/reference_pairs_rotulado.csv", "data/revisao_juiz_rotulado.csv"):
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        if r["mesmo_fato"] in ("0", "1"):
            labels[(int(r["id_a"]), int(r["id_b"]))] = r["mesmo_fato"] == "1"

def info(ia, ib):
    r = conn.execute("""select 1-(a.embedding<=>b.embedding) cos,
        abs(extract(epoch from a.published_at-b.published_at))/3600 dt,
        sa.name na, a.title ta, a.lede la, sb.name nb, b.title tb, b.lede lb
        from article a join article b on b.id=%s join source sa on sa.id=a.source_id join source sb on sb.id=b.source_id
        where a.id=%s""", (ib, ia)).fetchone()
    return {"ia": ia, "ib": ib, "y": labels[(ia, ib)], "cos": r["cos"], "dt": r["dt"],
            "a": {"fonte": r["na"], "titulo": r["ta"], "chamada": r["la"]},
            "b": {"fonte": r["nb"], "titulo": r["tb"], "chamada": r["lb"]}}

data = [info(*k) for k in sorted(labels)]
rng = random.Random(11)
rng.shuffle(data)
half = len(data) // 2
train, test = data[:half], data[half:]

# exemplos: negativos difíceis (maior cosseno) e positivos do treino
negs = sorted([d for d in train if not d["y"]], key=lambda d: -d["cos"])[:4]
poss = sorted([d for d in train if d["y"]], key=lambda d: -d["cos"])[:3]
MOTIVO_NEG = "Mesmo assunto geral, mas fatos diferentes: um é balanço, análise ou recorte distinto do outro."
MOTIVO_POS = "As duas relatam o mesmo acontecimento específico."
examples = []
for n, p in zip(negs, poss + [None] * 4):
    examples.append({**n, "mesmo_fato": False, "motivo": MOTIVO_NEG})
    if p:
        examples.append({**p, "mesmo_fato": True, "motivo": MOTIVO_POS})
print(f"treino={len(train)} teste={len(test)} (positivos teste={sum(d['y'] for d in test)}) exemplos={len(examples)}", flush=True)

def run(ex):
    out = []
    with httpx.Client(timeout=300) as c:
        for d in test:
            pred, why = same_fact(d["a"], d["b"], c, examples=ex)
            out.append((d, pred, why))
    return out

def report(name, res, region_only=False):
    sel = [(d, p) for d, p, _ in res if not region_only or (d["cos"] >= 0.88 and d["dt"] <= 6)]
    tp = sum(d["y"] and p for d, p in sel); fp = sum((not d["y"]) and p for d, p in sel)
    fn = sum(d["y"] and not p for d, p in sel)
    print(f"{name:<28} n={len(sel):>2} TP={tp} FP={fp} FN={fn} "
          f"precisão={tp/(tp+fp) if tp+fp else 0:.2f} recall={tp/(tp+fn) if tp+fn else 0:.2f}", flush=True)

t0 = time.time()
base = run(None); print(f"base: {time.time()-t0:.0f}s", flush=True)
if os.environ.get("ONLY_BASE") == "1":
    report("base (todos)", base); report("base (região candidata)", base, True); raise SystemExit
few = run(examples); print(f"few-shot: {time.time()-t0:.0f}s", flush=True)
for nm, res in (("base", base), ("few-shot", few)):
    report(nm + " (todos)", res); report(nm + " (região candidata)", res, True)
json.dump([{"ia": d["ia"], "ib": d["ib"], "y": d["y"], "base": b[1], "few": f[1], "cos": float(d["cos"]), "dt": float(d["dt"]),
            "why_few": f[2]} for d, b, f in zip(test, base, few)], open("/tmp/fewshot_res.json", "w"), ensure_ascii=False)
