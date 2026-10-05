"""Gera data/rotular.html: página local para rotular os pares de data/reference_pairs.csv."""
import csv
import json

from news.db import connect

conn = connect()
pairs = []
with open("data/reference_pairs.csv", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        arts = []
        for side in ("a", "b"):
            r = conn.execute("SELECT a.id, a.title, a.lede, a.url_original, a.published_at, s.name "
                             "FROM article a JOIN source s ON s.id=a.source_id WHERE a.id=%s",
                             (row[f"id_{side}"],)).fetchone()
            arts.append({"id": r["id"], "fonte": r["name"], "titulo": r["title"], "chamada": r["lede"] or "",
                         "url": r["url_original"], "data": r["published_at"].strftime("%d/%m %H:%M")})
        pairs.append({"key": f'{row["id_a"]}-{row["id_b"]}', "a": arts[0], "b": arts[1]})

TEMPLATE = open("scripts/rotular_template.html", encoding="utf-8").read()
html = (TEMPLATE.replace("__PAIRS__", json.dumps(pairs, ensure_ascii=False))
        .replace("__STORE__", "news-rotulos-v1").replace("__OUT__", "reference_pairs_rotulado.csv"))
open("data/rotular.html", "w", encoding="utf-8").write(html)
print(len(pairs), "pares ->", "data/rotular.html")
