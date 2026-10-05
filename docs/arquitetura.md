# Agregador de Notícias Multiperspectiva — Documento de Arquitetura

**Autor:** Samuel · **Data:** 09/09/2026 · **Status:** concepção

---

## 1. Objetivo e escopo

Sistema que coleta notícias de múltiplas fontes e áreas, **agrupa as matérias que tratam do mesmo fato** e apresenta as versões lado a lado, evidenciando no que as fontes concordam, no que divergem e o que cada uma escolheu contar.

**Escopo definido:**

| Dimensão | Decisão |
|---|---|
| Público | Ferramenta pessoal (usuário único, sem contas nem multi-tenancy) |
| Entrega | Aplicação web completa (backend + frontend + banco), self-hosted |
| Camadas de perspectiva | Clusterização · curadoria de fontes · resumo contrastivo por LLM · análise de enquadramento |

**Não-objetivos (por ora):** app mobile, notificações push, contas de usuário, monetização, redistribuição pública do conteúdo coletado.

---

## 2. Arquitetura em pipeline

```
[1] Coleta          → agendador dispara um worker por fonte (RSS/API)
      ↓
[2] Extração        → texto limpo, URL canônica, metadados, dedup exato
      ↓
[3] Clusterização   → embedding + vizinhos na janela ativa → story
      ↓                (inclui: detecção de republicação de agência)
[4] Enriquecimento  → LLM analisa a story completa → análise contrastiva
      ↓                (só para stories que passam do limiar de relevância)
[5] Apresentação    → feed de stories por área + visão comparativa
```

Cada estágio é um job independente, idempotente, que lê e escreve no Postgres. Se o estágio 4 cair, o 1–3 continuam rodando e o backlog é processado depois. **Não encadeie os estágios em memória** — a fila é o banco.

---

## 3. Modelo de dados

Postgres com a extensão `pgvector`. Um banco só, sem serviço de busca vetorial separado.

