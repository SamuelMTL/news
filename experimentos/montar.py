import json, re, sys, unicodedata, warnings
warnings.filterwarnings("ignore")
exec(open("experimentos/coletar.py").read().split("# agrupamento")[0])
import trafilatura
def norm(t): return unicodedata.normalize("NFKD", t.lower()).encode("ascii","ignore").decode()
HIST = {
 "flavio-eua": (r"(aliado|advogado).*trump.*flavio.*(eua|rubio)", None),
 "mercado-reeleicao": (r"(bolsa|dolar|mercado|economi|fiscal).*(lula|reeleic|vitoria)|(lula|reeleic|vitoria).*(bolsa|dolar|mercado|economi|fiscal)", r"defesa de flavio|o que ha de novo na reacao|malafaia"),
 "trump-bannon-eleicao": (r"(trump|bannon).*(eleic|brasil|lula|roubo)", r"flavio|meio de mandato|rockbridge|mineradora"),
 "alcolumbre": (r"alcolumbre.*(apoio|reeleic)|(apoio|reeleic).*alcolumbre", r"visitam"),
 "enem": (r"enem", None),
}
out = {}
with httpx.Client(timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (experimento local)"}) as c:
    for k, (rx, ex) in HIST.items():
        vistos, mats = set(), []
        for i in itens:
            t = norm(i["titulo"] + " " + i["resumo"])
            if re.search(rx, t) and not (ex and re.search(ex, t)) and i["fonte"] not in vistos and len(mats) < 5:
                vistos.add(i["fonte"])
                try: txt = trafilatura.extract(c.get(i["url"]).text, include_comments=False) or ""
                except Exception as e: txt = ""
                mats.append({**i, "texto": txt if len(txt) > 200 else i["resumo"], "texto_completo": len(txt) > 200})
        out[k] = mats
json.dump(out, open("experimentos/historias.json", "w"), ensure_ascii=False, indent=1)
for k, m in out.items():
    print(f"\n## {k}")
    for x in m: print(f"   {x['fonte']:28} {len(x['texto']):6} chars {'OK' if x['texto_completo'] else 'SÓ-RESUMO'} | {x['titulo'][:70]}")
