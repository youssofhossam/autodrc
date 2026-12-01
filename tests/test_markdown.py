from __future__ import annotations

from autodrc.app.gui.markdown import render_markdown


def test_untrusted_html_is_escaped() -> None:
    markdown = (
        "<script>alert('x')</script> & <b>no</b>\n\n"
        "[docs](https://example.com/docs) and [bad](javascript:alert(1))"
    )

    html = render_markdown(markdown)

    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "&amp;" in html
    assert 'href="https://example.com/docs"' in html
    assert "javascript:" in html  # shown as text, not a link
    assert 'href="javascript:' not in html
