from datetime import datetime, timezone

from news.feed import parse_feed

NOW = datetime(2026, 9, 9, tzinfo=timezone.utc)

BBC_XML = """<?xml version="1.0"?><rss version="2.0"><channel><title>BBC</title><ttl>15</ttl>
<item><title>Ao vivo</title><link>https://www.bbc.com/portuguese/live/xyz</link>
 <guid isPermaLink="false">https://www.bbc.com/portuguese/live/xyz#0</guid></item>
<item><title>Matéria</title><description>Chamada curta</description>
 <link>https://www.bbc.co.uk/portuguese/articles/c52e?at_medium=RSS&amp;at_campaign=rss</link>
 <guid isPermaLink="false">https://www.bbc.co.uk/portuguese/articles/c52e#0</guid>
 <pubDate>Tue, 09 Sep 2026 12:00:00 GMT</pubDate></item></channel></rss>""".encode()

G1_XML = """<?xml version="1.0"?><rss version="2.0"><channel><title>G1</title>
<item><title>Notícia</title><link>https://g1.globo.com/politica/noticia/a.ghtml</link>
 <guid isPermaLink="true">https://g1.globo.com/politica/noticia/a.ghtml</guid>
 <description><![CDATA[<img src="x"/><p>Texto <b>do</b> g1</p>]]></description>
 <pubDate>Tue, 09 Sep 2026 12:00:00 -0000</pubDate></item></channel></rss>""".encode()

BBC_RULES = {"host_map": {"bbc.co.uk": "bbc.com"},
             "strip_params": ["at_medium", "at_campaign"],
             "exclude_path": ["/live/"]}


def test_bbc_drops_live_and_uses_link_not_guid():
    es = parse_feed(BBC_XML, {"canonical": "link"}, BBC_RULES, NOW)
    assert len(es) == 1
    e = es[0]
    assert e.url_canonical == "https://www.bbc.com/portuguese/articles/c52e"
    assert e.lede == "Chamada curta"
    assert e.ttl_minutes == 15


def test_bbc_guid_never_leaks_fragment_even_without_field_map():
    es = parse_feed(BBC_XML, {}, BBC_RULES, NOW)
    assert "#" not in es[0].url_canonical


def test_g1_clean_lede_and_guid_permalink():
    es = parse_feed(G1_XML, {}, {}, NOW)
    assert es[0].url_canonical == "https://g1.globo.com/politica/noticia/a.ghtml"
    assert es[0].lede == "Texto do g1"
    assert es[0].published_at.hour == 12 and not es[0].published_inferred


def test_missing_pubdate_is_inferred():
    xml = b"""<rss version="2.0"><channel><title>t</title>
    <item><title>x</title><link>https://a.com/x</link></item></channel></rss>"""
    e = parse_feed(xml, {}, {}, NOW)[0]
    assert e.published_at == NOW and e.published_inferred


def test_backoff_is_exponential_and_capped():
    from news.collector import next_interval
    assert next_interval(15, 0) == 15
    assert next_interval(15, 3) == 120
    assert next_interval(15, 30) == 24 * 60


def test_classify():
    from news.extract import classify
    assert classify(None) == "failed"
    assert classify("x" * 100) == "partial"
    assert classify("x" * 500) == "full"  # nota curta legítima não é parcial


def _ld(body):
    return '<script type="application/ld+json">' + body + '</script>'


def test_paywall_declared_reads_article_node_only():
    from news.extract import paywall_declared
    assert paywall_declared(_ld('{"@type":"NewsArticle","isAccessibleForFree":false}'))
    assert paywall_declared(_ld('{"@graph":[{"@type":"WebSite"},{"@type":["Article"],"isAccessibleForFree":"False"}]}'))
    assert not paywall_declared(_ld('{"@type":"NewsArticle","isAccessibleForFree":"True"}'))
    # `false` solto em nó que não é o artigo não conta (caso CartaCapital)
    assert not paywall_declared(_ld('{"@graph":[{"@type":"NewsArticle","isAccessibleForFree":"True"},'
                                    '{"@type":"Product","isAccessibleForFree":false}]}'))
    # nós contraditórios (True e false) = ambíguo, não declara
    assert not paywall_declared(_ld('{"@graph":[{"@type":"NewsArticle","isAccessibleForFree":"True"},'
                                    '{"@type":"NewsArticle","isAccessibleForFree":"false"}]}'))
    assert not paywall_declared("<html>sem json-ld</html>")


