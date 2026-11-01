"""Teste v3: v2 + atribuição obrigatória (quem afirma / ressalvas preservadas), data de publicação e 'quando' em cada fato,
checagem de citação tolerante a aspas/pontuação, e checagem de palavras novas e de atribuição em cada frase da montagem (com 1 retentativa)."""
import json, re, sys, unicodedata
from email.utils import parsedate_to_datetime
import httpx
from gerar2 import chat, numeros, comparar, LIM, MAX_FATOS

MODELO = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:7b"
import gerar2; gerar2.MODELO = MODELO
SAIDA = f"experimentos/saida3_{MODELO.replace(':', '_')}.json"

def plano(t): return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()).strip()
RESSALVAS = {"teria", "teriam", "supostamente", "possivel", "possivelmente", "segundo", "afirmou", "afirma", "disse", "diz", "relatou", "relata",
             "alegou", "alega", "acusou", "acusa", "prometeu", "promete", "projeta", "preve", "estima", "estimou"}
VAZIO = {"", "vazio", "nenhum", "nenhuma", "nao ha", "nao informado", "o jornal", "o veiculo", "o proprio veiculo", "a materia"}
PARADA = {"sobre", "entre", "depois", "antes", "porque", "ainda", "outros", "outras", "contra", "durante", "segundo", "algumas", "alguns", "quando", "também", "essa", "esse"}

SIS_EXTRAIR = ("Você extrai fatos de uma matéria jornalística. Para cada fato, copie a CITAÇÃO exatamente como está no texto (trecho literal, sem aspas "
               "extras e sem alterar nenhuma palavra). Escreva o FATO numa frase simples que diga apenas o que a citação diz, MANTENDO as ressalvas "
               "('teria', 'segundo', 'afirmou'...). Em QUEM_AFIRMA coloque quem faz a afirmação, com o nome como está no texto (pessoa, órgão ou veículo); "
               "deixe vazio só se o próprio jornal afirma como fato estabelecido. Em QUANDO copie a data ou dia a que o fato se refere, como está no texto "
               "('segunda-feira (26)', 'nesta terça'); vazio se o texto não disser. Não inclua nada que não esteja no texto. Responda apenas com JSON válido.")

def publicada(m):
    try: return parsedate_to_datetime(m["data"]).strftime("%d/%m %H:%M")
    except Exception: return ""

def extrair(cli, m, stats):
    p = (f"FONTE: {m['fonte']}\nPUBLICADA EM: {publicada(m)}\nTÍTULO: {m['titulo']}\nTEXTO: {m['texto'][:LIM]}\n\n"
         f'Extraia de 3 a {MAX_FATOS} fatos mais importantes, do mais importante ao menos. Formato:\n'
         '{"fatos": [{"fato": "frase simples", "citacao": "trecho literal", "quem_afirma": "nome ou vazio", "quando": "como no texto ou vazio"}]}')
    bruto = chat(cli, SIS_EXTRAIR, p, stats).get("fatos", [])
    base, ok, rej = plano(m["titulo"] + " " + m["texto"][:LIM]), [], []
    for f in bruto if isinstance(bruto, list) else []:
        if not isinstance(f, dict) or not f.get("fato") or not f.get("citacao"): continue
        f = {k: (str(f.get(k) or "").strip()) for k in ("fato", "citacao", "quem_afirma", "quando")}
        cit = plano(f["citacao"])
        if len(cit) < 15 or cit not in base: rej.append({**f, "motivo": "citação não é literal"}); continue
        if not numeros(f["fato"]) <= numeros(f["citacao"]) | numeros(m["titulo"]): rej.append({**f, "motivo": "número do fato fora da citação"}); continue
        q = plano(f["quem_afirma"])
        if q in VAZIO or q in plano(m["fonte"]) or plano(m["fonte"]) in q: f["quem_afirma"] = ""  # o próprio veículo = sem atribuição externa
        if f["quem_afirma"] and not any(t in base.split() for t in plano(f["quem_afirma"]).split() if len(t) >= 4): rej.append({**f, "motivo": "quem_afirma não aparece na matéria"}); continue
        if f["quando"] and plano(f["quando"]) not in base: f["quando"] = ""  # não confiável: descarta o campo, mantém o fato
        ress = RESSALVAS & set(plano(f["citacao"]).split())
        if ress and not f["quem_afirma"] and not (ress & set(plano(f["fato"]).split())):
            rej.append({**f, "motivo": f"perdeu ressalva/atribuição ({sorted(ress)[0]})"}); continue
        f["publicada"] = publicada(m)
        ok.append(f)
    return ok, rej

