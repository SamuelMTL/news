"""Julga todos os pares candidatos pendentes (modelo: NEWS_JUDGE_MODEL, padrão qwen2.5:14b)."""
from news.db import connect
from news.pairs import judge_candidates

print(judge_candidates(connect(), limit=100000, log=lambda m: print(m, flush=True)), "pares julgados")
