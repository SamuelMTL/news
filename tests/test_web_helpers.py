from news.web.app import highlight


def test_highlight_escapes_html_but_keeps_marks():
    out = str(highlight("a <script>x</script> \x01inflação\x02 sobe"))
    assert "<mark>inflação</mark>" in out
    assert "<script>" not in out and "&lt;script&gt;" in out