SIS_MONTAR = ("Você é um redator didático para pessoas que estão começando a acompanhar política. Português simples, frases curtas, sem jargão. "
              "Use SOMENTE os fatos numerados fornecidos; não acrescente nenhuma informação, nome, número, verbo ou causa que não esteja neles. "
              "Cada frase deve terminar com os números dos fatos em que se baseia, ex.: [F1,F3] — TODAS as frases, inclusive 'em_uma_frase'. "
              "Preserve a atribuição: se o fato diz 'segundo X' ou tem 'quem afirma', escreva 'segundo X' / 'X afirmou' e mantenha 'teria', 'diria' etc. "
              "Se uma informação foi dada por uma só pessoa e não está confirmada por outras fontes, diga isso. "
              "Quando fatos de dias diferentes tratarem da mesma coisa (ex.: dólar, bolsa), conte em ordem cronológica, dizendo o dia de cada um, e deixe claro o mais recente. "
              "Não dê opinião nem diga em quem acreditar. Responda apenas com JSON válido.")
FORMATO = """Formato exato:
{"em_uma_frase": "texto [F#]", "o_que_aconteceu": ["frase [F#]", "..."], "por_que_importa": ["frase [F#]"],
 "termos": [{"termo": "palavra difícil que aparece nos fatos", "explicacao": "explicação simples e geral"}]}
"o_que_aconteceu": 2 a 4 frases. "por_que_importa": 0 a 2 frases, apenas se os fatos permitirem; senão lista vazia. "termos": no máximo 3."""

def linha(i, f):
    extra = (f" | quem afirma: {f['quem_afirma']}" if f["quem_afirma"] else " | afirmado pelo próprio veículo") + (f" | quando: {f['quando']}" if f["quando"] else "")
    return f"F{i+1} ({f['fonte']}, publicada {f['publicada']}{extra}): {f['fato']}"

def montar(cli, fatos, stats, aviso=""):
    lista = "\n".join(linha(i, f) for i, f in enumerate(fatos))
    return chat(cli, SIS_MONTAR, f"FATOS:\n{lista}\n\n{FORMATO}{aviso}", stats)

def checar(saida, fatos):
    frases = [("em_uma_frase", saida.get("em_uma_frase", ""))] + [(k, s) for k in ("o_que_aconteceu", "por_que_importa") for s in saida.get(k, []) if isinstance(s, str)]
    problemas = []
    for campo, s in frases:
        ids = [int(x) for g in re.findall(r"\[(F[\d,\sF]*)\]", s) for x in re.findall(r"\d+", g)]
        if not ids or any(not 1 <= i <= len(fatos) for i in ids): problemas.append({"campo": campo, "frase": s, "motivo": "sem citação de fato válida"}); continue
        cit = [fatos[i - 1] for i in ids]
        limpa = re.sub(r"\[F[\d,\sF]*\]", "", s)
        base = " ".join(f["fato"] + " " + f["citacao"] + " " + f["quem_afirma"] + " " + f["quando"] + " " + f["fonte"] for f in cit)
        extra = numeros(limpa) - numeros(base)
        if extra: problemas.append({"campo": campo, "frase": s, "motivo": f"números fora dos fatos citados: {sorted(extra)}"})
        pb = set(plano(base).split())
        novas = sorted(w for w in set(plano(limpa).split()) if len(w) >= 6 and w not in PARADA and w not in pb and not any(w[:5] == b[:5] for b in pb))
        if novas: problemas.append({"campo": campo, "frase": s, "motivo": f"palavras que não estão nos fatos citados: {novas}"})
        pl = set(plano(limpa).split())
        for f in cit:
            if f["quem_afirma"]:
                if plano(f["quem_afirma"]).split()[-1] not in pl and not (RESSALVAS & pl):
                    problemas.append({"campo": campo, "frase": s, "motivo": f"perdeu a atribuição a {f['quem_afirma']}"}); break
            elif RESSALVAS & set(plano(f["citacao"]).split()) and not (RESSALVAS & pl):
                problemas.append({"campo": campo, "frase": s, "motivo": "perdeu a ressalva do fato citado"}); break
    return problemas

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
            problemas, tentativas = checar(saida, fatos), 1
            if problemas:
                aviso = "\n\nSUA RESPOSTA ANTERIOR TEVE PROBLEMAS; corrija-os:\n" + "\n".join(f"- «{p['frase']}»: {p['motivo']}" for p in problemas[:6])
                saida2 = montar(cli, fatos, stats, aviso); p2 = checar(saida2, fatos); tentativas = 2
                if len(p2) <= len(problemas): saida, problemas = saida2, p2
            stats["segundos"] = round(stats["segundos"], 1)
            resultado[k] = {"medidas": stats, "tentativas": tentativas, "fatos": fatos, "rejeitados": rejeitados, "saida": saida,
                            "problemas": problemas, "por_fonte": comparar(mats, por_materia)}
            print("   ", stats, "tentativas:", tentativas, "problemas:", len(problemas), flush=True)
            json.dump(resultado, open(SAIDA, "w"), ensure_ascii=False, indent=1)
