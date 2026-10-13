"""Classifica cada story por ASSUNTO (e local) a partir do conteúdo, com LLM local (Ollama), sem API paga.

A área antiga era herdada da fonte (tudo do Metrópoles virava "df"); aqui ela vem do que a story diz.
"""
from __future__ import annotations

import json
from typing import List, Tuple

import httpx

from .judge import MODEL, OLLAMA_URL

AREAS = {
    "politica": "governo (inclusive de outros países), eleições, partidos, Congresso, políticos e suas declarações, decisões de governo e políticas públicas",
    "economia": "macroeconomia e mercado: preços, juros, câmbio, emprego, impostos, contas públicas, bolsa, resultado financeiro de empresas",
    "esportes": "futebol e demais esportes, campeonatos, atletas, clubes",
    "internacional": "fatos fora do Brasil, guerras, governos e eventos estrangeiros, Nobel da Paz",
    "justica_seguranca": "crimes, golpes, polícia, investigações, tribunais e decisões judiciais, segurança pública, incêndios, acidentes e desastres",
    "saude": "saúde pública, doenças, epidemias, medicina, SUS",
    "ciencia_tecnologia": "ciência, pesquisa, espaço, tecnologia, internet, empresas e produtos de tecnologia (IA, gadgets, apps, big techs), Nobel científico",
    "cultura_entretenimento": "música, cinema, TV, celebridades, artes, shows, cultura digital e nostalgia da internet",
    "cotidiano": "o que não cabe nas outras: loterias, clima, trânsito, comportamento, serviços ao consumidor (entregas, correios, bancos de varejo)",
}
UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR",
       "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"}

PROMPT = """Classifique a notícia (um fato relatado por várias fontes) por ASSUNTO e LOCAL.

ÁREAS possíveis (use só estes códigos):
{areas}

Regras:
- Escolha 1 área; escolha uma 2ª somente se o fato realmente pertence às duas (ex.: processo judicial sobre eleição = justica_seguranca + politica).
- Se um político, partido, governo ou candidato é protagonista do fato (inclusive em decisão judicial sobre eleição, ou governo estrangeiro tomando decisão), inclua "politica".
- "economia" só quando o assunto central é dinheiro em escala (preços, juros, emprego, mercado, contas públicas, resultado de empresa). \
Lançamento de produto, pedido de investigação, golpe ou cripto NÃO são economia por si só; empresa de tecnologia e seus produtos são ciencia_tecnologia.
- Incêndio, acidente e desastre SEMPRE incluem justica_seguranca (ocorrência/segurança), mesmo em universidade ou órgão de pesquisa; \
ciencia_tecnologia só se o assunto for a pesquisa em si.
- Golpe, fraude e esquema de criptomoedas: justica_seguranca (não economia), salvo cotação/mercado de cripto.
- Empresa de tecnologia (OpenAI, Amazon, Google...): ciencia_tecnologia; só some economia se o foco for bolsa, preços ou emprego em geral.
- Serviço ao consumidor, entrega, logística e parcerias de varejo com Correios/bancos: cotidiano.
- Internet como fenômeno cultural (volta do Orkut, memes, nostalgia): cultura_entretenimento.
- Nobel da Paz é internacional (não justica_seguranca); os demais Nobel são ciencia_tecnologia ou cultura conforme o prêmio.
- Se o fato acontece fora do Brasil ou envolve governo/evento estrangeiro (EUA, Oriente Médio, Europa...), inclua "internacional", \
  mesmo que o assunto principal seja outro (ex.: massacre nos EUA = internacional + justica_seguranca).
- A área é sobre o ASSUNTO da notícia, não sobre o veículo que publicou.
- "locais": sigla da UF (ex.: "DF", "SP") somente se o fato acontece ou diz respeito especificamente àquele estado/cidade \
(crime local, obra, decisão de governo estadual ou municipal). Jogo de futebol não é local, só se o assunto for a cidade. \
Notícia nacional ou internacional, mesmo publicada por jornal daquele estado, tem "locais": [].

Título: {titulo}
Outros títulos:
{outros}
Chamada: {chamada}

Responda apenas JSON: {{"areas": ["..."], "locais": []}}"""


def parse(out: dict) -> Tuple[List[str], List[str]]:
    areas = []
    for a in out.get("areas") or []:
        if a in AREAS and a not in areas:
            areas.append(a)
    locais = [u for u in (str(x).upper() for x in (out.get("locais") or [])) if u in UFS]
    return areas[:2] or ["cotidiano"], sorted(set(locais))[:2]


def classify_story(title: str, others: List[str], lede: str, client: httpx.Client) -> Tuple[List[str], List[str]]:
    prompt = PROMPT.format(
        areas="\n".join(f"- {k}: {v}" for k, v in AREAS.items()), titulo=title,
        outros="\n".join(f"- {t}" for t in others[:6]) or "(nenhum)", chamada=(lede or "(sem chamada)")[:400])
    body = {"model": MODEL, "stream": False, "format": "json", "keep_alive": "30s",
            "options": {"temperature": 0, "num_ctx": 4096},
            "messages": [{"role": "user", "content": prompt}]}
    r = client.post(OLLAMA_URL, json=body)
    r.raise_for_status()
    return parse(json.loads(r.json()["message"]["content"]))


def classify_pending(conn, limit: int = 100000, force: bool = False, log=print) -> int:
    """Classifica stories sem área nova ou cujo título mudou desde a última classificação."""
    rows = conn.execute("""SELECT id, title FROM story
                           WHERE title IS NOT NULL AND (%s OR area_basis IS DISTINCT FROM title)
                           ORDER BY last_seen_at DESC LIMIT %s""", (force, limit)).fetchall()
    done = 0
    with httpx.Client(timeout=300) as c:
        for r in rows:
            arts = conn.execute("""SELECT title, lede FROM article WHERE story_id=%s AND republication_of IS NULL
                                   ORDER BY published_at""", (r["id"],)).fetchall()
            lede = next((a["lede"] for a in arts if a["lede"]), "")
            try:
                areas, locais = classify_story(r["title"], [a["title"] for a in arts if a["title"] != r["title"]], lede, c)
            except httpx.HTTPError as exc:
                log(f"  falha na story {r['id']}: {type(exc).__name__}")
                break
            conn.execute("UPDATE story SET areas=%s, locations=%s, area_basis=%s WHERE id=%s",
                         (areas, locais, r["title"], r["id"]))
            done += 1
            if done % 20 == 0:
                log(f"  classificadas {done}/{len(rows)}")
    return done