```sql
CREATE EXTENSION IF NOT EXISTS vector;

-- ─────────────────────────────────────────────────────────────
-- Fontes: cadastro curado manualmente
-- ─────────────────────────────────────────────────────────────
CREATE TABLE source (
  id                    SERIAL PRIMARY KEY,
  name                  TEXT NOT NULL,
  homepage              TEXT NOT NULL,
  feed_url              TEXT UNIQUE NOT NULL,
  feed_type             TEXT NOT NULL DEFAULT 'rss',   -- rss | atom | api | scrape
  country               CHAR(2) NOT NULL DEFAULT 'BR',
  language              TEXT NOT NULL DEFAULT 'pt-BR',
  areas                 TEXT[] NOT NULL DEFAULT '{}',  -- politica, economia, tecnologia, ...
  outlet_type           TEXT,        -- agencia | jornal | revista | independente | oficial
  is_agency             BOOLEAN NOT NULL DEFAULT FALSE, -- produz conteúdo republicado por terceiros
  editorial_note        TEXT,        -- anotação sua sobre a linha editorial (ver §5.4)
  active                BOOLEAN NOT NULL DEFAULT TRUE,
  poll_interval_minutes INT NOT NULL DEFAULT 15,
  last_ok_at            TIMESTAMPTZ,
  last_error            TEXT,
  consecutive_failures  INT NOT NULL DEFAULT 0
);

-- ─────────────────────────────────────────────────────────────
-- Artigos: uma matéria de uma fonte
-- ─────────────────────────────────────────────────────────────
CREATE TABLE article (
  id                  BIGSERIAL PRIMARY KEY,
  source_id           INT NOT NULL REFERENCES source(id),
  url_canonical       TEXT UNIQUE NOT NULL,   -- sem utm_*, sem #, host normalizado
  url_original        TEXT NOT NULL,
  title               TEXT NOT NULL,
  lede                TEXT,                   -- primeiros ~2 parágrafos
  body                TEXT,
  body_status         TEXT NOT NULL,          -- full | partial | paywalled | failed
  authors             TEXT[],
  published_at        TIMESTAMPTZ,
  fetched_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  simhash             BIGINT,                 -- detecção de republicação (§5.3)
  embedding           VECTOR(768),
  entities            JSONB,                  -- {pessoas:[], orgs:[], locais:[]}
  story_id            BIGINT REFERENCES story(id),
  republication_of    BIGINT REFERENCES article(id)  -- NULL = texto próprio
);

CREATE INDEX ON article USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON article (published_at DESC);
CREATE INDEX ON article (story_id);
CREATE INDEX ON article (source_id, published_at DESC);

-- ─────────────────────────────────────────────────────────────
-- Story: o fato, coberto por N artigos de M fontes
-- ─────────────────────────────────────────────────────────────
CREATE TABLE story (
  id                    BIGSERIAL PRIMARY KEY,
  centroid              VECTOR(768),
  title                 TEXT,   -- título do artigo mais central
  areas                 TEXT[],
  first_seen_at         TIMESTAMPTZ NOT NULL,
  last_seen_at          TIMESTAMPTZ NOT NULL,
  article_count         INT NOT NULL DEFAULT 0,
  distinct_source_count INT NOT NULL DEFAULT 0,  -- exclui republicações (§5.3)
  status                TEXT NOT NULL DEFAULT 'open'  -- open | closed
);

CREATE INDEX ON story (status, last_seen_at DESC);

-- ─────────────────────────────────────────────────────────────
-- Análise gerada por LLM (uma por story, regerada sob mudança)
-- ─────────────────────────────────────────────────────────────
CREATE TABLE story_analysis (
  story_id      BIGINT PRIMARY KEY REFERENCES story(id) ON DELETE CASCADE,
  generated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  model         TEXT NOT NULL,
  input_hash    TEXT NOT NULL,   -- hash dos article.id incluídos; evita regerar à toa
  consensus     JSONB,   -- [{fato, fontes:[source_id]}]
  divergences   JSONB,   -- [{tema, posicoes:[{source_id, resumo}]}]
  exclusives    JSONB,   -- [{afirmacao, source_id}]
  framing       JSONB,   -- [{source_id, lexico:[], vozes_citadas:[], omissoes:[]}]
  coverage_gap  JSONB    -- [source_id] ativas na área que não cobriram (§5.4)
);

-- ─────────────────────────────────────────────────────────────
-- Observabilidade da coleta
-- ─────────────────────────────────────────────────────────────
CREATE TABLE fetch_log (
  id             BIGSERIAL PRIMARY KEY,
  source_id      INT NOT NULL REFERENCES source(id),
  started_at     TIMESTAMPTZ NOT NULL,
  http_status    INT,
  items_seen     INT,
  items_new      INT,
  error          TEXT
);
```

**Nota sobre a ordem de criação:** `article.story_id` referencia `story`, então crie `story` antes de `article` ou adicione a FK depois com `ALTER TABLE`.

---

## 4. Stack

| Camada | Escolha | Justificativa |
|---|---|---|
| Linguagem | Python 3.12 | Ecossistema de NLP e parsing |
| API | FastAPI | Async encaixa na coleta concorrente de centenas de feeds |
| Banco | Postgres 16 + pgvector | Relacional e vetorial no mesmo lugar; evita sincronizar dois stores |
| Coleta | `httpx` (async) + `feedparser` | Padrão consolidado |
| Extração | **`trafilatura`** | Melhor extrator de corpo de artigo em Python — bem acima de readability |
| Embeddings | `sentence-transformers`, modelo multilíngue (`multilingual-e5-base` ou similar) | Roda local, custo zero por artigo, sem dependência de API |
| NER | `spaCy` (`pt_core_news_lg`) | Entidades como sinal auxiliar de clusterização |
| Agendamento | APScheduler (início) → Celery + Redis (se crescer) | Não adicione broker antes de precisar |
| Frontend | HTMX + Jinja2, ou Next.js | O app é 90% leitura; HTMX economiza semanas de trabalho |
| Deploy | Docker Compose em VPS | Um Hetzner CX22/CX32 dá conta com folga |

---

## 5. Decisões e algoritmos por estágio

### 5.1 Coleta

- RSS/Atom é a via principal.
- **Ressalva sobre Google News RSS:** o endpoint `news.google.com/rss/search?q=...` é uma via tentadora para capturar fontes fora do cadastro, mas o `robots.txt` do Google **desautoriza** a busca automatizada nesse caminho (confirmado em 09/09/2026). Se o princípio do projeto é respeitar `robots.txt`, essa via está fora — ou entra como decisão consciente e assumida, não por descuido. A alternativa limpa é ampliar o cadastro manual de feeds.
- Polling condicional: envie `If-Modified-Since` e `ETag`. Boa parte dos feeds responde 304 e você economiza banda e processamento.
- Respeite `robots.txt` e mantenha um `User-Agent` identificável com forma de contato.
- **Circuit breaker por fonte:** após N falhas consecutivas, aumente o intervalo progressivamente e sinalize no painel. Feed morto silenciosamente é a falha operacional mais comum nesse tipo de sistema.

