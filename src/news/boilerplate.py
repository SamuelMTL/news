"""Remove texto que não é da matéria (promoção, assinatura, resíduo de template) do corpo extraído.

Regras por fonte, ancoradas em linhas inteiras e derivadas do que se repete nos textos coletados.
Conservador de propósito: o original fica em article.body_raw e a limpeza pode ser refeita.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

# drop: linhas inteiras removidas onde aparecerem | cut: remove da primeira linha que casar até o fim
# head_block: linha de cabeçalho + as linhas de marcador ("•", "-") que a seguem
MAX_TAIL_LINES, MAX_TAIL_CHARS = 8, 800  # "cut" só vale para cauda curta; mais que isso é conteúdo

RULES: Dict[str, dict] = {
    "Revista Oeste": {
        "head_block": r"Confira o resumo que a OESTE\.IA",
        "drop": [r"Receba nossas atualizações", r"\+ Leia mais .*"],
    },
    "Gazeta do Povo (República)": {"drop": [r"Ouça este conteúdo"]},
    "InfoMoney": {"drop": [r"Publicidade"]},
    "BBC News Brasil": {"drop": [r"Acompanhe a apuração para presidente e governador.*", r"- (Author|Role),.*"]},
    "CartaCapital": {
        "drop": [r"Esporte"],
        "cut": [r"Se você valoriza o jornalismo crítico.*", r"Se o bom jornalismo também importa.*",
                r"Assine ou contribua com o quanto puder\."],
    },
    "G1": {
        "drop": [r"Esta reportagem foi (gerada|produzida) (automaticamente|de modo automatizado).*"],
        "cut": [r"LEIA TAMBÉM:?"],
    },
    "Olhar Digital": {
        "drop": [r"Aviso: este artigo contém um ou mais links gerados a partir de um programa de afiliados.*",
                 r"Cancele quando quiser",
                 r".{0,80} é (jornalista|redator|redatora|editor|editora)\b.{0,160}Olhar Digital.*"],
    },
    "Tecnoblog": {"drop": [r"\{%.*%\}", r"\{\{.*\}\}", r"Aviso de ética: ao clicar em um link de afiliado.*"]},
    "Agência Pública": {"drop": [r"Investigamos o que importa para os brasileiros além do que passa na campanha eleitoral.*"]},
}


def clean_body(source_name: str, body: Optional[str]) -> Optional[str]:
    if not body:
        return body
    rule = RULES.get(source_name)
    if not rule:
        return body
    lines: List[str] = [ln for ln in re.split(r"\n+", body) if ln.strip()]

    for pat in rule.get("cut", []):
        for i, ln in enumerate(lines):
            if re.fullmatch(pat, ln.strip()):
                tail = lines[i:]
                if len(tail) <= MAX_TAIL_LINES and sum(len(t) for t in tail) <= MAX_TAIL_CHARS:
                    lines = lines[:i]   # cauda curta de promoção/assinatura: corta
                else:
                    del lines[i]        # marcador no meio da matéria: tira só a linha, preserva o conteúdo
                break
    if "head_block" in rule:
        i = next((n for n, ln in enumerate(lines) if re.match(rule["head_block"], ln.strip())), None)
        if i is not None:
            j = i + 1
            while j < len(lines) and lines[j].lstrip().startswith(("•", "-", "–")):
                j += 1
            lines = lines[:i] + lines[j:]
    drops = [re.compile(p) for p in rule.get("drop", [])]
    lines = [ln for ln in lines if not any(d.fullmatch(ln.strip()) for d in drops)]
    return "\n".join(lines)


# Aviso que o G1 publica nas reportagens geradas a partir de dados do TSE.
AUTO_GENERATED_PATTERN = r"Esta reportagem foi (gerada|produzida) (automaticamente|de modo automatizado)"
AUTO_RE = re.compile(AUTO_GENERATED_PATTERN)


def is_auto_generated(raw_body: Optional[str]) -> bool:
    """Detecta pelo aviso no texto ORIGINAL (antes da limpeza, que remove o aviso)."""
    return bool(raw_body and AUTO_RE.search(raw_body))
