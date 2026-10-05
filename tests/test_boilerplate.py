from news.boilerplate import clean_body


def test_oeste_ai_summary_block_removed_but_article_kept():
    body = ("Confira o resumo que a OESTE.IA, a IA da Revista Oeste, fez pra você\n• Ibovespa subiu 7,7%.\n• Dólar caiu.\n"
            "O Ibovespa fechou em alta de 7,7% nesta segunda.\nReceba nossas atualizações\nSegundo parágrafo.")
    assert clean_body("Revista Oeste", body) == "O Ibovespa fechou em alta de 7,7% nesta segunda.\nSegundo parágrafo."


def test_cuts_and_drops_per_source():
    assert clean_body("G1", "Texto da matéria.\nLEIA TAMBÉM:\nOutra notícia\nMais uma") == "Texto da matéria."
    assert clean_body("InfoMoney", "Publicidade\nO índice subiu.") == "O índice subiu."
    assert clean_body("CartaCapital", "Parágrafo.\nSe você valoriza o jornalismo crítico, independente.\nAssine ou contribua com o quanto puder.") == "Parágrafo."
    assert clean_body("Tecnoblog", "Texto.\n{% endif %}\nAviso de ética: ao clicar em um link de afiliado, o preço não muda.") == "Texto."
    assert clean_body("BBC News Brasil", "Título\n- Author, Fulano\n- Role, BBC\nCorpo.") == "Título\nCorpo."


def test_unknown_source_and_empty_untouched_and_idempotent():
    assert clean_body("Outra Fonte", "Publicidade\nTexto") == "Publicidade\nTexto"
    assert clean_body("G1", None) is None
    once = clean_body("InfoMoney", "Publicidade\nTexto")
    assert clean_body("InfoMoney", once) == once


def test_does_not_drop_lines_that_merely_contain_the_phrase():
    # só linhas inteiras: uma frase do texto que menciona "Publicidade" fica
    assert clean_body("InfoMoney", "A Publicidade do governo cresceu.") == "A Publicidade do governo cresceu."


def test_cut_marker_in_middle_of_long_article_keeps_content():
    lista = "\n".join(f"- Deputado estadual: Candidato número {i} (PARTIDO)." for i in range(40))
    body = "Início da matéria.\nLEIA TAMBÉM:\nVeja na lista abaixo os eleitos:\n" + lista + "\nFim."
    out = clean_body("G1", body)
    assert "LEIA TAMBÉM" not in out and "Candidato número 39" in out and out.endswith("Fim.")


def test_auto_generated_detected_from_raw_before_cleaning():
    from news.boilerplate import clean_body, is_auto_generated
    raw = "Resultado em Caeté.\nEsta reportagem foi gerada automaticamente com base nos dados do TSE."
    assert is_auto_generated(raw)
    assert not is_auto_generated(clean_body("G1", raw))  # a limpeza tira o aviso: por isso detecta no original
    assert not is_auto_generated("Reportagem normal.") and not is_auto_generated(None)
