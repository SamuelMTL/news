import json, sys, re, unicodedata, warnings
warnings.filterwarnings("ignore")
exec(open("experimentos/coletar.py").read().split("# agrupamento")[0])
def norm(t): return unicodedata.normalize("NFKD", t.lower()).encode("ascii","ignore").decode()
buscas = {"flavio-eua": r"flavio.*(eua|estados unidos|passaporte|rubio|fuga|foge)|(eua|rubio).*flavio",
          "lula-reeleito": r"(lula).*(reeleic|reeleit|vitoria|vence|eleito)|reeleic.*lula",
          "zambelli": r"zambelli", "enem": r"enem", "alcolumbre": r"alcolumbre", "fachin-fake": r"fachin.*(fake|inquerito)|inquerito das fake",
          "papa": r"papa leao", "dino-financ": r"dino.*(financ|campanha)", "trump-eleicao": r"trump.*(eleic|brasil)"}
for k, rx in buscas.items():
    ach = [i for i in itens if re.search(rx, norm(i["titulo"] + " " + i["resumo"]))]
    print(f"\n## {k}: {len(ach)} itens, {len({i['fonte'] for i in ach})} fontes")
    for i in ach[:12]: print("  ", i["fonte"], "|", i["titulo"][:95])
