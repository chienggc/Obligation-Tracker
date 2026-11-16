"""The template mistakes that fail silently.

Django's `{# ... #}` comment is single-line only. Spread one over two lines and
it is not a comment at all — the text renders onto the page as prose. Nothing
raises, no test fails, and the page simply grows a paragraph of implementation
notes. That happened: nine of them reached the Finance and Items tabs before
anyone noticed.

`{% comment %} ... {% endcomment %}` is the form that spans lines. This keeps
the whole template tree on the right side of that distinction.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"

COMMENT = re.compile(r"\{#(.*?)#\}", re.S)


def _templates() -> list[Path]:
    found = sorted(TEMPLATES.rglob("*.html"))
    assert found, f"no templates found under {TEMPLATES}"
    return found


@pytest.mark.parametrize("path", _templates(), ids=lambda p: p.name)
def test_no_multiline_hash_comments(path: Path) -> None:
    """A `{# #}` that spans lines renders as page text; use `{% comment %}`."""
    text = path.read_text(encoding="utf-8")

    offenders = [
        text[: m.start()].count("\n") + 1
        for m in COMMENT.finditer(text)
        if "\n" in m.group(1)
    ]
    assert not offenders, (
        f"{path.name}: multi-line {{# #}} comment at line(s) "
        f"{offenders} — Django renders these as visible text. "
        f"Use {{% comment %}}...{{% endcomment %}}."
    )


@pytest.mark.parametrize("path", _templates(), ids=lambda p: p.name)
def test_every_hash_comment_closes_on_its_own_line(path: Path) -> None:
    """An unclosed `{#` makes everything after it literal, which is worse."""
    text = path.read_text(encoding="utf-8")
    unclosed = [
        number
        for number, line in enumerate(text.split("\n"), 1)
        if "{#" in line and "#}" not in line
    ]
    assert not unclosed, f"{path.name}: `{{#` with no `#}}` on line(s) {unclosed}"
