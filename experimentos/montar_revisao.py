"""Gera prototipo/revisao.html (tela de revisão humana) a partir de saida4_*.json + historias.json. Uso: python experimentos/montar_revisao.py"""
import json, re, sys
MODELO = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5_7b"
saida = json.load(open(f"experimentos/saida4_{MODELO}.json"))
hist = json.load(open("experimentos/historias.json"))
mk = hist["mercado-reeleicao"]
hist["dolar-bolsa"] = [m for m in mk if m["fonte"] in ("Poder360", "Gazeta do Povo (República)", "InfoMoney")]
CAMPOS = [("em_uma_frase", "Em uma frase"), ("o_que_aconteceu", "O que aconteceu"), ("por_que_importa", "Por que importa")]

historias = []
for k, r in saida.items():
    mats = hist[k]
    itens = []
    for campo, rotulo in CAMPOS:
        orig = [r["saida"].get("em_uma_frase", "")] if campo == "em_uma_frase" else [s for s in r["saida"].get(campo, []) if isinstance(s, str)]
        fin = r["final"].get(campo, [])
        orig = [s for s in orig if s] if campo == "em_uma_frase" else orig
        fin = [f for f in fin if f["texto"].strip()] if campo == "em_uma_frase" else fin
        for s, f in zip(orig, fin):
            avisos = [p["motivo"] for p in r["problemas"] if p["frase"] == s]
            if not f["fatos"]: avisos.append("a frase não cita nenhum fato: não dá para conferir")
            if f["atribuicao_mista"]: avisos.append("mistura trechos com e sem atribuição específica")
            itens.append({"campo": rotulo, "texto": f["texto"], "fatos": f["fatos"], "avisos": avisos})
    for t in r["saida"].get("termos", []):
        if isinstance(t, dict) and t.get("termo"):
            itens.append({"campo": "Glossário", "texto": f"{t['termo']}: {t.get('explicacao', '')}", "fatos": [], "avisos": ["explicação geral escrita pelo modelo, sem fonte nas matérias: confira se está correta"]})
    historias.append({
        "id": k, "titulo": mats[0]["titulo"],
        "materias": [{"fonte": m["fonte"], "titulo": m["titulo"], "url": m["url"]} for m in mats],
        "itens": itens,
        "fatos": [{"fonte": f["fonte"], "publicada": f["publicada"], "quando": f["quando"], "quem": f["quem_afirma"], "fato": f["fato"], "citacao": f["citacao"],
                   "url": next((m["url"] for m in mats if m["fonte"] == f["fonte"]), "")} for f in r["fatos"]],
        "descartados": [{"fonte": x["fonte"], "fato": x["fato"], "citacao": x["citacao"], "motivo": x["motivo"]} for x in r["rejeitados"]],
        "revisao_humana_necessaria": bool(r["problemas"]),
    })

html = open("experimentos/revisao_template.html").read().replace("__DADOS__", json.dumps(historias, ensure_ascii=False).replace("</", "<\\/"))
open("prototipo/revisao.html", "w").write(html)
print(f"{len(historias)} histórias, {sum(len(h['itens']) for h in historias)} itens → prototipo/revisao.html")
