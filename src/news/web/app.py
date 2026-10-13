"""Interface web (leitura): stories lado a lado, artigos por fonte/área, saúde das fontes."""
from __future__ import annotations

import re
from urllib.parse import urlencode
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from ..classify import AREAS
from ..db import connect
from ..judge import MODEL

MISSING_COS, MISSING_MAX = 0.85, 8  # candidatos "faltou agrupar": abaixo do corte do juiz (0,90) para medir o recall
TZ = ZoneInfo("America/Sao_Paulo")
app = FastAPI(title="news")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def fmt_dt(dt: Optional[datetime]) -> str:
    return dt.astimezone(TZ).strftime("%d/%m %H:%M") if dt else "—"


def excerpt(text: str, n: int = 700) -> str:
    """Corta em fim de frase ou palavra, sem passar de n caracteres."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= n:
        return text
    cut = text[:n]
    stop = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[: stop + 1] if stop > n * 0.5 else cut.rsplit(" ", 1)[0]) + " …"


def _ensure_feedback_table() -> None:
    schema = (Path(__file__).parents[3] / "db" / "schema.sql").read_text()
    conn = connect()
    conn.execute(schema[schema.index("CREATE TABLE IF NOT EXISTS feedback"):])


_ensure_feedback_table()
templates.env.filters["dt"] = fmt_dt
def highlight(text: str) -> Markup:
    """Snippet do ts_headline: escapa o HTML e só então troca os marcadores por <mark>."""
    safe = str(escape(text or ""))
    return Markup(safe.replace("\x01", "<mark>").replace("\x02", "</mark>"))


templates.env.filters["excerpt"] = excerpt
templates.env.filters["hl"] = highlight
templates.env.filters["qs"] = lambda d: urlencode({k: v for k, v in d.items() if v})


PAGE = 40


def _date(v: Optional[str]) -> Optional[str]:
    """Aceita só YYYY-MM-DD válido; qualquer outra coisa vira 'sem filtro'."""
    try:
        return datetime.strptime(v, "%Y-%m-%d").date().isoformat() if v else None
    except ValueError:
        return None


LABELS = {"politica": "Política", "economia": "Economia", "esportes": "Esportes", "internacional": "Internacional",
          "justica_seguranca": "Justiça e segurança", "saude": "Saúde", "ciencia_tecnologia": "Ciência e tecnologia",
          "cultura_entretenimento": "Cultura e entretenimento", "cotidiano": "Cotidiano", "geral": "Geral"}
templates.env.filters["area"] = lambda a: LABELS.get(a, a)

# filtros da lista de stories (área, local, intervalo de datas); usado pela lista e pela navegação
STORY_FILTER = """(%s::text IS NULL OR %s = ANY(s.areas))
          AND (%s::text IS NULL OR %s = ANY(s.locations))
          AND (%s::date IS NULL OR s.last_seen_at >= %s::date::timestamp AT TIME ZONE 'America/Sao_Paulo')
          AND (%s::date IS NULL OR s.last_seen_at < (%s::date + 1)::timestamp AT TIME ZONE 'America/Sao_Paulo')"""


def _fargs(area, local, de, ate):
    return (area, area, local, local, de, de, ate, ate)


def _render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


@app.get("/")
def index(request: Request, area: Optional[str] = None, local: Optional[str] = None, de: Optional[str] = None,
          ate: Optional[str] = None, pagina: int = 1):
    area, local = area or None, local or None
    de, ate = _date(de), _date(ate)
    pagina = max(pagina, 1)
    conn = connect()
    areas = [r["a"] for r in conn.execute(
        "SELECT DISTINCT unnest(areas) a FROM story ORDER BY a")]
    locais = [r["a"] for r in conn.execute(
        "SELECT DISTINCT unnest(locations) a FROM story ORDER BY a")]
    stories = conn.execute("""
        SELECT s.id, s.title, s.areas, s.locations, s.article_count, s.distinct_source_count, s.last_seen_at, s.status,
               (an.story_id IS NOT NULL) analyzed,
               (SELECT array_agg(so.name ORDER BY so.name) FROM article a JOIN source so ON so.id=a.source_id
                WHERE a.story_id=s.id AND a.republication_of IS NULL) sources,
               (SELECT count(*) FROM article a WHERE a.story_id=s.id AND a.republication_of IS NOT NULL) copies
        FROM story s LEFT JOIN story_analysis an ON an.story_id=s.id
        WHERE """ + STORY_FILTER + """
        ORDER BY s.last_seen_at DESC LIMIT %s OFFSET %s""",
        _fargs(area, local, de, ate) + (PAGE + 1, (pagina - 1) * PAGE)).fetchall()
    more = len(stories) > PAGE
    return _render(request, "index.html", stories=stories[:PAGE], areas=areas, area=area, locais=locais, local=local,
                   de=de, ate=ate, pagina=pagina, more=more)


@app.get("/story/{story_id}")
def story(request: Request, story_id: int, area: Optional[str] = None, local: Optional[str] = None,
          de: Optional[str] = None, ate: Optional[str] = None):
    area, local = area or None, local or None
    de, ate = _date(de), _date(ate)
    conn = connect()
    st = conn.execute("SELECT * FROM story WHERE id=%s", (story_id,)).fetchone()
    if not st:
        raise HTTPException(404, "story não encontrada")
    arts = conn.execute("""SELECT a.id, a.source_id, a.title, a.lede, a.body, a.body_status, a.paywall_declared,
                                  a.url_original, a.published_at, a.republication_of, so.name source_name, so.outlet_type,
                                  so.is_agency
                           FROM article a JOIN source so ON so.id=a.source_id
                           WHERE a.story_id=%s ORDER BY a.published_at""", (story_id,)).fetchall()
    an = conn.execute("SELECT * FROM story_analysis WHERE story_id=%s", (story_id,)).fetchone()
    names = {a["source_id"]: a["source_name"] for a in arts}
    names.update({r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM source")})

    copies = {}
    for a in arts:
        if a["republication_of"]:
            copies.setdefault(a["republication_of"], []).append(a)
    cols = []
    for a in arts:
        if a["republication_of"]:
            continue  # cópia: aparece como "também publicado por" na coluna do original
        sid = a["source_id"]
        framing = next((f for f in (an["framing"] if an else []) if f["source_id"] == sid), None)
        basis = next((b for b in (an["text_basis"] if an else []) if b["article_id"] == a["id"]), None)
        text = a["body"] if a["body_status"] in ("full", "partial") and a["body"] else a["lede"]
        cols.append({"a": a, "framing": framing, "basis": basis["base"] if basis else None,
                     "exclusives": [e for e in (an["exclusives"] if an else []) if e["source_id"] == sid],
                     "copies": copies.get(a["id"], []),
                     "text": text or ""})
    fb = {}
    for r in conn.execute("SELECT kind, verdict, article_id, area FROM feedback WHERE story_id=%s", (story_id,)):
        fb[(r["kind"], r["article_id"] or r["area"])] = r["verdict"]
    all_areas = list(AREAS)
    # artigos de FORA da story parecidos com algum membro: para você apontar o que o juiz deixou de agrupar
    # (juiz = None: nunca julgado, ficou abaixo do corte de candidatos; False: o juiz disse "não")
    missing = conn.execute("""
        WITH mem AS (SELECT id, embedding, published_at FROM article WHERE story_id=%s AND embedding IS NOT NULL)
        SELECT a.id, a.title, a.url_original, a.published_at, a.story_id, so.name source_name,
               max(1-(a.embedding <=> m.embedding)) cos,
               (SELECT bool_or(pj.same_fact) FROM pair_judgement pj WHERE pj.model=%s AND
                  ((pj.article_a=a.id AND pj.article_b IN (SELECT id FROM mem))
                   OR (pj.article_b=a.id AND pj.article_a IN (SELECT id FROM mem)))) juiz
        FROM mem m JOIN article a ON a.id<>m.id AND a.embedding IS NOT NULL AND NOT a.auto_generated
             AND a.story_id IS DISTINCT FROM %s
             AND a.published_at BETWEEN m.published_at - interval '12 hours' AND m.published_at + interval '12 hours'
        JOIN source so ON so.id=a.source_id
        GROUP BY a.id, so.name HAVING max(1-(a.embedding <=> m.embedding)) >= %s
        ORDER BY cos DESC LIMIT %s""", (story_id, MODEL, story_id, MISSING_COS, MISSING_MAX)).fetchall()
    # vizinhos na mesma ordem e com os mesmos filtros da lista (mais recente primeiro)
    fargs = _fargs(area, local, de, ate)
    newer = conn.execute(f"SELECT s.id FROM story s WHERE {STORY_FILTER} AND (s.last_seen_at, s.id) > (%s, %s) "
                         "ORDER BY s.last_seen_at, s.id LIMIT 1", fargs + (st["last_seen_at"], story_id)).fetchone()
    older = conn.execute(f"SELECT s.id FROM story s WHERE {STORY_FILTER} AND (s.last_seen_at, s.id) < (%s, %s) "
                         "ORDER BY s.last_seen_at DESC, s.id DESC LIMIT 1", fargs + (st["last_seen_at"], story_id)).fetchone()
    qs = urlencode({k: v for k, v in (("area", area), ("local", local), ("de", de), ("ate", ate)) if v})
    nav = {"prev": newer["id"] if newer else None, "next": older["id"] if older else None,
           "qs": ("?" + qs) if qs else ""}
    return _render(request, "story.html", st=st, cols=cols, an=an, names=names, fb=fb, all_areas=all_areas, nav=nav, missing=missing)


@app.post("/feedback")
def feedback(payload: dict = Body(...)):
    """verdict 'ok'/'no' grava (upsert); verdict null desfaz."""
    kind, verdict = payload.get("kind"), payload.get("verdict")
    story_id, article_id, area = payload.get("story_id"), payload.get("article_id"), payload.get("area")
    if kind not in ("grouping", "area", "area_missing", "missing_member") or verdict not in ("ok", "no", None):
        raise HTTPException(422, "feedback inválido")
    if (kind in ("grouping", "missing_member")) != (article_id is not None) or (
            kind not in ("grouping", "missing_member") and not area):
        raise HTTPException(422, "grouping/missing_member exigem article_id; area/area_missing exigem area")
    conn = connect()
    st = conn.execute("SELECT title FROM story WHERE id=%s", (story_id,)).fetchone()
    if not st:
        raise HTTPException(404, "story não encontrada")
    key = (story_id, kind, article_id or 0, area or "")
    if verdict is None:
        conn.execute("DELETE FROM feedback WHERE story_id=%s AND kind=%s AND COALESCE(article_id,0)=%s AND COALESCE(area,'')=%s", key)
    else:
        ids = [r["id"] for r in conn.execute("SELECT id FROM article WHERE story_id=%s ORDER BY id", (story_id,))]
        conn.execute("""INSERT INTO feedback (story_id, kind, verdict, article_id, area, story_title, story_article_ids)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (story_id, kind, COALESCE(article_id,0), COALESCE(area,''))
                        DO UPDATE SET verdict=EXCLUDED.verdict, created_at=now(),
                                      story_title=EXCLUDED.story_title, story_article_ids=EXCLUDED.story_article_ids""",
                     (story_id, kind, verdict, article_id, area, st["title"], ids))
    return {"ok": True}


@app.get("/busca")
def search(request: Request, q: str = "", area: Optional[str] = None):
    q = q.strip()[:200]
    conn = connect()
    areas = list(AREAS)
    hits = []
    if q:
        rows = conn.execute("""
            WITH qq AS (SELECT websearch_to_tsquery('portuguese', f_unaccent(%s)) tsq, websearch_to_tsquery('portuguese', %s) raw)
            SELECT a.id, a.title, a.url_original, a.published_at, a.story_id, a.republication_of,
                   so.name source_name, ts_rank_cd(a.search_tsv, qq.tsq) rank,
                   ts_headline('portuguese', coalesce(nullif(a.lede, ''), left(a.body, 1500), ''), qq.raw,
                               'MaxWords=35, MinWords=15, StartSel=\u0001, StopSel=\u0002') snippet
            FROM article a JOIN source so ON so.id=a.source_id, qq
            WHERE a.search_tsv @@ qq.tsq AND NOT a.auto_generated
              AND (%s::text IS NULL OR a.story_id IN (SELECT id FROM story WHERE %s = ANY(areas)))
            ORDER BY rank DESC, a.published_at DESC LIMIT 100""", (q, q, area, area)).fetchall()
        titles = {r["id"]: r["title"] for r in conn.execute(
            "SELECT id, title FROM story WHERE id = ANY(%s)", ([r["story_id"] for r in rows if r["story_id"]],))}
        hits = [{**r, "story_title": titles.get(r["story_id"])} for r in rows]
    return _render(request, "search.html", q=q, area=area, areas=areas, hits=hits)


@app.get("/artigos")
def articles(request: Request, fonte: Optional[int] = None, area: Optional[str] = None, auto: int = 0):
    conn = connect()
    rows = conn.execute("""
        SELECT a.id, a.title, a.url_original, a.published_at, a.body_status, a.paywall_declared, a.story_id,
               a.republication_of, a.auto_generated,
               so.id source_id, so.name source_name
        FROM article a JOIN source so ON so.id=a.source_id
        WHERE (%s::int IS NULL OR so.id=%s) AND (%s::text IS NULL OR a.story_id IN (SELECT id FROM story WHERE %s = ANY(areas)))
          AND (%s = 1 OR NOT a.auto_generated)
        ORDER BY a.published_at DESC LIMIT 200""", (fonte, fonte, area, area, auto)).fetchall()
    sources = conn.execute("SELECT id, name FROM source ORDER BY name").fetchall()
    areas = list(AREAS)
    return _render(request, "articles.html", rows=rows, sources=sources, areas=areas, fonte=fonte, area=area, auto=auto)


@app.get("/fontes")
def sources(request: Request):
    conn = connect()
    rows = conn.execute("""
        SELECT so.id, so.name, so.outlet_type, so.areas, so.active, so.last_ok_at, so.consecutive_failures,
               so.last_error, so.poll_interval_minutes, count(a.id) articles,
               count(*) FILTER (WHERE a.body_status='full') full_n,
               count(*) FILTER (WHERE a.body_status='failed') failed_n,
               count(*) FILTER (WHERE a.paywall_declared) paywall_n
        FROM source so LEFT JOIN article a ON a.source_id=so.id
        GROUP BY so.id ORDER BY so.name""").fetchall()
    return _render(request, "sources.html", rows=rows)
