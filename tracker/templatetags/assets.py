"""Static files that cannot be served stale during development.

In production `DJANGO_MANIFEST_STATIC=1` hashes the filename, so a changed file
is a different URL and no browser can hold an old copy. Locally there is no
hash, the dev server sends no `Cache-Control`, and browsers then apply their
own heuristic freshness — which means an edited stylesheet can keep rendering
the previous version until somebody thinks to hard-refresh.

That cost real confusion once already: the server was sending 16,020 bytes of
CSS while the page was still using a cached 12,674. This appends the file's
modification time so the URL changes whenever the file does.
"""

from __future__ import annotations

from pathlib import Path

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@register.simple_tag
def static_v(path: str) -> str:
    """`static`, with a version query while DEBUG is on.

    A no-op in production, where hashed filenames already do this properly and
    an extra query string would only defeat some CDN caches.
    """
    url = static(path)
    if not settings.DEBUG:
        return url

    try:
        found = finders.find(path)
    except Exception:
        return url
    if not found:
        return url

    candidate = Path(found[0] if isinstance(found, (list, tuple)) else found)
    try:
        stamp = int(candidate.stat().st_mtime)
    except OSError:
        return url

    separator = "&" if "?" in url else "?"
    return f"{url}{separator}v={stamp}"
