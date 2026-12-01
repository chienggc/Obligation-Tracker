"""Template context shared by every page."""

from __future__ import annotations

from django.urls import reverse

from .domain.dates import today_in

#: The bottom tab bar on a phone, the sidebar on a desktop. Same list, two
#: shapes - see templates/base.html.
NAV = [
    ("dashboard", "Home", "home"),
    ("item_list", "Items", "list"),
    ("finance", "Finance", "chart"),
    ("settle", "Settle", "swap"),
    ("calendar", "Calendar", "calendar"),
    ("settings", "Settings", "settings"),
]


def nav(request):
    """Nav entries, and the viewer's idea of today.

    `today` is in the user's own timezone rather than the server's, because a
    due date is a calendar day: at 08:00 in Singapore a UTC server still thinks
    it is yesterday, and an item due today would render as overdue.
    """
    user = getattr(request, "user", None)
    timezone = getattr(user, "timezone", None) or "Asia/Singapore"

    path = request.path
    entries = []
    for name, label, icon in NAV:
        try:
            url = reverse(name)
        except Exception:  # a page not wired up yet must not break every page
            continue
        active = path == url if url == "/" else path.startswith(url)
        entries.append({"name": name, "label": label, "icon": icon, "url": url, "active": active})

    return {"nav_items": entries, "today": today_in(timezone)}