def test_next_data_fallback():
    from news.extract import body_from_next_data
    html = ('<html><script id="__NEXT_DATA__" type="application/json">'
            '{"props":{"pageProps":{"post":{"content":"<p>' + "Texto do artigo. " * 30 + '</p>"}}}}'
            '</script></html>')
    assert "Texto do artigo" in body_from_next_data(html)
    assert body_from_next_data("<html></html>") is None


def test_shortener_resolved_and_recanonicalized():
    import asyncio

    import httpx

    from news.collector import resolve_shorteners
    from news.feed import Entry

    def handler(req):
        return httpx.Response(301, headers={"location": "https://www.bbc.co.uk/portuguese/articles/c1?at_medium=RSS"})

    rules = {"host_map": {"bbc.co.uk": "bbc.com"}, "strip_params": ["at_medium"]}
    e = Entry("https://bbc.in/abc", "https://bbc.in/abc", "t", "", NOW, False, [])
    ok = Entry("https://a.com/x", "https://a.com/x", "t", "", NOW, False, [])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await resolve_shorteners(c, [e, ok], rules)
    asyncio.run(run())
    assert e.url_canonical == "https://www.bbc.com/portuguese/articles/c1"
    assert ok.url_canonical == "https://a.com/x"


def test_embed_text_and_vector_format():
    from news.embed import article_text, to_pgvector
    assert article_text(" Título ", " Chamada ") == "passage: Título. Chamada"
    assert article_text("Só título", "") == "passage: Só título"
    assert to_pgvector([0.5, -1.0]) == "[0.500000,-1.000000]"


def test_complete_linkage_blocks_chain_through_false_edge():
    from news.cluster import complete_linkage
    # A~B e B~C aprovados, A~C não: só o par mais forte (A,B) agrupa; C fica de fora
    groups = complete_linkage([(1, 2, 0.95), (2, 3, 0.91)])
    assert groups == [{1, 2}]
    # triângulo completo vira um grupo só
    assert complete_linkage([(1, 2, 0.95), (2, 3, 0.91), (1, 3, 0.90)]) == [{1, 2, 3}]
    # grupos independentes
    assert sorted(map(sorted, complete_linkage([(1, 2, 0.9), (3, 4, 0.9)]))) == [[1, 2], [3, 4]]
    assert complete_linkage([]) == []


def test_analysis_drops_nonliteral_quotes_and_bad_refs():
    from news.analysis import normalize, verify_quotes
    used = [{"n": 1, "text": "O governo diz que a medida é “necessária” segundo o ministro Silva."},
            {"n": 2, "text": "A oposição chama a medida de arbitrária."}]
    raw = {"consenso": [{"fato": "Medida anunciada", "fontes": [1, 2, 9]}, {"fato": "órfão", "fontes": [7]}],
           "divergencias": [{"tema": "só uma posição", "posicoes": [{"fonte": 1, "resumo": "x"}]}],
           "enquadramento": [{"fonte": 1, "lexico": ["necessária", "draconiana"], "vozes_citadas": ["ministro Silva", "ministro Inventado"]},
                             {"fonte": 5, "lexico": ["x"]}]}
    a = verify_quotes(normalize(raw, 2), used)
    assert a["consenso"] == [{"fato": "Medida anunciada", "fontes": [1, 2]}]
    assert a["divergencias"] == []                      # divergência precisa de >= 2 posições
    assert [f["fonte"] for f in a["enquadramento"]] == [1]  # fonte inexistente cai
    fr = a["enquadramento"][0]
    assert fr["lexico"] == ["necessária"] and fr["vozes_citadas"] == ["ministro Silva"]
    assert a["_descartados_nao_literais"] == 2
    assert fr["omissoes"] == []  # sem exclusivas de outras fontes, não há omissão


def test_input_hash_changes_with_articles():
    from news.analysis import input_hash
    assert input_hash([1, 2]) == input_hash([2, 1]) != input_hash([1, 2, 3])


def test_match_existing_preserves_ids_and_never_shares():
    from news.cluster import match_existing
    old = {1: 10, 2: 10, 3: 20, 4: 20}
    # grupo {1,2,5} herda 10; {3,4} herda 20; grupo novo {8,9} não herda nada
    assert match_existing([{1, 2, 5}, {3, 4}, {8, 9}], old) == [10, 20, 0]
    # a story 10 se partiu em dois grupos: só o maior fica com o id
    assert sorted(match_existing([{1, 2}, {3}], {1: 10, 2: 10, 3: 10})) == [0, 10]


