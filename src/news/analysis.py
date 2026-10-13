"""Análise contrastiva de uma story (§5.4 e §5.5): o que as fontes concordam, divergem e escolhem contar.

Sem rótulo de viés: só diferenças observáveis e verificáveis no texto. Tudo que o modelo cita como
trecho literal (léxico, vozes) é conferido contra o texto da matéria; o que não aparece é descartado.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Dict, List, Optional

import httpx
from psycopg.types.json import Jsonb

from .judge import MODEL, OLLAMA_URL

PROMPT_VERSION = "v3"
MIN_SOURCES = 2          # doc diz >=3; começamos em 2 porque a maioria das stories tem 2 fontes
RECENT_HOURS = 72
CHARS_BUDGET = 9000      # texto total enviado ao modelo, dividido entre as matérias

BOILERPLATE = re.compile(r"\b(abaixo|leia (tamb[eé]m|mais)|veja (tamb[eé]m|mais)|siga|clique|inscreva|newsletter|"
                         r"whatsapp|compartilh)", re.I)

PROMPT = """Você é um analista de mídia. Compare como {n} veículos noticiaram O MESMO FATO.
Use SOMENTE o que está nos textos abaixo. Não use conhecimento externo. Não atribua orientação \
política aos veículos e não avalie quem está certo: descreva apenas diferenças observáveis.

{materias}

