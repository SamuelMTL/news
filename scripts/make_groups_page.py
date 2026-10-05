"""Página estática com as stories atuais, para conferir se os grupos fazem sentido."""
import html

from news.db import connect

conn = connect()
stories = conn.execute("SELECT id, title, article_count, distinct_source_count, status FROM story "
                       "ORDER BY article_count DESC, id").fetchall()
parts = []
for n, s in enumerate(stories, 1):
    arts = conn.execute("""SELECT a.title, a.url_original, a.published_at, so.name FROM article a
                           JOIN source so ON so.id=a.source_id WHERE a.story_id=%s ORDER BY a.published_at""",
                        (s["id"],)).fetchall()
    items = "".join(f'<li><b>{html.escape(a["name"])}</b> · {a["published_at"]:%d/%m %H:%M} — '
                    f'<a href="{html.escape(a["url_original"])}" target="_blank">{html.escape(a["title"])}</a></li>'
                    for a in arts)
    parts.append(f'<section><h2>Grupo {n} <small>({s["article_count"]} artigos, {s["distinct_source_count"]} fontes)</small></h2><ul>{items}</ul></section>')
page = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Grupos</title><style>
:root{{--bg:#f6f5f2;--card:#fff;--ink:#1c1b19;--mute:#6b6a66;--line:#ddd9d0;--accent:#2a4fb8}}
@media(prefers-color-scheme:dark){{:root{{--bg:#161513;--card:#201f1c;--ink:#ecebe6;--mute:#9a988f;--line:#37352f;--accent:#8fa8ff}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}}main{{max-width:860px;margin:0 auto;padding:20px 16px 48px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 18px;margin:0 0 14px}}
h2{{font-size:17px;margin:0 0 8px}}small{{color:var(--mute);font-weight:400}}ul{{margin:0;padding-left:18px}}li{{margin:4px 0}}a{{color:var(--accent)}}
</style></head><body><main><h1 style="font-size:20px">Os artigos de cada grupo tratam do mesmo fato?</h1>
<p style="color:var(--mute)">{len(stories)} grupos. Me diga quais números estão errados (ou têm algum intruso).</p>{"".join(parts)}</main></body></html>"""
open("data/grupos.html", "w", encoding="utf-8").write(page)
print(len(stories), "grupos -> data/grupos.html")
