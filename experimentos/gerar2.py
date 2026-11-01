"""Teste v2: geração em passos. (1) extrai fatos com citação literal por matéria; (2) monta o texto só com os fatos verificados;
(3) 'destacou/deixou de lado' por comparação programática. Citações e números são checados por programa."""
import json, re, sys, time, unicodedata
import httpx
from gerar import rss_ollama_mb, swap_mb  # reaproveita medidas

MODELO = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:7b"
SAIDA = f"experimentos/saida2_{MODELO.replace(':', '_')}.json"
LIM = 3000
MAX_FATOS = 6

def norm(t): return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()).strip()
def numeros(t): return {n.strip(".,") for n in re.findall(r"\d[\d.,]*", t)}

def chat(cli, sistema, usuario, stats):
    t0 = time.time()
    r = cli.post("http://localhost:11434/api/chat", json={
        "model": MODELO, "stream": False, "format": "json", "keep_alive": "30s",
        "options": {"num_ctx": 8192, "temperature": 0.1},
        "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}]}, timeout=600).json()
    stats["segundos"] += time.time() - t0
    stats["pico_ram_ollama_mb"] = max(stats["pico_ram_ollama_mb"], round(rss_ollama_mb()))
    try: return json.loads(r["message"]["content"])
    except Exception: return {}

SIS_EXTRAIR = ("Você extrai fatos de uma matéria jornalística. Para cada fato, copie a CITAÇÃO exatamente como está no texto (trecho literal, "
               "sem alterar nenhuma palavra) e escreva o FATO numa frase simples que diga apenas o que a citação diz. "
               "Não inclua nada que não esteja no texto. Responda apenas com JSON válido.")
def extrair(cli, m, stats):
    p = (f"FONTE: {m['fonte']}\nTÍTULO: {m['titulo']}\nTEXTO: {m['texto'][:LIM]}\n\n"
         f'Extraia de 3 a {MAX_FATOS} fatos mais importantes, do mais importante ao menos. Formato:\n'
         '{"fatos": [{"fato": "frase simples", "citacao": "trecho literal copiado do texto"}]}')
    bruto = chat(cli, SIS_EXTRAIR, p, stats).get("fatos", [])
    base, ok, rej = norm(m["titulo"] + " " + m["texto"][:LIM]), [], []
    for f in bruto if isinstance(bruto, list) else []:
        if not isinstance(f, dict) or not f.get("fato") or not f.get("citacao"): continue
        cit = norm(f["citacao"])
        if len(cit) < 15 or cit not in base: rej.append({**f, "motivo": "citação não é literal"}); continue
        if not numeros(f["fato"]) <= numeros(f["citacao"]): rej.append({**f, "motivo": "número do fato fora da citação"}); continue
        ok.append(f)
    return ok, rej

SIS_MONTAR = ("Você é um redator didático para pessoas que estão começando a acompanhar política. Português simples, frases curtas, sem jargão. "
              "Use SOMENTE os fatos numerados fornecidos; não acrescente nenhuma informação, nome, número ou causa que não esteja neles. "
              "Cada frase que você escrever deve citar os números dos fatos em que se baseia, ex.: [F1,F3]. "
              "Não dê opinião nem diga em quem acreditar. Responda apenas com JSON válido.")
FORMATO = """Formato exato:
{"em_uma_frase": "texto [F#]", "o_que_aconteceu": ["frase [F#]", "..."], "por_que_importa": ["frase [F#]"],
 "termos": [{"termo": "palavra difícil que aparece nos fatos", "explicacao": "explicação simples e geral"}]}
"o_que_aconteceu": 2 a 4 frases. "por_que_importa": 0 a 2 frases, apenas se os fatos permitirem; senão lista vazia. "termos": no máximo 3."""

def montar(cli, fatos, stats):
    lista = "\n".join(f"F{i+1} ({f['fonte']}): {f['fato']}" for i, f in enumerate(fatos))
    return chat(cli, SIS_MONTAR, f"FATOS:\n{lista}\n\n{FORMATO}", stats)

def checar_montagem(saida, fatos):
    """Cada frase precisa citar fatos existentes, e seus números devem estar nos fatos citados."""
    frases = [("em_uma_frase", saida.get("em_uma_frase", ""))] + [(k, s) for k in ("o_que_aconteceu", "por_que_importa") for s in saida.get(k, []) if isinstance(s, str)]
    problemas = []
    for campo, s in frases:
        ids = [int(x) for grupo in re.findall(r"\[(F[\d,\sF]*)\]", s) for x in re.findall(r"\d+", grupo)]
        if not ids or any(not 1 <= i <= len(fatos) for i in ids): problemas.append({"campo": campo, "frase": s, "motivo": "sem citação de fato válida"}); continue
        base = " ".join(fatos[i - 1]["fato"] + " " + fatos[i - 1]["citacao"] for i in ids)
        extra = numeros(re.sub(r"\[F[\d,\sF]*\]", "", s)) - numeros(base)
        if extra: problemas.append({"campo": campo, "frase": s, "motivo": f"números fora dos fatos citados: {sorted(extra)}"})
    return problemas

def tokens_chave(t):
    return {w for w in re.findall(r"[a-z0-9]{5,}", norm(t))}

def comparar(mats, por_materia):
    """destacou = primeiros 2 fatos da matéria; deixou_de_lado = fatos de outras fontes cujos termos-chave quase não aparecem nesta."""
    res = []
    for m in mats:
        proprios = por_materia[m["fonte"]]
        base = tokens_chave(m["titulo"] + " " + m["texto"][:LIM])
        faltam = []
        for outra, fs in por_materia.items():
            if outra == m["fonte"]: continue
            for f in fs:
                tk = tokens_chave(f["fato"])
                if tk and len(tk & base) / len(tk) < 0.35 and f["fato"] not in [x["fato"] for x in faltam]: faltam.append({**f, "fonte": outra})
        res.append({"fonte": m["fonte"], "destacou": [f["fato"] for f in proprios[:2]],
                    "deixou_de_lado": [f"{f['fato']} ({f['fonte']})" for f in faltam[:3]]})
    return res

if __name__ == "__main__":
    hist = json.load(open("experimentos/historias.json"))
    resultado = {}
    with httpx.Client() as cli:
        for k, mats in hist.items():
            print(f"-> {k} ({len(mats)} matérias)", flush=True)
            stats = {"segundos": 0.0, "pico_ram_ollama_mb": 0}
            por_materia, rejeitados = {}, []
            for m in mats:
                ok, rej = extrair(cli, m, stats); por_materia[m["fonte"]] = ok; rejeitados += [{**r, "fonte": m["fonte"]} for r in rej]
                print(f"   {m['fonte']}: {len(ok)} fatos ok, {len(rej)} rejeitados", flush=True)
            fatos = [{**f, "fonte": fonte} for fonte, fs in por_materia.items() for f in fs]
            saida = montar(cli, fatos, stats) if fatos else {}
            stats["segundos"] = round(stats["segundos"], 1)
            resultado[k] = {"medidas": stats, "fatos": fatos, "rejeitados": rejeitados, "saida": saida,
                            "problemas": checar_montagem(saida, fatos), "por_fonte": comparar(mats, por_materia)}
            print("   ", stats, "problemas:", len(resultado[k]["problemas"]), flush=True)
            json.dump(resultado, open(SAIDA, "w"), ensure_ascii=False, indent=1)
