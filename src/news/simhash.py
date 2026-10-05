"""SimHash de 64 bits do corpo do artigo, para detectar republicação de agência (§5.3)."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Optional

MIN_CHARS = 300   # abaixo disso o hash é instável demais para decidir republicação
SHINGLE = 3       # palavras por shingle


def _words(text: str) -> list:
    folded = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]{2,}", folded)


def simhash(text: str) -> Optional[int]:
    """Retorna o hash como inteiro SEM sinal de 64 bits, ou None se o texto for curto demais."""
    words = _words(text or "")
    if len(" ".join(words)) < MIN_CHARS:
        return None
    acc = [0] * 64
    for i in range(len(words) - SHINGLE + 1):
        h = int.from_bytes(hashlib.blake2b(" ".join(words[i:i + SHINGLE]).encode(), digest_size=8).digest(), "big")
        for b in range(64):
            acc[b] += 1 if (h >> b) & 1 else -1
    return sum(1 << b for b in range(64) if acc[b] > 0)


def to_signed(h: int) -> int:
    """BIGINT do Postgres é com sinal."""
    return h - (1 << 64) if h >= (1 << 63) else h


def to_unsigned(h: int) -> int:
    return h + (1 << 64) if h < 0 else h


def hamming(a: int, b: int) -> int:
    return bin(to_unsigned(a) ^ to_unsigned(b)).count("1")


def backfill(conn, limit: int = 100000) -> int:
    rows = conn.execute("""SELECT id, body FROM article WHERE simhash IS NULL AND body IS NOT NULL
                           AND body_status IN ('full','partial') LIMIT %s""", (limit,)).fetchall()
    n = 0
    for r in rows:
        h = simhash(r["body"])
        if h is not None:
            conn.execute("UPDATE article SET simhash=%s WHERE id=%s", (to_signed(h), r["id"]))
            n += 1
    return n


MAX_HAMMING = 12   # pares sem relação ficam em ~28-35; o mais próximo não-cópia medido foi 7 (lista de nomes)
MIN_RATIO = 0.80   # confirmação por comparação direta: SimHash sozinho erra com textos de vocabulário comum


def text_ratio(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def find_republications(items):
    """items: dicts com id, source_id, published_at, simhash, body (de UMA story).

    Retorna {id_republicação: id_original}. O original é o mais antigo; cadeias resolvem para a raiz.
    Só compara fontes diferentes. Artigo sem simhash (sem corpo) nunca é marcado: conservador.
    """
    root = {}
    ordered = sorted((i for i in items if i["simhash"] is not None), key=lambda i: (i["published_at"], i["id"]))
    for n, b in enumerate(ordered):
        for a in ordered[:n]:
            if a["source_id"] == b["source_id"] or a["id"] in root:
                continue  # compara só com originais (raízes)
            if hamming(a["simhash"], b["simhash"]) <= MAX_HAMMING and text_ratio(a["body"], b["body"]) >= MIN_RATIO:
                root[b["id"]] = a["id"]
                break
    return root
