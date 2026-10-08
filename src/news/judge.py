"""Juiz "mesmo fato?" com LLM local (Ollama), sem API paga.

O embedding só gera candidatos; a decisão final lê título + chamada dos dois artigos.
"""
from __future__ import annotations

import json
import os
from typing import Tuple

import httpx

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = os.environ.get("NEWS_JUDGE_MODEL", "qwen2.5:14b")

PROMPT = """Você compara duas matérias de jornal e decide se elas relatam O MESMO FATO ESPECÍFICO.

Responda "mesmo_fato": true somente se as duas descrevem o mesmo acontecimento concreto \
(mesmo evento, mesma decisão, mesmo anúncio, mesmo resultado), ainda que com palavras ou ângulos diferentes.

Responda false se:
- falam do mesmo assunto geral (a mesma eleição, o mesmo político, o mesmo órgão) mas de acontecimentos diferentes;
- uma é resultado/lista/balanço geral e a outra trata de um fato ou recorte específico;
- uma é análise ou explicação e a outra é o fato em si, sobre pontos distintos.

Na dúvida, responda false.

{exemplos}MATÉRIA A ({fonte_a}):
Título: {titulo_a}
Chamada: {chamada_a}

MATÉRIA B ({fonte_b}):
Título: {titulo_b}
Chamada: {chamada_b}

Responda apenas JSON: {{"motivo": "<uma frase>", "mesmo_fato": true|false}}"""


def format_examples(examples) -> str:
    """examples: [{a:{titulo,chamada}, b:{...}, mesmo_fato: bool, motivo: str}] -> bloco few-shot."""
    if not examples:
        return ""
    out = ["EXEMPLOS DE DECISÕES CORRETAS (siga este mesmo rigor):\n"]
    for n, e in enumerate(examples, 1):
        out.append(f"Exemplo {n}:\n  A: {e['a']['titulo']} — {(e['a']['chamada'] or '')[:160]}\n"
                   f"  B: {e['b']['titulo']} — {(e['b']['chamada'] or '')[:160]}\n"
                   f"  Resposta: {json.dumps({'motivo': e['motivo'], 'mesmo_fato': e['mesmo_fato']}, ensure_ascii=False)}\n")
    return "\n".join(out) + "\nAgora a comparação real:\n\n"


def same_fact(a: dict, b: dict, client: httpx.Client = None, examples=None) -> Tuple[bool, str]:
    """a, b: dicts com fonte, titulo, chamada. Retorna (mesmo_fato, motivo)."""
    prompt = PROMPT.format(
        exemplos=format_examples(examples),
        fonte_a=a["fonte"], titulo_a=a["titulo"], chamada_a=(a["chamada"] or "(sem chamada)")[:500],
        fonte_b=b["fonte"], titulo_b=b["titulo"], chamada_b=(b["chamada"] or "(sem chamada)")[:500])
    body = {"model": MODEL, "stream": False, "format": "json", "keep_alive": "30s",
            "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "user", "content": prompt}]}
    own = client is None
    client = client or httpx.Client(timeout=120)
    try:
        r = client.post(OLLAMA_URL, json=body)
        r.raise_for_status()
        out = json.loads(r.json()["message"]["content"])
        return bool(out.get("mesmo_fato")), str(out.get("motivo", ""))
    finally:
        if own:
            client.close()
