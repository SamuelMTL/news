"""Teste de viabilidade: baixa os feeds, agrupa por título (sem embedding/banco) e lista candidatos."""
import json, re, sys, unicodedata, warnings
warnings.filterwarnings("ignore")
import feedparser, httpx, yaml

STOP = set("de da do das dos a o as os e em no na nos nas um uma para por com que se ao aos pela pelo sobre apos ate mais como diz afirma ser tem vai e".split())

def toks(t):
    t = unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()
    return {w for w in re.findall(r"[a-z0-9]{4,}", t) if w not in STOP}

fontes = yaml.safe_load(open("sources.yaml"))["sources"]
itens = []
with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (experimento local)"}) as c:
    for f in fontes:
        try:
            feed = feedparser.parse(c.get(f["feed_url"]).content)
        except Exception as e:
            print("FALHOU", f["name"], type(e).__name__, file=sys.stderr); continue
        for e in feed.entries[:40]:
            itens.append({"fonte": f["name"], "tipo": f.get("outlet_type"), "titulo": e.get("title", "").strip(),
                          "url": e.get("link"), "resumo": re.sub("<[^>]+>", "", e.get("summary", ""))[:400],
                          "data": e.get("published", "")})
print(len(itens), "itens de", len({i["fonte"] for i in itens}), "fontes", file=sys.stderr)

# agrupamento guloso por sobreposição de palavras do título
grupos = []
for it in itens:
    t = toks(it["titulo"])
    if len(t) < 3: continue
    melhor = None
    for g in grupos:
        inter = len(t & g["t"]); 
        if inter >= 2 and inter / len(t | g["t"]) >= 0.3 and it["fonte"] not in {x["fonte"] for x in g["itens"]}:
            melhor = g; break
    if melhor: melhor["itens"].append(it); melhor["t"] |= t
    else: grupos.append({"t": t, "itens": [it]})
cands = sorted([g for g in grupos if len(g["itens"]) >= 2], key=lambda g: -len(g["itens"]))
json.dump([g["itens"] for g in cands], open("experimentos/candidatos.json", "w"), ensure_ascii=False, indent=1)
for i, g in enumerate(cands[:30]):
    print(f"\n[{i}] {len(g['itens'])} fontes")
    for it in g["itens"]: print("   ", it["fonte"], "|", it["titulo"][:90])
