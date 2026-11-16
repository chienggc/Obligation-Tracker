"""Calendar dates.

A due date is not an instant. "1 September" means the first of September
wherever the reader is, and the moment it passes through a timezone-aware
datetime on a server running somewhere else it can silently become 31 August.

Python's ``datetime.date`` carries no timezone, which is exactly right here, so
every due date, expiry date and paid date is a plain ``date``. The only place a
timezone appears is :func:`today_in`, which answers "what day is it for this
person right now".
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def today_in(timezone: str, now: datetime | None = None) -> date:
    """Today, in the given timezone.

    An unknown timezone falls back to UTC rather than raising: being a day out
    is a much smaller problem than a page that will not render at all.
    """
    moment = now or datetime.now(tz=ZoneInfo("UTC"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo("UTC"))
    try:
        return moment.astimezone(ZoneInfo(timezone)).date()
    except (ZoneInfoNotFoundError, ValueError):
        return moment.astimezone(ZoneInfo("UTC")).date()


def add_days(value: date, days: int) -> date:
    return value + timedelta(days=days)


def add_months(value: date, months: int) -> date:
    """Adds months, clamping to the end of the target month.

    31 January + 1 month is 28 February (29 in a leap year), not 3 March. That
    clamping is what makes a monthly obligation dated the 31st behave sanely all
    year round.
    """
    zero_based = value.year * 12 + (value.month - 1) + months
    year, month = divmod(zero_based, 12)
    month += 1
    return date(year, month, min(value.day, days_in_month(year, month)))


def add_years(value: date, years: int) -> date:
    """29 February + 1 year is 28 February, by the same clamping rule."""
    return add_months(value, years * 12)


def days_between(start: date, end: date) -> int:
    """Signed day count: positive when ``end`` is in the future."""
    return (end - start).days


def month_key(value: date) -> str:
    """"2026-10" - the form the Finance filters pass around."""
    return f"{value.year:04d}-{value.month:02d}"


def month_bounds(year: int, month: int) -> tuple[date, date]:
    """First and last day of the month, inclusive."""
    return date(year, month, 1), date(year, month, days_in_month(year, month))


def parse_month_key(key: str) -> tuple[int, int]:
    """"2026-10" -> (2026, 10). Raises ValueError on anything else."""
    year_text, _, month_text = key.partition("-")
    year, month = int(year_text), int(month_text)
    if not 1 <= month <= 12:
        raise ValueError(f"Not a month: {key!r}")
    return year, month


MONTH_ABBR = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]


def month_label(year: int, month: int) -> str:
    return f"{calendar.month_name[month]} {year}"


def describe_months(keys: list[str]) -> str:
    """A set of month keys as a heading.

    One month reads in full ("October 2026"); several in the same year collapse
    to abbreviations ("Sep, Oct 2026"); a span across years shows its ends.
    """
    if not keys:
        return "No months selected"
    ordered = sorted(keys)
    first_year, first_month = parse_month_key(ordered[0])
    if len(ordered) == 1:
        return month_label(first_year, first_month)

    years = {parse_month_key(k)[0] for k in ordered}
    if len(years) == 1:
        shorts = [MONTH_ABBR[parse_month_key(k)[1] - 1] for k in ordered]
        return f"{', '.join(shorts)} {first_year}"

    last_year, last_month = parse_month_key(ordered[-1])
    return f"{month_label(first_year, first_month)} – {month_label(last_year, last_month)}"