### 5.2 Extração

1. Baixa o HTML do link do feed.
2. `trafilatura.extract()` para corpo, `trafilatura.metadata` para autor e data.
3. Normaliza a URL canônica: remove `utm_*`, `gclid`, fragmentos, força https, resolve redirect de encurtador — **e aplica as regras específicas da fonte** (`source.url_rules`: parâmetros de tracking próprios, mapeamento de host, caminhos a excluir). Ver §6.1.
4. Classifica `body_status`. Paywall se detecta por corpo muito curto em relação à média histórica da fonte — calibre por fonte, não globalmente.

**Assuma texto parcial desde o início.** Boa parte das fontes dará apenas título + lede. Título + lede é suficiente para clusterizar bem; é insuficiente para análise de enquadramento profunda — e o sistema precisa degradar com elegância nesse caso, sinalizando o que foi analisado com texto completo e o que não foi.

### 5.3 Clusterização

Algoritmo incremental do tipo *leader clustering*, restrito a uma janela temporal:

```python
JANELA_HORAS = 72
LIMIAR_SIM   = 0.82   # calibrar (ver abaixo)

def atribuir_story(artigo):
    candidatas = buscar_stories_ativas(
        embedding=artigo.embedding,
        desde=now() - timedelta(hours=JANELA_HORAS),
        top_k=10,
    )
    for story in candidatas:
        sim = cosseno(artigo.embedding, story.centroid)
        if sim < LIMIAR_SIM:
            continue
        # sinal auxiliar: entidades em comum evitam agrupar
        # "notícia sobre inflação" com outra "notícia sobre inflação"
        if jaccard(artigo.entities, story.entities) < 0.20:
            continue
        return anexar(story, artigo)   # atualiza centróide incrementalmente
    return criar_story(artigo)
```

Pontos que importam:

- **A janela não é opcional.** Sem ela o custo de comparação cresce sem limite e você agrupa a notícia de hoje com a de dois anos atrás.
- **Nada de K-means.** Você não sabe o *k* e o processo é incremental por natureza.
- **Calibração do limiar:** monte à mão um conjunto de referência com ~50 notícias corretamente agrupadas e meça precisão/recall variando o limiar. Sem isso você fica ajustando número no escuro — e essa é a diferença entre o produto funcionar e não funcionar.
- **Stories fecham:** sem artigo novo por 72h, `status = 'closed'` e sai da janela de comparação.

**Detecção de republicação de agência — crítico.** Reuters, AP, AFP e Estadão Conteúdo escrevem um texto que dezenas de veículos republicam. Sem tratar isso, a story mostra "30 fontes cobriram" quando existe **um texto só** — o sistema mente exatamente naquilo que promete entregar.

Tratamento: dentro de cada story, calcule SimHash do corpo e agrupe artigos com distância de Hamming muito baixa (quase-idênticos). O mais antigo vira o canônico; os demais recebem `republication_of` e **não contam** em `distinct_source_count`. Na interface, aparecem como "republicado por: X, Y, Z".

### 5.4 Perspectiva: por que não rotular viés

Classificar fonte como "esquerda/centro/direita" tem base auditada nos EUA (AllSides, Media Bias/Fact Check). **No Brasil não existe classificação equivalente consolidada.** Rotular manualmente significa transformar a sua própria opinião em dado estruturado — o que reproduz, dentro do sistema, exatamente a bolha que ele deveria combater.

**Decisão: exibir diferenças observáveis em vez de atribuir rótulos.** É verificável, é mais honesto e é mais interessante de ler:

| Sinal | O que mostra | Como obter |
|---|---|---|
| **Assimetria de cobertura** | Quais fontes cobriram e quais ignoraram | Comparar fontes da área com as presentes na story. É o sinal mais revelador de todos e não custa nada |
| **Escolha lexical** | "manifestantes" vs. "vândalos"; "operação" vs. "invasão" | LLM comparando os textos da story |
| **Vozes citadas** | Quem cada matéria escolhe como fonte autorizada | NER + LLM sobre trechos citados |
| **Omissões** | Fatos presentes em algumas versões e ausentes em outras | LLM, cruzando `consensus` × cada artigo |

