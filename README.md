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

`DATABASE_URL` sobrescreve a conexão padrão (`postgresql://news:news@localhost:5432/news`).