def test_omissions_derived_from_exclusives_and_boilerplate_dropped():
    from news.analysis import normalize
    raw = {"exclusivas": [{"afirmacao": "Ministro cita 3 mortos", "fonte": 1},
                          {"afirmacao": "Veja os gráficos abaixo", "fonte": 2}],
           "enquadramento": [{"fonte": 1, "lexico": ["x " * 7]}, {"fonte": 2, "lexico": ["ok"]}]}
    a = normalize(raw, 2)
    assert [e["fonte"] for e in a["exclusivas"]] == [1]          # lixo de navegação removido
    by = {f["fonte"]: f for f in a["enquadramento"]}
    assert by[2]["omissoes"] == ["Ministro cita 3 mortos"]       # 2 omite o que só 1 traz
    assert by[1]["omissoes"] == []
    assert by[1]["lexico"] == []                                 # >6 palavras: parece título/trecho longo


def test_exclusive_already_in_other_text_is_dropped_and_fake_divergence_removed():
    from news.analysis import claim_in_text, is_fake_divergence, normalize
    folha = "Flávio Bolsonaro vence em 16 capitais e Lula leva 11. Boa Vista teve 73,38% dos votos."
    oeste = "O senador Flávio venceu 16 capitais; Em Vitória, Flávio obteve 49,44% contra 41,58% de Lula."
    assert claim_in_text("Flávio Bolsonaro venceu em 16 capitais", folha)
    assert not claim_in_text("Em Vitória, Flávio obteve 49,44% contra 41,58% de Lula", folha)
    raw = {"exclusivas": [{"afirmacao": "Flávio Bolsonaro venceu em 16 capitais", "fonte": 2},
                          {"afirmacao": "Em Vitória, Flávio obteve 49,44% contra 41,58% de Lula", "fonte": 2}],
           "enquadramento": [{"fonte": 1}, {"fonte": 2}]}
    a = normalize(raw, 2, {1: folha, 2: oeste})
    assert [e["afirmacao"][:10] for e in a["exclusivas"]] == ["Em Vitória"]
    assert {f["fonte"]: f["omissoes"] for f in a["enquadramento"]}[1] == ["Em Vitória, Flávio obteve 49,44% contra 41,58% de Lula"]
    fake = {"posicoes": [{"fonte": 1, "resumo": "Lula 46,58% contra 42,13%, com detalhes"},
                         {"fonte": 2, "resumo": "Lula 46,58% contra 42,13%"}]}
    real = {"posicoes": [{"fonte": 1, "resumo": "Houve 3 mortos"}, {"fonte": 2, "resumo": "Houve 5 mortos"}]}
    assert is_fake_divergence(fake) and not is_fake_divergence(real)


def test_simhash_and_republication_detection():
    from datetime import datetime, timedelta, timezone
    from news.simhash import find_republications, hamming, simhash, to_signed, to_unsigned
    base = ("O presidente avalia anunciar o vice como ministro da Fazenda em um eventual novo mandato "
            "para reforçar suas credenciais junto ao mercado financeiro e atrair apoio político. ") * 6
    copia = "Publicidade " + base
    outra = ("Chuvas fortes atingem o litoral e deixam milhares de moradores sem energia elétrica em várias "
             "cidades, segundo a defesa civil, que mantém equipes de prontidão durante toda a madrugada. ") * 6
    h1, h2, h3 = simhash(base), simhash(copia), simhash(outra)
    assert hamming(h1, h2) <= 12 < hamming(h1, h3)
    assert to_unsigned(to_signed(h1)) == h1 and simhash("curto") is None
    t0 = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)
    mk = lambda i, src, dt, h, body: {"id": i, "source_id": src, "published_at": t0 + timedelta(hours=dt),
                                      "simhash": to_signed(h) if h else None, "body": body}
    items = [mk(1, 10, 0, h1, base), mk(2, 20, 1, h2, copia), mk(3, 30, 2, h3, outra), mk(4, 40, 3, None, "")]
    assert find_republications(items) == {2: 1}                       # 2 copia 1; 3 é outro texto; 4 sem hash fica de fora
    assert find_republications([mk(1, 10, 0, h1, base), mk(2, 10, 1, h2, copia)]) == {}  # mesma fonte não conta
