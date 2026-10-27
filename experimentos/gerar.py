"""Teste: gera o conteúdo de uma história (Entenda em 1 minuto + por fonte) com o Ollama local, medindo tempo e memória."""
import json, re, subprocess, sys, threading, time, unicodedata
import httpx

MODELO = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:7b"
SAIDA = f"experimentos/saida_{MODELO.replace(':', '_')}.json"
LIM = 3000  # caracteres por matéria

SISTEMA = ("Você é um redator didático para pessoas que estão começando a acompanhar política e não conhecem o assunto. "
           "Escreva em português simples, com frases curtas, sem jargão. "
           "Use SOMENTE informações que estejam nas matérias fornecidas; se uma informação não estiver nelas, não escreva. "
           "Não dê opinião e não diga em quem acreditar. Responda apenas com JSON válido.")
FORMATO = """Responda com um JSON neste formato exato:
{
 "em_uma_frase": "uma frase única com o essencial",
 "o_que_aconteceu": "2 a 3 frases",
 "por_que_importa": "2 a 3 frases, só com o que as matérias permitem afirmar",
 "como_chegamos_ate_aqui": ["2 a 4 itens curtos"],
 "quem_sao_os_envolvidos": ["Nome (papel em poucas palavras)"],
 "termos": [{"termo": "palavra difícil usada no texto", "explicacao": "explicação simples"}],
 "por_fonte": [{"fonte": "nome exato da fonte", "destacou": "o que esta matéria enfatiza", "deixou_de_lado": "o que as OUTRAS matérias trazem e esta não, ou 'nada relevante'"}]
}
"termos" deve ter no máximo 3 itens. "por_fonte" deve ter um item para cada matéria."""

def rss_ollama_mb():
    out = subprocess.run(["ps", "-axo", "rss,comm"], capture_output=True, text=True).stdout
    return sum(int(l.split()[0]) for l in out.splitlines()[1:] if "ollama" in l.lower()) / 1024

def swap_mb():
    out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
    m = re.search(r"used = ([\d.]+)M", out); return float(m.group(1)) if m else -1

def norm(t): return unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()

def checar(saida, materias):
    """Fidelidade grosseira: números e nomes próprios do texto gerado que NÃO aparecem em nenhuma matéria."""
    base = norm(" ".join(m["texto"][:LIM] + " " + m["titulo"] for m in materias))
    txt = json.dumps({k: v for k, v in saida.items() if k != "por_fonte"}, ensure_ascii=False) + " " + json.dumps(saida.get("por_fonte", []), ensure_ascii=False)
    achados = set(re.findall(r"\d[\d.,]*", txt)) | set(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{3,}", txt))
    return sorted(a for a in achados if norm(a).strip(".,") not in base)

def gerar(cli, materias):
    corpo = "\n\n".join(f"[{i+1}] FONTE: {m['fonte']}\nTÍTULO: {m['titulo']}\nTEXTO: {m['texto'][:LIM]}" for i, m in enumerate(materias))
    pico, parar = [0.0], threading.Event()
    def amostra():
        while not parar.is_set(): pico[0] = max(pico[0], rss_ollama_mb()); time.sleep(1.5)
    th = threading.Thread(target=amostra); th.start()
    t0 = time.time()
    r = cli.post("http://localhost:11434/api/chat", json={
        "model": MODELO, "stream": False, "format": "json", "keep_alive": 0,
        "options": {"num_ctx": 8192, "temperature": 0.2},
        "messages": [{"role": "system", "content": SISTEMA}, {"role": "user", "content": f"MATÉRIAS:\n\n{corpo}\n\n{FORMATO}"}]}, timeout=600).json()
    dt = time.time() - t0; parar.set(); th.join()
    try: saida = json.loads(r["message"]["content"])
    except Exception: saida = {"_erro_json": r["message"]["content"][:500]}
    return saida, {"segundos": round(dt, 1), "tokens_entrada": r.get("prompt_eval_count"), "tokens_saida": r.get("eval_count"),
                   "pico_ram_ollama_mb": round(pico[0]), "swap_usado_mb": swap_mb()}

if __name__ == "__main__":
    hist = json.load(open("experimentos/historias.json"))
    res = {}
    with httpx.Client() as cli:
        for k, mats in hist.items():
            print(f"-> {k} ({len(mats)} matérias)", flush=True)
            saida, med = gerar(cli, mats)
            med["nao_encontrado_nas_materias"] = checar(saida, mats) if "_erro_json" not in saida else None
            res[k] = {"medidas": med, "saida": saida, "fontes": [m["fonte"] for m in mats]}
            print("   ", med, flush=True)
            json.dump(res, open(SAIDA, "w"), ensure_ascii=False, indent=1)
