"""Тесты конвертации Markdown-ответов агента в HTML для VK Teams."""

from __future__ import annotations

from vkt_ai.formatting import markdown_to_html


def test_bold_italic_strike_and_headings() -> None:
    src = "## Роли\n**Важно**: *курсив* и ~~старое~~"
    assert (
        markdown_to_html(src)
        == "<b>Роли</b>\n<b>Важно</b>: <i>курсив</i> и <s>старое</s>"
    )


def test_code_and_html_escaping() -> None:
    src = "Проверь `<tag>` и a < b:\n```python\nx = a < b\n```"
    out = markdown_to_html(src)
    assert "<code>&lt;tag&gt;</code>" in out
    assert "a &lt; b:" in out
    assert "<pre><code>x = a &lt; b</code></pre>" in out


def test_links_preserved() -> None:
    src = "Смотри [документацию](https://example.com/a?x=1&y=2)"
    assert (
        markdown_to_html(src)
        == 'Смотри <a href="https://example.com/a?x=1&amp;y=2">документацию</a>'
    )


def test_inline_code_inside_link() -> None:
    src = "Открой [`id`](https://example.com)"
    assert (
        markdown_to_html(src)
        == 'Открой <a href="https://example.com"><code>id</code></a>'
    )
