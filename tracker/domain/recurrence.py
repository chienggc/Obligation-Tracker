"""When does this happen next?

The frequencies resolve to a count and a unit, so "quarterly" and "every 3
months" go down exactly the same code path.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .dates import add_days, add_months, add_years

FREQUENCY_NONE = "none"
FREQUENCY_WEEKLY = "weekly"
FREQUENCY_MONTHLY = "monthly"
FREQUENCY_QUARTERLY = "quarterly"
FREQUENCY_YEARLY = "yearly"
FREQUENCY_CUSTOM = "custom"

FREQUENCIES = [
    FREQUENCY_NONE,
    FREQUENCY_WEEKLY,
    FREQUENCY_MONTHLY,
    FREQUENCY_QUARTERLY,
    FREQUENCY_YEARLY,
    FREQUENCY_CUSTOM,
]

FREQUENCY_CHOICES = [
    (FREQUENCY_NONE, "One-time"),
    (FREQUENCY_WEEKLY, "Weekly"),
    (FREQUENCY_MONTHLY, "Monthly"),
    (FREQUENCY_QUARTERLY, "Quarterly"),
    (FREQUENCY_YEARLY, "Yearly"),
    (FREQUENCY_CUSTOM, "Custom interval"),
]

INTERVAL_UNITS = ["day", "week", "month", "year"]
INTERVAL_UNIT_CHOICES = [(u, u.title() + "s") for u in INTERVAL_UNITS]

#: A hard ceiling on generated occurrences, so a bad recurrence cannot run away.
MAX_OCCURRENCES = 240


class RecurrenceError(ValueError):
    pass


@dataclass(frozen=True)
class Recurrence:
    frequency: str = FREQUENCY_NONE
    #: Only read when frequency is "custom".
    custom_interval_count: int | None = None
    custom_interval_unit: str | None = None

    @property
    def is_recurring(self) -> bool:
        return self.frequency != FREQUENCY_NONE


@dataclass(frozen=True)
class Step:
    count: int
    unit: str


def resolve_step(recurrence: Recurrence) -> Step | None:
    """Collapses any frequency to a step. ``None`` means it does not repeat."""
    frequency = recurrence.frequency
    if frequency == FREQUENCY_NONE:
        return None
    if frequency == FREQUENCY_WEEKLY:
        return Step(1, "week")
    if frequency == FREQUENCY_MONTHLY:
        return Step(1, "month")
    if frequency == FREQUENCY_QUARTERLY:
        return Step(3, "month")
    if frequency == FREQUENCY_YEARLY:
        return Step(1, "year")
    if frequency == FREQUENCY_CUSTOM:
        count = recurrence.custom_interval_count
        unit = recurrence.custom_interval_unit
        if not count or count < 1 or not unit:
            raise RecurrenceError(
                "A custom frequency needs both an interval count and a unit"
            )
        if unit not in INTERVAL_UNITS:
            raise RecurrenceError(f"Not an interval unit: {unit!r}")
        return Step(count, unit)
    raise RecurrenceError(f"Not a frequency: {frequency!r}")


def _step(value: date, count: int, unit: str) -> date:
    if unit == "day":
        return add_days(value, count)
    if unit == "week":
        return add_days(value, count * 7)
    if unit == "month":
        return add_months(value, count)
    if unit == "year":
        return add_years(value, count)
    raise RecurrenceError(f"Not an interval unit: {unit!r}")


def next_occurrence(value: date, recurrence: Recurrence) -> date | None:
    """The occurrence after ``value``."""
    resolved = resolve_step(recurrence)
    if resolved is None:
        return None
    return _step(value, resolved.count, resolved.unit)


def generate_occurrences(
    anchor: date,
    recurrence: Recurrence,
    *,
    after: date,
    until: date,
    max_count: int = MAX_OCCURRENCES,
) -> list[date]:
    """Occurrences in ``[after, until]``, measured from ``anchor``.

    Each occurrence is ``anchor + n x step`` rather than one step walked
    repeatedly, so clamping never accumulates: a 31 January anchor gives 28 Feb,
    31 Mar, 30 Apr, 31 May - not 28 Feb, 28 Mar, 28 Apr. That difference is the
    whole reason this is computed from the anchor every time.
    """
    resolved = resolve_step(recurrence)

    if resolved is None:
        # A one-off still has exactly one occurrence, if it lands in the window.
        return [anchor] if after <= anchor <= until else []

    out: list[date] = []
    n = 0
    while len(out) < max_count:
        occurrence = _step(anchor, resolved.count * n, resolved.unit)
        if occurrence > until:
            break
        if occurrence >= after:
            out.append(occurrence)

        # A step that does not advance would otherwise loop forever.
        if n > 0 and occurrence == _step(anchor, resolved.count * (n - 1), resolved.unit):
            raise RecurrenceError("Recurrence step does not advance the date")

        n += 1
        if n > max_count * 12:
            break
    return out


def advance_to(anchor: date, recurrence: Recurrence, not_before: date) -> date | None:
    """The first occurrence on or after ``not_before``.

    For an item nobody has touched for several cycles: this is what brings its
    next date back to the present without inventing history.
    """
    resolved = resolve_step(recurrence)
    if resolved is None:
        return anchor if anchor >= not_before else None

    for n in range(10_000):
        occurrence = _step(anchor, resolved.count * n, resolved.unit)
        if occurrence >= not_before:
            return occurrence
    raise RecurrenceError("Could not reach the target date within 10000 steps")


def describe_frequency(recurrence: Recurrence) -> str:
    frequency = recurrence.frequency
    if frequency == FREQUENCY_NONE:
        return "One-time"
    if frequency == FREQUENCY_WEEKLY:
        return "Every week"
    if frequency == FREQUENCY_MONTHLY:
        return "Every month"
    if frequency == FREQUENCY_QUARTERLY:
        return "Every 3 months"
    if frequency == FREQUENCY_YEARLY:
        return "Every year"
    count = recurrence.custom_interval_count or 1
    unit = recurrence.custom_interval_unit or "month"
    return f"Every {unit}" if count == 1 else f"Every {count} {unit}s"
