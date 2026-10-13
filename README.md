# news — agregador de notícias multiperspectiva

Arquitetura completa em [`docs/arquitetura.md`](docs/arquitetura.md). Estado atual: **Fase 0** (coleta).

```bash
docker compose up -d db            # Postgres 16 + pgvector (aplica db/schema.sql na 1ª subida)
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/news seed                # cadastra as fontes de sources.yaml
.venv/bin/news collect             # um ciclo de coleta
.venv/bin/news extract             # baixa o corpo dos artigos pendentes
.venv/bin/news stats               # saúde por fonte
.venv/bin/news run                 # loop coleta + extração
.venv/bin/pytest
```

`news run` só coleta/extrai/embeda (leve). O LLM roda em lote: `ollama serve` (ou `brew services start ollama`), depois `news judge` (que já agrupa e classifica as áreas das stories novas) e `news analyze`, e `brew services stop ollama` ao terminar. `news run --with-llm` mantém o juiz no loop (usa ~10 GB de RAM).

`DATABASE_URL` sobrescreve a conexão padrão (`postgresql://news:news@localhost:5432/news`).

## Juiz de "mesmo fato" (local, sem API)

O embedding só gera candidatos (cosseno ≥ 0,90 e ≤ 6h entre publicações); a decisão final usa um
LLM local via Ollama (`brew install ollama && ollama pull qwen2.5:7b`). Avaliação em
`scripts/eval_judge.py` contra `data/reference_pairs_rotulado.csv`.

## Análise contrastiva (Fase 2)

`news analyze` gera, por story, consenso / divergências / exclusivas / enquadramento com o mesmo LLM local
(`news show <id>` imprime). Garantias: trechos de léxico e vozes são verificados contra o texto; exclusivas
que já constam na outra matéria e divergências com os mesmos números são descartadas por programa; omissões
são derivadas das exclusivas; fontes com paywall declarado são sinalizadas (texto pode estar truncado).

## Interface web

`news web` sobe em http://127.0.0.1:8000: busca textual (`/busca`, português sem acento, aceita "frase" e -termo), stories com comparação lado a lado (`/story/<id>`), artigos por fonte e
área (`/artigos`) e saúde das fontes (`/fontes`). Somente leitura; só escuta em localhost.
