"""Avalia regras de área por conteúdo contra os votos de feedback (tabela feedback).

Gabarito: positivo = área com ✓ ou "faltou área"; negativo = área com ✗. Só pares votados contam.
Métodos: herança (regra atual), embedding zero-shot (protótipos de texto), LLM local (--llm).

  .venv/bin/python scripts/eval_area.py [--llm]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict

import numpy as np

from news.db import connect

DESC = {
    "politica": "política brasileira: governo, Congresso, eleições, candidatos, partidos, Supremo e tribunais eleitorais",
    "economia": "economia: inflação, juros, PIB, emprego, impostos, contas públicas, salários e política econômica",
    "mercado": "mercado financeiro: bolsa de valores, ações, dólar, investimentos, resultados de empresas",
    "internacional": "notícias internacionais: guerras, governos de outros países, ONU, política externa, eventos no exterior",
    "ciencia": "ciência e saúde: pesquisas, descobertas científicas, medicina, doenças, espaço, meio ambiente",
    "tecnologia": "tecnologia: aplicativos, celulares, inteligência artificial, internet, empresas de tecnologia, segurança digital",
    "df": "Distrito Federal: Brasília, GDF, governo do DF, cidades do DF, notícias locais do Distrito Federal",
    "geral": "cotidiano e variedades: crimes, polícia, esportes, cultura, entretenimento, loterias, acidentes, curiosidades",
    "movimentos": "movimentos sociais, direitos humanos, trabalhadores, sindicatos, protestos",
    "investigativo": "reportagem investigativa: denúncias, corrupção, apuração jornalística aprofundada",
}


def load(conn):
    labels = defaultdict(dict)  # story_id -> {area: 0/1}
    for r in conn.execute("SELECT story_id, kind, verdict, area FROM feedback WHERE kind IN ('area','area_missing')"):
        labels[r["story_id"]][r["area"]] = 1 if (r["kind"] == "area_missing" or r["verdict"] == "ok") else 0
    stories = {}
    for sid in labels:
        st = conn.execute("SELECT title, areas FROM story WHERE id=%s", (sid,)).fetchone()
        arts = conn.execute("""SELECT a.title, a.lede, a.embedding::text emb, so.name FROM article a
                               JOIN source so ON so.id=a.source_id
                               WHERE a.story_id=%s AND a.republication_of IS NULL AND a.embedding IS NOT NULL
                               ORDER BY a.published_at""", (sid,)).fetchall()
        vec = np.mean([json.loads(a["emb"]) for a in arts], axis=0)
        stories[sid] = {"title": st["title"], "inherited": set(st["areas"] or []), "arts": arts,
                        "vec": vec / np.linalg.norm(vec)}
    return labels, stories


def metrics(labels, pred):
    """pred: story_id -> set de áreas previstas. Conta só os pares votados."""
    tp = fp = fn = tn = 0
    for sid, lab in labels.items():
        for area, y in lab.items():
            p = area in pred[sid]
            tp += p and y; fp += p and not y; fn += (not p) and y; tn += (not p) and not y
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, prec=prec, rec=rec, f1=f1, acc=(tp + tn) / (tp + fp + fn + tn))


def show(name, m):
    print(f"{name:<34} P={m['prec']:.2f} R={m['rec']:.2f} F1={m['f1']:.2f} acc={m['acc']:.2f}  (tp={m['tp']} fp={m['fp']} fn={m['fn']} tn={m['tn']})")


def embed_scores(stories):
    from news.embed import _get_model
    model = _get_model()
    names = list(DESC)
    protos = model.encode([f"query: {DESC[a]}" for a in names], normalize_embeddings=True, show_progress_bar=False)
    return names, {sid: dict(zip(names, protos @ s["vec"])) for sid, s in stories.items()}


def top_pred(scores, delta, floor, k):
    out = {}
    for sid, sc in scores.items():
        ranked = sorted(sc, key=sc.get, reverse=True)
        best = sc[ranked[0]]
        out[sid] = {a for a in ranked[:k] if sc[a] >= best - delta and sc[a] >= floor}
    return out


LLM_PROMPT = """Classifique o assunto de uma notícia em uma ou mais áreas. Escolha SOMENTE pelo conteúdo, não pelo veículo.

Áreas:
{areas}

Regras: use "geral" para crimes, esportes, cultura, loterias e cotidiano; use "df" só se o fato acontece no Distrito Federal; \
escolha no máximo 2 áreas, a mais específica primeiro.

Notícia ({n} matérias sobre o mesmo fato):
{materias}

Responda JSON: {{"areas": ["..."]}}"""


def llm_pred(stories):
    import httpx
    from news.judge import MODEL, OLLAMA_URL
    areas = "\n".join(f"- {a}: {d}" for a, d in DESC.items())
    out = {}
    with httpx.Client(timeout=300) as client:
        for sid, s in stories.items():
            mat = "\n".join(f"* {a['title']} — {(a['lede'] or '')[:300]}" for a in s["arts"][:4])
            body = {"model": MODEL, "stream": False, "format": "json", "keep_alive": "30s",
                    "options": {"temperature": 0, "num_ctx": 8192},
                    "messages": [{"role": "user", "content": LLM_PROMPT.format(areas=areas, n=len(s["arts"]), materias=mat)}]}
            got = json.loads(client.post(OLLAMA_URL, json=body).json()["message"]["content"]).get("areas", [])
            out[sid] = {a for a in got if a in DESC}
            print(f"  story {sid}: {sorted(out[sid])}", file=sys.stderr)
    return out


def main():
    conn = connect()
    labels, stories = load(conn)
    n = sum(len(v) for v in labels.values())
    print(f"{len(labels)} stories, {n} pares votados ({sum(sum(v.values()) for v in labels.values())} positivos)\n")

    show("herança da fonte (regra atual)", metrics(labels, {s: stories[s]["inherited"] for s in labels}))

    _, scores = embed_scores(stories)
    print("\nembedding zero-shot (livre = qualquer área; ∩ = só entre as herdadas):")
    for delta in (0.0, 0.01, 0.02, 0.03):
        for k in (1, 2):
            p = top_pred(scores, delta, 0.0, k)
            show(f"  livre  k={k} delta={delta:.2f}", metrics(labels, p))
            show(f"  ∩      k={k} delta={delta:.2f}", metrics(labels, {s: p[s] & stories[s]["inherited"] for s in p}))

    if "--llm" in sys.argv:
        print("\nLLM local:")
        p = llm_pred(stories)
        show("  livre", metrics(labels, p))
        show("  ∩ herdadas", metrics(labels, {s: p[s] & stories[s]["inherited"] for s in p}))
        print("\nerros do LLM (previsto → votado):")
        for sid, lab in labels.items():
            wrong = {a: y for a, y in lab.items() if (a in p[sid]) != bool(y)}
            if wrong:
                print(f"  {sid} {stories[sid]['title'][:50]!r} previu {sorted(p[sid])}; divergiu em {wrong}")


if __name__ == "__main__":
    main()