O campo `source.editorial_note` fica como anotação sua em texto livre — contexto para leitura, não rótulo que alimenta ranking ou filtro.

### 5.5 Enriquecimento por LLM

- **Só rode em story que vale:** `distinct_source_count >= 3` e atualizada nas últimas 24h.
- **Cache por `input_hash`** (hash dos IDs de artigo incluídos). Entrou fonte nova relevante, regera; não entrou, não gasta.
- Saída em JSON estruturado, validada por schema, gravada em `story_analysis`.
- Modelo econômico dá conta da maior parte. Reserve modelo maior para stories com muitas fontes ou muita divergência.
- **Instrua o modelo a citar a fonte de cada afirmação.** Análise contrastiva sem rastreabilidade é opinião gerada, não comparação.

---

## 6. Fontes iniciais

Feeds **verificados como ativos em 09/09/2026**:

| Fonte | Feed | Áreas | Tipo |
|---|---|---|---|
| Agência Brasil (EBC) | `https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml` | geral | oficial |
| Poder360 | `https://www.poder360.com.br/feed/` | política, economia | jornal |
| Metrópoles | `https://www.metropoles.com/feed` | geral, DF | jornal |
| Nexo Jornal | `https://www.nexojornal.com.br/rss.xml` | análise, contexto | jornal |
| CartaCapital | `https://www.cartacapital.com.br/feed/` | política | revista |
| Gazeta do Povo (República) | `https://www.gazetadopovo.com.br/feed/rss/republica.xml` | política | jornal |
| Revista Oeste | `https://revistaoeste.com/feed/` | política | revista |
| Brasil de Fato | `https://www.brasildefato.com.br/feed/` | política, movimentos | independente |
| Intercept Brasil | `https://www.intercept.com.br/feed/` | investigativo | independente |
| Agência Pública | `https://apublica.org/feed/` | investigativo | independente |
| InfoMoney | `https://www.infomoney.com.br/feed/` | economia, mercado | especializada |
| Tecnoblog | `https://tecnoblog.net/feed/` | tecnologia | especializada |
| Olhar Digital | `https://olhardigital.com.br/feed/` | tecnologia, ciência | especializada |
| G1 | `https://g1.globo.com/rss/g1/` | geral | jornal |
| Folha de S.Paulo | `https://feeds.folha.uol.com.br/emcimadahora/rss091.xml` | geral | jornal |
| BBC News Brasil | `https://feeds.bbci.co.uk/portuguese/rss.xml` | internacional, geral | jornal |

**G1 e Folha:** prefira cadastrar os **feeds por editoria** (G1: `/rss/g1/politica/`, `/rss/g1/economia/`; Folha: `/poder/rss091.xml`, `/mercado/rss091.xml`, `/cotidiano/rss091.xml`) em vez do feed geral. O motivo está em §6.1.

### 6.1 Lições da inspeção dos feeds (G1, Folha e BBC — 09/09/2026)

Os três feeds foram inspecionados manualmente e revelaram **perfis incompatíveis entre si**. Três fontes bastaram para invalidar a ideia de um extrator único: cada uma quebra uma suposição diferente.

| | G1 | Folha | BBC Brasil |
|---|---|---|---|
| `<description>` | Quase o corpo inteiro | Chamada + "Leia mais" | Chamada curta |
| Buscar a página | Opcional | **Obrigatória** | **Obrigatória** |
| Risco de paywall | Baixo | **Alto** | Baixo |
| Fuso no `pubDate` | `-0000` | `-0300` | `GMT` |
| `guid` é a URL? | **Sim** (`isPermaLink="true"`) | — | **Não** (`isPermaLink="false"`, com `#0`) |
| Tracking na URL | Não | Não | **Sim** (`?at_medium=RSS&at_campaign=rss`) |
| Intervalo de coleta | — | — | Declara `<ttl>15</ttl>` |
| Lixo na chamada | `<img>` + boilerplate | Links `<a>` | — |

Consequências de projeto:

