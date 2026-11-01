"""Teste v4: v3 + atribuição colocada por PROGRAMA (o modelo escreve só a afirmação; 'segundo X' e veículos vêm dos fatos citados, sem repetição),
e uma história nova 'dolar-bolsa' (matérias de dias diferentes: dólar disparou na 2ª, recuou na 3ª) para testar a ordem cronológica."""
import json, re, sys
import httpx
import gerar3
from gerar3 import extrair, plano, linha, numeros, PARADA, comparar, chat
import httpx as _hx
_chat = gerar3.chat
def chat(cli, sis, usr, stats):
    for t in range(3):
        try: return _chat(cli, sis, usr, stats)
        except _hx.TimeoutException: print("   (timeout do Ollama, tentando de novo)", flush=True)
    return {}
gerar3.chat = chat
MODELO = gerar3.MODELO
SAIDA = f"experimentos/saida4_{MODELO.replace(':', '_')}.json"
EPISTEMICAS = {"teria", "teriam", "supostamente", "possivel", "possivelmente", "alegou", "alega"}

SIS_MONTAR = ("Você é um redator didático para pessoas que estão começando a acompanhar política. Português simples, frases curtas, sem jargão. "
              "Use SOMENTE os fatos numerados fornecidos; não acrescente nenhuma informação, nome, número, verbo ou causa que não esteja neles. "
              "Cada frase deve terminar com os números dos fatos em que se baseia, ex.: [F1,F3] — TODAS as frases, inclusive 'em_uma_frase'. "
              "NÃO escreva 'segundo X', nem nomes de veículos, nem quem disse: isso é acrescentado depois por programa. Escreva só a afirmação, "
              "mantendo ressalvas como 'teria' e 'possível'. "
              "Quando fatos de dias diferentes tratarem da mesma coisa (ex.: dólar, bolsa), conte em ordem cronológica dizendo o dia de cada um "
              "('na segunda-feira (26)... na terça-feira (27)...') e deixe claro qual é o mais recente. "
              "Não dê opinião, não explique 'relevância' nem diga em quem acreditar. Responda apenas com JSON válido.")
FORMATO = """Formato exato:
{"em_uma_frase": "texto [F#]", "o_que_aconteceu": ["frase [F#]", "..."], "por_que_importa": ["frase [F#]"],
 "termos": [{"termo": "palavra difícil que aparece nos fatos", "explicacao": "explicação simples e geral"}]}
"o_que_aconteceu": 2 a 5 frases. "por_que_importa": deixe a lista VAZIA, a menos que um fato afirme expressamente uma consequência ou motivo. "termos": no máximo 3."""

def montar(cli, fatos, stats, aviso=""):
    lista = "\n".join(linha(i, f) for i, f in enumerate(fatos))
    return chat(cli, SIS_MONTAR, f"FATOS:\n{lista}\n\n{FORMATO}{aviso}", stats)

def ids_de(s): return [int(x) for g in re.findall(r"\[(F[\d,\sF]*)\]", s) for x in re.findall(r"\d+", g)]
def sem_ids(s): return re.sub(r"\s*\[F[\d,\sF]*\]", "", s).strip()
def unicos(xs):
    vistos, out = set(), []
    for x in xs:
        if x and plano(x) not in vistos: vistos.add(plano(x)); out.append(x)
    return out

def atribuir(saida, fatos):
    """Anexa por programa quem afirma e quais veículos reportam, a partir dos fatos citados em cada frase."""
    campos = [("em_uma_frase", [saida.get("em_uma_frase", "")])] + [(k, saida.get(k, [])) for k in ("o_que_aconteceu", "por_que_importa")]
    res = {}
    for campo, frases in campos:
        res[campo] = []
        for s in frases:
            if not isinstance(s, str): continue
            cit = [fatos[i - 1] for i in ids_de(s) if 1 <= i <= len(fatos)]
            quem = unicos([f["quem_afirma"] for f in cit])
            sem_atrib = any(not f["quem_afirma"] for f in cit)
            veic = unicos([f["fonte"] for f in cit])
            quem_novo = [q for q in quem if plano(q) not in plano(s)]  # não repete quem o modelo já nomeou
            sufixo = "" if not quem_novo else (f" (segundo {', '.join(quem_novo)})") if not sem_atrib else f" (segundo {', '.join(quem_novo)}; outros trechos sem atribuição específica)"
            res[campo].append({"texto": sem_ids(s) + sufixo, "fatos": ids_de(s), "quem_diz": quem, "veiculos": veic,
                               "quando": unicos([f["quando"] for f in cit]), "atribuicao_mista": bool(quem and sem_atrib)})
    return res

def checar(saida, fatos):
    frases = [("em_uma_frase", saida.get("em_uma_frase", ""))] + [(k, s) for k in ("o_que_aconteceu", "por_que_importa") for s in saida.get(k, []) if isinstance(s, str)]
    problemas = []
    for campo, s in frases:
        ids = ids_de(s)
        if not ids or any(not 1 <= i <= len(fatos) for i in ids): problemas.append({"campo": campo, "frase": s, "motivo": "sem citação de fato válida"}); continue
        cit, limpa = [fatos[i - 1] for i in ids], sem_ids(s)
        base = " ".join(f["fato"] + " " + f["citacao"] + " " + f["quando"] + " " + f["publicada"] for f in cit)
        extra = numeros(limpa) - numeros(base)
        if extra: problemas.append({"campo": campo, "frase": s, "motivo": f"números fora dos fatos citados: {sorted(extra)}"})
        pb = set(plano(base).split())
        novas = sorted(w for w in set(plano(limpa).split()) if len(w) >= 6 and w not in PARADA and w not in pb and not any(w[:5] == b[:5] for b in pb))
        if novas: problemas.append({"campo": campo, "frase": s, "motivo": f"palavras que não estão nos fatos citados: {novas}"})
        pl = set(plano(limpa).split())
        if any(EPISTEMICAS & set(plano(f["citacao"] + " " + f["fato"]).split()) for f in cit) and not (EPISTEMICAS & pl) \
           and all(EPISTEMICAS & set(plano(f["citacao"] + " " + f["fato"]).split()) for f in cit):
            problemas.append({"campo": campo, "frase": s, "motivo": "perdeu a ressalva ('teria'/'possível') dos fatos citados"})
    return problemas

if __name__ == "__main__":
    hist = json.load(open("experimentos/historias.json"))
    mk = hist["mercado-reeleicao"]
    hist["dolar-bolsa"] = [m for m in mk if m["fonte"] in ("Poder360", "Gazeta do Povo (República)", "InfoMoney")]
    import os
    resultado = json.load(open(SAIDA)) if os.path.exists(SAIDA) else {}
    escolhidas = sys.argv[2:] or list(hist)
    with httpx.Client() as cli:
        for k, mats in ((k, hist[k]) for k in escolhidas):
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
                            "final": atribuir(saida, fatos), "problemas": problemas, "por_fonte": comparar(mats, por_materia)}
            print("   ", stats, "tentativas:", tentativas, "problemas:", len(problemas), flush=True)
            json.dump(resultado, open(SAIDA, "w"), ensure_ascii=False, indent=1)
