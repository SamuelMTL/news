from datetime import timezone

from news.normalize import canonicalize_url, is_excluded, parse_date, strip_html

BBC = {"host_map": {"bbc.co.uk": "bbc.com"},
       "strip_params": ["at_medium", "at_campaign"],
       "exclude_path": ["/live/"]}


def test_bbc_tracking_and_host_collapse():
    a = canonicalize_url("https://www.bbc.co.uk/portuguese/articles/c1?at_medium=RSS&at_campaign=rss", BBC)
    b = canonicalize_url("https://www.bbc.com/portuguese/articles/c1", BBC)
    assert a == b == "https://www.bbc.com/portuguese/articles/c1"


def test_utm_fragment_and_http():
    assert canonicalize_url("http://Ex.com/a?utm_source=x&id=3#top") == "https://ex.com/a?id=3"


def test_exclude_live():
    assert is_excluded("https://www.bbc.com/portuguese/live/abc", BBC)
    assert not is_excluded("https://www.bbc.com/portuguese/articles/abc", BBC)


def test_dates_all_become_aware_utc():
    for raw in ("Tue, 09 Sep 2026 12:00:00 -0000",
                "Tue, 09 Sep 2026 09:00:00 -0300",
                "Tue, 09 Sep 2026 12:00:00 GMT"):
        d = parse_date(raw)
        assert d.tzinfo is not None and d.utcoffset().total_seconds() == 0
        assert d.hour == 12


def test_missing_or_bad_date():
    assert parse_date(None) is None
    assert parse_date("não é data") is None


def test_strip_html():
    assert strip_html('<p>Veja <a href="x">aqui</a><img src="y"/> isso &amp; aquilo</p>') == "Veja aqui isso & aquilo"


def test_unwrap_folha_redirector():
    u = "https://redir.folha.com.br/redir/online/emcimadahora/rss091/*https://www1.folha.uol.com.br/mercado/2026/10/a.shtml"
    rules = {"unwrap_after": "rss091/*"}
    assert canonicalize_url(u, rules) == "https://www1.folha.uol.com.br/mercado/2026/10/a.shtml"
    assert canonicalize_url("https://x.com/a", rules) == "https://x.com/a"


def test_strip_html_odd_tags_from_feedparser():
    raw = '<_cdata><p>Onde votar?</p> <media:content url="https://x/y.jpg" medium="image"/></_cdata>'
    assert strip_html(raw) == "Onde votar?"
