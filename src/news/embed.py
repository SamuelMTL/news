"""Embeddings de título + lede (§4, §5.3). Roda local, sem API.

multilingual-e5 exige prefixo: "passage: " para o texto indexado.
"""
from __future__ import annotations

from typing import List, Sequence

MODEL_NAME = "intfloat/multilingual-e5-base"  # 768 dims = VECTOR(768)
BATCH = 32
_model = None


def article_text(title: str, lede: str) -> str:
    """Título + chamada, sem corpo: funciona mesmo para fonte com paywall (§5.2)."""
    lede = (lede or "").strip()
    return f"passage: {title.strip()}. {lede}" if lede else f"passage: {title.strip()}"


def to_pgvector(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def encode(texts: List[str]):
    return _get_model().encode(texts, batch_size=BATCH, normalize_embeddings=True,
                               show_progress_bar=False)


def embed_pending(conn, limit: int = 1000) -> int:
    rows = conn.execute(
        "SELECT id, title, lede FROM article WHERE embedding IS NULL AND NOT auto_generated "
        "ORDER BY published_at DESC LIMIT %s", (limit,)).fetchall()
    for i in range(0, len(rows), BATCH):
        chunk = rows[i:i + BATCH]
        vecs = encode([article_text(r["title"], r["lede"]) for r in chunk])
        for r, v in zip(chunk, vecs):
            conn.execute("UPDATE article SET embedding=%s::vector WHERE id=%s",
                         (to_pgvector(v), r["id"]))
    return len(rows)
