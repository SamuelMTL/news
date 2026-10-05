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
    assert classify(None, None, 0) == "failed"
    assert classify("x" * 100, None, 0) == "partial"
    assert classify("x" * 1000, 2000, 5) == "full"
    assert classify("x" * 300, 2000, 50) == "paywalled"