**0. Normalize toda data para UTC na ingestão.** Os três feeds declaram fusos diferentes no mesmo dia (`-0000`, `-0300`, `GMT`). `feedparser` pode devolver struct de tempo ingênuo (sem fuso) dependendo do campo lido — e a janela de 72h da clusterização depende inteiramente disso. Um erro de 3h aqui não quebra nada de forma visível; só degrada silenciosamente o agrupamento. Parse com fuso, converta para UTC, grave em `TIMESTAMPTZ`.

**0.1. A Folha confirma a premissa de texto parcial.** Chamada curta + paywall significa que uma das maiores fontes do país entra no sistema majoritariamente como `body_status = 'partial'` ou `'paywalled'`. Isso não é caso de exceção — é o caso comum, e reforça §5.2: clusterização precisa funcionar bem só com título + chamada.

**0.2. Limpe o HTML da chamada.** A Folha embute links `<a>` no meio do texto; o G1 embute `<img>`. Nenhum dos dois deve ir cru para o embedding — a tokenização de marcação suja o vetor. Strip de tags antes de embutir, sempre.

**0.3. `guid` NÃO serve como URL canônica de forma genérica.** O G1 declara `isPermaLink="true"` e o guid é a URL limpa. A BBC declara `isPermaLink="false"` e o guid é `.../c52e0n4kprw4t#0` — com fragmento. Usar guid cegamente como chave produziria duplicatas na BBC e funcionaria no G1, ou seja: **um bug que passa nos primeiros testes e aparece depois**. Respeite o atributo `isPermaLink`; quando for `false`, derive a canônica do `<link>`.

**0.4. A BBC confirma a necessidade de limpar tracking.** Os links vêm com `?at_medium=RSS&at_campaign=rss`. Sem normalização, a mesma matéria acessada por caminhos diferentes vira dois registros.

**0.5. A BBC mistura dois hosts.** No mesmo feed aparecem `www.bbc.co.uk/portuguese/...` e `www.bbc.com/portuguese/...`. São o mesmo conteúdo. A canonicalização precisa de uma regra de host por fonte (mapear `bbc.co.uk` → `bbc.com`), senão a dedup por URL falha silenciosamente.

**0.6. `pubDate` pode não existir.** O primeiro item da BBC (uma página `/live/`) não traz `pubDate`. Trate como opcional: caia para `fetched_at` e registre que a data é inferida — a janela de 72h depende dela.

**0.7. Respeite `<ttl>` quando o feed declarar.** A BBC anuncia `<ttl>15</ttl>` — 15 minutos. Use isso para popular `poll_interval_minutes` em vez do padrão fixo. Educado com a fonte e sem custo.

**0.8. Considere filtrar páginas `/live/`.** A BBC publica liveblogs no feed. São documentos que mudam continuamente, sem corpo estável e sem data — veneno para clusterização, que assume conteúdo imutável depois de coletado. Sugestão: marcar por padrão de URL e excluir da clusterização, ou tratar como tipo próprio.

Sobre o G1 especificamente, três observações:

**1. `<category>` é inútil como classificador de área.** O feed geral traz `<category>G1</category>` em todo item — o nome do veículo, não a editoria. Duas saídas, e a segunda é melhor:

- Derivar a área do caminho da URL (`/am/amazonas/noticia/...` → regional/AM), o que exige um parser por veículo e quebra quando o site muda de estrutura.
- **Cadastrar os feeds por editoria** (`/rss/g1/politica/`, `/rss/g1/economia/`) e herdar `areas` do `source`. Mais entradas na tabela `source`, zero heurística frágil. É o caminho recomendado — e vale como regra geral para qualquer veículo que ofereça feeds segmentados.

**2. O `<description>` traz quase o corpo inteiro em CDATA** — não só a chamada. Tentador pular a busca da página do artigo, mas **não pule**: o texto vem com `<img>` embutido, sem separação de parágrafos e contaminado por boilerplate no meio da matéria ("Participe do canal do g1 no WhatsApp", resíduos de plugin). Serve muito bem como *fallback* quando o `fetch` da página falha ou bate em paywall; para corpo limpo, `trafilatura` na página continua sendo o caminho.

