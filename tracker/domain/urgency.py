"""How pressing is this item?

One value per item, derived from its dates every time it is read. Nothing is
stored, so nothing goes stale overnight - which is what lets the whole app run
without a background job telling it what has become urgent.
"""

from __future__ import annotations

from datetime import date

from .dates import days_between
from .item_types import CLOSED_STATUSES, is_expiry_driven

SETTLED = "settled"
NORMAL = "normal"
UPCOMING = "upcoming"
ATTENTION = "attention"
URGENT = "urgent"
CRITICAL = "critical"
OVERDUE = "overdue"

URGENCY_RANK = {
    SETTLED: -1,
    NORMAL: 0,
    UPCOMING: 1,
    ATTENTION: 2,
    URGENT: 3,
    CRITICAL: 4,
    OVERDUE: 5,
}

#: Bands for a payment due date.
DUE_ATTENTION_DAYS = 30
DUE_URGENT_DAYS = 7
DUE_CRITICAL_DAYS = 1

#: Bands for an expiry, deliberately far wider.
#:
#: A passport 90 days out deserves a gentle nudge; a mortgage payment 90 days
#: out is simply not news yet. Renewing a passport takes weeks, paying a bill
#: takes minutes, so the two cannot share a scale.
EXPIRY_ATTENTION_DAYS = 90
EXPIRY_URGENT_DAYS = 30
EXPIRY_CRITICAL_DAYS = 7

#: Three severity buckets, for colour and for sorting in the UI.
SEVERITY_NORMAL = "normal"
SEVERITY_WARNING = "warning"
SEVERITY_CRITICAL = "critical"


def due_urgency(due_date: date, today: date) -> str:
    days = days_between(today, due_date)
    if days < 0:
        return OVERDUE
    if days <= DUE_CRITICAL_DAYS:
        return CRITICAL
    if days <= DUE_URGENT_DAYS:
        return URGENT
    if days <= DUE_ATTENTION_DAYS:
        return ATTENTION
    return NORMAL


def expiry_urgency(expiry_date: date, today: date) -> str:
    days = days_between(today, expiry_date)
    if days < 0:
        return OVERDUE
    if days <= EXPIRY_CRITICAL_DAYS:
        return CRITICAL
    if days <= EXPIRY_URGENT_DAYS:
        return URGENT
    if days <= EXPIRY_ATTENTION_DAYS:
        return ATTENTION
    return NORMAL


def item_urgency(
    *,
    status: str,
    item_type: str,
    next_date: date | None,
    expiry_date: date | None,
    today: date,
) -> str:
    """The single urgency for an item.

    An item can have both a due date and an expiry - car insurance has a premium
    and a renewal. The more pressing of the two wins, because that is the one
    the reader has to deal with first.
    """
    if status in CLOSED_STATUSES:
        return SETTLED

    candidates: list[str] = []
    if next_date is not None:
        candidates.append(due_urgency(next_date, today))
    if expiry_date is not None:
        candidates.append(expiry_urgency(expiry_date, today))

    if not candidates:
        return NORMAL
    return max(candidates, key=lambda u: URGENCY_RANK[u])


def severity_of(urgency: str) -> str:
    """Collapses urgency to the three levels the UI actually colours."""
    if urgency in (OVERDUE, CRITICAL):
        return SEVERITY_CRITICAL
    if urgency in (URGENT, ATTENTION):
        return SEVERITY_WARNING
    return SEVERITY_NORMAL


def describe_timing(target: date, today: date, *, expiring: bool = False) -> str:
    """A human phrase for how far off something is.

    Reads as a statement about the thing, not a countdown: "Due today",
    "3 days late", "Expires in 2 months".
    """
    days = days_between(today, target)
    verb = "Expires" if expiring else "Due"

    if days == 0:
        return f"{verb} today"
    if days == 1:
        return f"{verb} tomorrow"
    if days == -1:
        return "Expired yesterday" if expiring else "1 day late"
    if days < 0:
        late = abs(days)
        if expiring:
            return f"Expired {late} days ago"
        return f"{late} days late"
    if days < 31:
        return f"{verb} in {days} days"

    months = round(days / 30)
    if months <= 1:
        return f"{verb} in a month"
    if months < 12:
        return f"{verb} in {months} months"
    years = round(days / 365)
    return f"{verb} in a year" if years <= 1 else f"{verb} in {years} years"
