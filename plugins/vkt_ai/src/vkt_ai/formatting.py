"""Конвертация стандартного Markdown из ответов LLM в HTML для VK Teams.

VK Teams поддерживает ``parse_mode="HTML"`` (``<b>``, ``<i>``, ``<s>``,
``<code>``, ``<pre>``, ``<a href="...">``). В отличие от ``MarkdownV2``,
HTML не ломается на неэкранированных точках, дефисах и скобках, которые
модели регулярно оставляют в обычном тексте.
"""

from __future__ import annotations

import html
import re

_FENCED_CODE_RE = re.compile(r"```(?:[^\n`]*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__", re.DOTALL)
_STRIKE_RE = re.compile(r"~~(.+?)~~", re.DOTALL)
_ITALIC_RE = re.compile(r"(?<!\w)\*([^\s*](?:[^*\n]*[^\s*])?)\*(?!\w)")


def markdown_to_html(text: str) -> str:
    """Преобразовать базовый Markdown ответа модели в безопасный HTML VK Teams."""
    if not text:
        return ""

    placeholders: list[str] = []

    def _stash(rendered: str) -> str:
        idx = len(placeholders)
        placeholders.append(rendered)
        return f"\x00PH{idx}\x00"

    # 1. Выносим блоки кода и инлайн-код до экранирования и разбора разметки.
    work = _FENCED_CODE_RE.sub(
        lambda m: _stash(f"<pre><code>{html.escape(m.group(1).strip())}</code></pre>"),
        text,
    )
    work = _INLINE_CODE_RE.sub(
        lambda m: _stash(f"<code>{html.escape(m.group(1))}</code>"),
        work,
    )

    # 2. Экранируем спецсимволы HTML в обычном тексте.
    work = html.escape(work, quote=False)

    # 3. Ссылки, заголовки, жирный, зачёркнутый, курсив.
    work = _LINK_RE.sub(
        lambda m: _stash(
            f'<a href="{m.group(2).replace(chr(34), "&quot;")}">{m.group(1)}</a>'
        ),
        work,
    )
    work = _HEADING_RE.sub(r"<b>\1</b>", work)
    work = _BOLD_RE.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", work)
    work = _STRIKE_RE.sub(r"<s>\1</s>", work)
    work = _ITALIC_RE.sub(r"<i>\1</i>", work)

    # 4. Возвращаем сохранённые фрагменты в обратном порядке (чтобы
    # вложенные плейсхолдеры вроде `[`id`](url)` разворачивались корректно).
    for idx in range(len(placeholders) - 1, -1, -1):
        work = work.replace(f"\x00PH{idx}\x00", placeholders[idx])

    return work