**3. Campos variam entre feeds — é preciso mapeamento por fonte.** O G1 usa `<atom:subtitle>` para a chamada, `<guid isPermaLink="true">` com a URL canônica e `<media:content>` para imagem. A BBC usa `<description>` para a chamada, `<guid isPermaLink="false">` (inútil como URL) e `<media:thumbnail>`. Outros usam `<summary>`, `<content:encoded>`, `<enclosure>`. Não escreva um extrator único cheio de `if`: adicione uma coluna de mapeamento na tabela `source` e resolva por configuração.

```sql
ALTER TABLE source ADD COLUMN field_map  JSONB NOT NULL DEFAULT '{}';
ALTER TABLE source ADD COLUMN url_rules  JSONB NOT NULL DEFAULT '{}';

-- G1
-- field_map: {"lede":"atom_subtitle", "canonical":"guid", "body_fallback":"description"}
-- url_rules: {}

-- BBC Brasil
-- field_map: {"lede":"description", "canonical":"link", "image":"media_thumbnail"}
-- url_rules: {"host_map":{"bbc.co.uk":"bbc.com"},
--             "strip_params":["at_medium","at_campaign"],
--             "exclude_path":["/live/"]}
```

Isso é o tipo de decisão barata na Fase 0 e cara na Fase 2.

### 6.2 Situação do cadastro

Todos os 16 feeds da tabela acima estão **verificados como ativos em 09/09/2026** — os treze primeiros por requisição automatizada, e G1, Folha e BBC por inspeção visual no navegador.

**Confirmadamente quebrados:** `brasildefato.com.br/rss2.xml` (404 — use `/feed/`) e `www12.senado.leg.br/noticias/rss/ultimasnoticias` (404).

**Lacunas a preencher:** Estadão, O Globo, Valor, CNN Brasil, Reuters/AP em português, veículos regionais fora do eixo Rio–SP–DF. A cobertura regional é onde a assimetria de cobertura fica mais visível, e é justamente onde o cadastro costuma ser mais fraco.

---

## 7. Roadmap

### Fase 0 — Coleta funcionando (~1 semana)
Cadastro de fontes com `field_map` e `url_rules`, worker RSS, extração com trafilatura, normalização de data para UTC, Postgres, página listando artigos por fonte e por área.
**Critério de pronto:** as 16 fontes cadastradas coletando de forma estável por 72h sem intervenção, com zero duplicata de URL. *Já é útil sozinho.*

### Fase 1 — Clusterização (~2 semanas)
pgvector, geração de embeddings, leader clustering com janela, conjunto de referência de ~50 notícias, calibração do limiar.
**Critério de pronto:** precisão ≥ 0,85 no conjunto de referência.

### Fase 2 — Dedup de agência + análise contrastiva
SimHash e `republication_of`; integração com LLM gerando `story_analysis`; visão comparativa lado a lado.
**Critério de pronto:** `distinct_source_count` reflete texto original, não republicação.

### Fase 3 — Enquadramento e refino de UI
Assimetria de cobertura, escolha lexical, vozes citadas, omissões. Feed por área, busca, arquivo histórico.

---

## 8. Riscos e questões em aberto

| Risco | Impacto | Mitigação |
|---|---|---|
| **Qualidade da clusterização em português** com modelos multilíngues abertos | Alto — é a fundação de tudo | Testar **antes** de construir o resto em volta. Suposição a validar, não premissa |
| Republicação de agência inflando diversidade | Alto — mina a proposta central | SimHash na Fase 2, não depois |
| Paywall limitando o corpo do texto | Médio | Título + lede sustentam a clusterização; enquadramento degrada de forma sinalizada |
| Feeds mudando de formato ou morrendo | Médio | Circuit breaker + painel de saúde das fontes |
| Volume e custo (≈10k artigos/dia com 200 fontes) | Médio | Embeddings locais; LLM só em stories acima do limiar |
| Direitos autorais sobre o texto coletado | Baixo no uso pessoal | Não redistribuir corpo integral; se um dia abrir ao público, exibir apenas trecho + link |

**Ponto de incerteza declarado:** não tenho como afirmar daqui a qualidade real do agrupamento semântico em português com os modelos multilíngues abertos atuais. Meu palpite é que funciona bem para notícias — linguagem padronizada, entidades explícitas — mas isso é um palpite. É o primeiro experimento a rodar, e o resultado dele pode mudar a escolha do modelo de embeddings (eventualmente para uma API paga) antes de qualquer outra decisão de arquitetura.
