-- Schema da Fase 0 (docs/arquitetura.md §3 e §6.1).
-- Ordem: story antes de article (FK). Tabelas de clusterização/análise
-- ficam criadas desde já para não exigir migração na Fase 1.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE source (
  id                    SERIAL PRIMARY KEY,
  name                  TEXT NOT NULL,
  homepage              TEXT NOT NULL,
  feed_url              TEXT UNIQUE NOT NULL,
  feed_type             TEXT NOT NULL DEFAULT 'rss',
  country               CHAR(2) NOT NULL DEFAULT 'BR',
  language              TEXT NOT NULL DEFAULT 'pt-BR',
  areas                 TEXT[] NOT NULL DEFAULT '{}',
  outlet_type           TEXT,
  is_agency             BOOLEAN NOT NULL DEFAULT FALSE,
  editorial_note        TEXT,
  active                BOOLEAN NOT NULL DEFAULT TRUE,
  poll_interval_minutes INT NOT NULL DEFAULT 15,
  last_ok_at            TIMESTAMPTZ,
  last_error            TEXT,
  consecutive_failures  INT NOT NULL DEFAULT 0,
  next_poll_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  etag                  TEXT,
  last_modified         TEXT,
  field_map             JSONB NOT NULL DEFAULT '{}',
  url_rules             JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE story (
  id                    BIGSERIAL PRIMARY KEY,
  centroid              VECTOR(768),
  title                 TEXT,
  areas                 TEXT[],
  first_seen_at         TIMESTAMPTZ NOT NULL,
  last_seen_at          TIMESTAMPTZ NOT NULL,
  article_count         INT NOT NULL DEFAULT 0,
  distinct_source_count INT NOT NULL DEFAULT 0,
  status                TEXT NOT NULL DEFAULT 'open'
);
CREATE INDEX ON story (status, last_seen_at DESC);

CREATE TABLE article (
  id                  BIGSERIAL PRIMARY KEY,
  source_id           INT NOT NULL REFERENCES source(id),
  url_canonical       TEXT UNIQUE NOT NULL,
  url_original        TEXT NOT NULL,
  title               TEXT NOT NULL,
  lede                TEXT,
  body                TEXT,                   -- corpo limpo de boilerplate (news.boilerplate)
  body_raw            TEXT,                   -- corpo como extraído, p/ refazer a limpeza
  auto_generated      BOOLEAN NOT NULL DEFAULT FALSE,  -- reportagem gerada por máquina (ex.: resultado por município no G1)
  body_status         TEXT NOT NULL DEFAULT 'pending', -- pending | full | partial | failed (completude do texto)
  paywall_declared    BOOLEAN NOT NULL DEFAULT FALSE,  -- editor declara paywall (JSON-LD); não implica corpo truncado
  authors             TEXT[],
  published_at        TIMESTAMPTZ,
  published_inferred  BOOLEAN NOT NULL DEFAULT FALSE,  -- §6.1 item 0.6
  fetched_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  simhash             BIGINT,
  embedding           VECTOR(768),
  entities            JSONB,
  story_id            BIGINT REFERENCES story(id),
  republication_of    BIGINT REFERENCES article(id)
);
CREATE INDEX ON article USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON article (published_at DESC);
CREATE INDEX ON article (story_id);
CREATE INDEX ON article (source_id, published_at DESC);
CREATE INDEX ON article (body_status) WHERE body_status = 'pending';

CREATE TABLE story_analysis (
  story_id      BIGINT PRIMARY KEY REFERENCES story(id) ON DELETE CASCADE,
  generated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  model         TEXT NOT NULL,
  input_hash    TEXT NOT NULL,
  consensus     JSONB,
  divergences   JSONB,
  exclusives    JSONB,
  framing       JSONB,
  coverage_gap  JSONB,
  text_basis    JSONB,            -- por artigo: analisado com 'corpo' ou só 'chamada' (§5.2)
  dropped_quotes INT NOT NULL DEFAULT 0  -- trechos que o modelo citou e não existem no texto
);

CREATE TABLE fetch_log (
  id             BIGSERIAL PRIMARY KEY,
  source_id      INT NOT NULL REFERENCES source(id),
  started_at     TIMESTAMPTZ NOT NULL,
  http_status    INT,
  items_seen     INT,
  items_new      INT,
  error          TEXT
);

-- Julgamentos "mesmo fato?" do LLM local sobre pares candidatos (Fase 1)
CREATE TABLE pair_judgement (
  article_a   BIGINT NOT NULL REFERENCES article(id) ON DELETE CASCADE,
  article_b   BIGINT NOT NULL REFERENCES article(id) ON DELETE CASCADE,
  cosine      REAL NOT NULL,
  dt_hours    REAL NOT NULL,
  same_fact   BOOLEAN NOT NULL,
  reason      TEXT,
  model       TEXT NOT NULL,
  judged_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (article_a, article_b, model)
);

-- Feedback manual na UI (agrupamento por artigo, área por story). Gabarito para melhorar juiz e classificação de área.
CREATE TABLE IF NOT EXISTS feedback (
  id          BIGSERIAL PRIMARY KEY,
  story_id    BIGINT NOT NULL,
  kind        TEXT NOT NULL,          -- grouping (article_id) | area (area avaliada) | area_missing (area que faltou)
  verdict     TEXT NOT NULL,          -- ok | no
  article_id  BIGINT,
  area        TEXT,
  story_title TEXT,
  story_article_ids BIGINT[],         -- snapshot: stories são reconstruídas, o rótulo precisa sobreviver
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS feedback_key ON feedback (story_id, kind, COALESCE(article_id, 0), COALESCE(area, ''));

-- Busca textual (Fase 3): português, sem acento; título pesa mais que chamada, que pesa mais que corpo.
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE OR REPLACE FUNCTION f_unaccent(text) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$ SELECT public.unaccent('public.unaccent', $1) $$;
ALTER TABLE article ADD COLUMN IF NOT EXISTS search_tsv tsvector GENERATED ALWAYS AS (
  setweight(to_tsvector('portuguese', f_unaccent(coalesce(title, ''))), 'A') ||
  setweight(to_tsvector('portuguese', f_unaccent(coalesce(lede, ''))), 'B') ||
  setweight(to_tsvector('portuguese', f_unaccent(coalesce(left(body, 20000), ''))), 'C')
) STORED;
CREATE INDEX IF NOT EXISTS article_search_idx ON article USING gin (search_tsv);

-- Área por conteúdo (classify.py): story.areas deixou de ser herdada da fonte; locations = siglas de UF.
ALTER TABLE story ADD COLUMN IF NOT EXISTS locations TEXT[];
ALTER TABLE story ADD COLUMN IF NOT EXISTS area_basis TEXT;  -- título classificado; se mudar, reclassifica