Responda APENAS com JSON neste formato (listas vazias quando não houver o que dizer):
{{
  "consenso": [{{"fato": "<fato em que as matérias concordam>", "fontes": [<números>]}}],
  "divergencias": [{{"tema": "<o que as matérias afirmam de forma INCOMPATÍVEL>",
                    "posicoes": [{{"fonte": <número>, "resumo": "<o que esta matéria afirma>"}}]}}],
  "exclusivas": [{{"afirmacao": "<informação concreta que só uma matéria traz>", "fonte": <número>}}],
  "enquadramento": [{{"fonte": <número>,
                     "lexico": ["<palavra ou expressão de até 6 palavras, copiada literalmente do corpo do texto (não do título), com carga avaliativa ou de enquadramento>"],
                     "vozes_citadas": ["<pessoa ou instituição que a matéria cita como fonte de uma declaração, copiada do texto>"]}}]
}}
Regras importantes:
- "divergencias" é SÓ para afirmações incompatíveis (números diferentes para a mesma coisa, causas ou \
atribuições diferentes). Uma matéria ter mais detalhes que a outra NÃO é divergência: isso vai em "exclusivas".
- "exclusivas" só traz fatos concretos. Ignore chamadas de navegação ("veja os gráficos abaixo", "leia também") \
e não repita o que já está em "consenso".
- "lexico" e "vozes_citadas": só trechos que existem literalmente no texto da matéria. Se não houver \
escolha de palavras relevante, deixe a lista vazia; não copie o título.
- Cite cada afirmação com o número da matéria."""


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", _fold(s)).strip()


NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
PRESENT = 0.6   # fração de números/palavras do trecho que precisa estar no texto para "já consta lá"


def _tokens(claim: str) -> List[str]:
    f = _fold(claim)
    return NUM_RE.findall(f) + [w for w in re.findall(r"[a-z]{5,}", f)]


def claim_in_text(claim: str, text: str) -> bool:
    """A afirmação já consta (em substância) neste texto? Cobertura de números e palavras >= PRESENT."""
    toks = _tokens(claim)
    if not toks:
        return False
    body = _fold(text)
    return sum(1 for t in toks if t in body) / len(toks) >= PRESENT


def is_fake_divergence(d: dict) -> bool:
    """Posições com os mesmos números e/ou 'com/sem detalhes' são nível de detalhe, não conflito."""
    pos = [p["resumo"] for p in d["posicoes"]]
    if any(re.search(r"\b(sem|com|mais|menos) detalhes?\b", p, re.I) for p in pos):
        return True
    nums = [frozenset(NUM_RE.findall(p)) for p in pos]
    return bool(nums[0]) and all(n == nums[0] for n in nums)


def article_text(a: dict, per_article: int) -> (str, str):
    """Retorna (texto, base): 'corpo' se há texto da matéria, senão 'chamada'."""
    body = (a["body"] or "").strip()
    if a["body_status"] in ("full", "partial") and len(body) > len((a["lede"] or "")) + 80:
        return body[:per_article], "corpo"
    return (a["lede"] or "").strip(), "chamada"


def build_prompt(articles: List[dict]) -> (str, List[dict]):
    per = min(2500, CHARS_BUDGET // max(1, len(articles)))
    blocks, used = [], []
    for i, a in enumerate(articles, 1):
        text, basis = article_text(a, per)
        blocks.append(f"MATÉRIA {i} — {a['source_name']}\nTítulo: {a['title']}\nTexto ({basis}): {text}")
        used.append({"n": i, "article_id": a["id"], "source_id": a["source_id"],
                     "source_name": a["source_name"], "basis": basis, "text": text,
                     "paywall": a["paywall_declared"]})
    return PROMPT.format(n=len(articles), materias="\n\n".join(blocks)), used


def verify_quotes(analysis: dict, used: List[dict]) -> dict:
    """Mantém só léxico/vozes que existem literalmente no texto da própria matéria."""
    texts = {u["n"]: _norm_ws(u["text"]) for u in used}
    dropped = 0
    for fr in analysis.get("enquadramento", []):
        t = texts.get(fr.get("fonte"), "")
        for key in ("lexico", "vozes_citadas"):
            kept = [x for x in fr.get(key, []) if isinstance(x, str) and _norm_ws(x) and _norm_ws(x) in t]
            dropped += len(fr.get(key, [])) - len(kept)
            fr[key] = kept
    analysis["_descartados_nao_literais"] = dropped
    return analysis


def normalize(raw: dict, n: int, texts: Optional[Dict[int, str]] = None) -> dict:
    """Garante o formato e descarta referências a matérias que não existem."""
    ok = lambda x: isinstance(x, int) and 1 <= x <= n  # noqa: E731
    out = {"consenso": [], "divergencias": [], "exclusivas": [], "enquadramento": []}
    for c in raw.get("consenso", []) or []:
        fontes = [f for f in c.get("fontes", []) if ok(f)]
        if c.get("fato") and fontes:
            out["consenso"].append({"fato": c["fato"], "fontes": fontes})
    for d in raw.get("divergencias", []) or []:
        pos = [p for p in d.get("posicoes", []) if ok(p.get("fonte")) and p.get("resumo")]
        if d.get("tema") and len(pos) >= 2:  # divergência exige pelo menos duas posições
            cand = {"tema": d["tema"], "posicoes": pos}
            if not is_fake_divergence(cand):
                out["divergencias"].append(cand)
    for e in raw.get("exclusivas", []) or []:
        if not (e.get("afirmacao") and ok(e.get("fonte")) and not BOILERPLATE.search(e["afirmacao"])):
            continue
        # exclusiva de verdade: não pode já constar no texto de nenhuma outra matéria
        if texts and any(claim_in_text(e["afirmacao"], t) for k, t in texts.items() if k != e["fonte"]):
            continue
        if True:
            out["exclusivas"].append({"afirmacao": e["afirmacao"], "fonte": e["fonte"]})
    for f in raw.get("enquadramento", []) or []:
        if ok(f.get("fonte")):
            out["enquadramento"].append({"fonte": f["fonte"], "lexico": [x for x in (f.get("lexico") or []) if isinstance(x, str) and len(x.split()) <= 6],
                                         "vozes_citadas": f.get("vozes_citadas", []) or []})
    # Omissão de X = fato exclusivo de outra matéria (por definição, ausente em X). Derivado, não gerado.
    for f in out["enquadramento"]:
        f["omissoes"] = [e["afirmacao"] for e in out["exclusivas"] if e["fonte"] != f["fonte"]]
    return out


def call_llm(prompt: str, client: httpx.Client) -> Optional[dict]:
    body = {"model": MODEL, "stream": False, "format": "json", "keep_alive": "30s",
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "user", "content": prompt}]}
    for _ in range(2):  # uma nova tentativa se o JSON vier quebrado
        r = client.post(OLLAMA_URL, json=body)
        r.raise_for_status()
        try:
            return json.loads(r.json()["message"]["content"])
        except ValueError:
            continue
    return None


def input_hash(article_ids: List[int], texts: Optional[List[str]] = None) -> str:
    """Muda se mudar o conjunto de artigos, o modelo, o prompt ou o texto (ex.: nova limpeza de boilerplate)."""
    blob = f"{PROMPT_VERSION}|{MODEL}|{sorted(article_ids)}|{'|'.join(sorted(texts or []))}"
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


TOPIC_COS = 0.85  # e5 comprime scores: abaixo disso nem o assunto é parecido


def refresh_coverage(conn) -> tuple:
    """Recalcula só a cobertura por fonte das análises existentes (SQL puro, sem LLM). Retorna (total, alteradas)."""
    rows = conn.execute("SELECT story_id, coverage_gap FROM story_analysis").fetchall()
    changed = 0
    for r in rows:
        new = coverage_gap(conn, r["story_id"])
        if [f["source_id"] for f in new["fontes"]] != [f["source_id"] for f in r["coverage_gap"]["fontes"]]:
            changed += 1
        conn.execute("UPDATE story_analysis SET coverage_gap=%s WHERE story_id=%s", (Jsonb(new), r["story_id"]))
    return len(rows), changed


def coverage_gap(conn, story_id: int) -> dict:
    """Fontes que publicavam na janela da story mas não têm NENHUMA matéria sequer parecida com ela.

    Não usamos "fonte fora do grupo": o recall do agrupamento é ~50%, então isso mostraria como
    "ignorou" fontes que só não foram agrupadas. Exigimos ausência até de matéria do mesmo assunto
    (cosseno >= TOPIC_COS com o centróide). Ainda assim, ausência no feed RSS não prova ausência de cobertura.
    """
    rows = conn.execute("""
        WITH st AS (SELECT first_seen_at f, last_seen_at l, areas, centroid FROM story WHERE id=%s)
        SELECT s.id, s.name FROM source s, st
        WHERE s.active AND s.consecutive_failures = 0
          AND (s.areas && st.areas OR 'geral' = ANY(s.areas) OR st.areas IS NULL)
          AND EXISTS (SELECT 1 FROM article a WHERE a.source_id=s.id
                      AND a.published_at BETWEEN st.f - interval '12 hours' AND st.l + interval '12 hours')
          AND NOT EXISTS (SELECT 1 FROM article a WHERE a.source_id=s.id AND a.embedding IS NOT NULL
                      AND a.published_at BETWEEN st.f - interval '12 hours' AND st.l + interval '12 hours'
                      AND 1-(a.embedding <=> st.centroid) >= %s)
        ORDER BY s.name""", (story_id, TOPIC_COS)).fetchall()
    return {"fontes": [{"source_id": r["id"], "nome": r["name"]} for r in rows],
            "criterio": f"sem matéria publicada na janela com similaridade >= {TOPIC_COS} à story",
            "ressalva": "Ausência no feed RSS não prova ausência de cobertura."}


def _articles(conn, story_id: int) -> List[dict]:
    return conn.execute("""SELECT a.id, a.source_id, so.name source_name, a.title, a.lede, a.body, a.body_status, a.paywall_declared
        FROM article a JOIN source so ON so.id=a.source_id
        WHERE a.story_id=%s AND a.republication_of IS NULL ORDER BY a.published_at""", (story_id,)).fetchall()


def analyze_story(conn, story_id: int, client: httpx.Client, force: bool = False) -> Optional[str]:
    arts = _articles(conn, story_id)
    h = input_hash([a["id"] for a in arts], [(a["body"] or a["lede"] or "") for a in arts])
    if not force and conn.execute("SELECT 1 FROM story_analysis WHERE story_id=%s AND input_hash=%s",
                                  (story_id, h)).fetchone():
        return None  # cache: nada mudou
    prompt, used = build_prompt(arts)
    raw = call_llm(prompt, client)
    if raw is None:
        return "json_invalido"
    a = verify_quotes(normalize(raw, len(arts), {u["n"]: u["text"] for u in used}), used)
    to_sid = {u["n"]: u["source_id"] for u in used}
    consenso = [{"fato": c["fato"], "fontes": [to_sid[f] for f in c["fontes"]]} for c in a["consenso"]]
    diverg = [{"tema": d["tema"], "posicoes": [{"source_id": to_sid[p["fonte"]], "resumo": p["resumo"]}
                                               for p in d["posicoes"]]} for d in a["divergencias"]]
    excl = [{"afirmacao": e["afirmacao"], "source_id": to_sid[e["fonte"]]} for e in a["exclusivas"]]
    framing = [{"source_id": to_sid[f["fonte"]], "lexico": f["lexico"], "vozes_citadas": f["vozes_citadas"],
                "omissoes": f["omissoes"]} for f in a["enquadramento"]]
    basis = [{"source_id": u["source_id"], "article_id": u["article_id"], "base": u["basis"],
              "paywall_declarado": u["paywall"]} for u in used]
    conn.execute("""INSERT INTO story_analysis (story_id, model, input_hash, consensus, divergences, exclusives,
                                                framing, coverage_gap, text_basis, dropped_quotes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (story_id) DO UPDATE SET generated_at=now(), model=EXCLUDED.model,
                      input_hash=EXCLUDED.input_hash, consensus=EXCLUDED.consensus, divergences=EXCLUDED.divergences,
                      exclusives=EXCLUDED.exclusives, framing=EXCLUDED.framing, coverage_gap=EXCLUDED.coverage_gap,
                      text_basis=EXCLUDED.text_basis, dropped_quotes=EXCLUDED.dropped_quotes""",
                 (story_id, MODEL, h, Jsonb(consenso), Jsonb(diverg), Jsonb(excl), Jsonb(framing),
                  Jsonb(coverage_gap(conn, story_id)), Jsonb(basis), a["_descartados_nao_literais"]))
    return "ok"


def analyze_pending(conn, limit: int = 2, force: bool = False, log=print) -> int:
    """Stories recentes com >= MIN_SOURCES fontes distintas, ainda sem análise para o conjunto atual."""
    rows = conn.execute("""SELECT id FROM story WHERE distinct_source_count >= %s
        AND last_seen_at > now() - make_interval(hours => %s) ORDER BY last_seen_at DESC""",
                        (MIN_SOURCES, RECENT_HOURS)).fetchall()
    done = 0
    with httpx.Client(timeout=600) as c:
        for r in rows:
            if done >= limit:
                break
            res = analyze_story(conn, r["id"], c, force)
            if res:
                log(f"  story {r['id']}: {res}")
                done += res == "ok"
    return done
