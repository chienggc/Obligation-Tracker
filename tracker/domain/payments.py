"""What the money is actually doing.

Money already paid and money merely expected are different things, and most of
this module exists to keep them apart. The vocabulary:

``actual``
    It has been paid. Counted in the month it was *paid*, not the month it was
    due, because that is when the money left.
``upcoming``
    Still scheduled, not yet due.
``overdue``
    Still scheduled, and the due date has passed.
``inactive``
    Skipped or cancelled. Counted nowhere.

Overdue is **derived**, never stored. The status column only ever holds
``scheduled``; comparing its due date against today is what makes a row
overdue, so it cannot go stale overnight the way a stored flag would. That is
also what lets this app work with no background worker at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .dates import month_key
from .money import ZERO, sum_by_currency, to_money

STATUS_SCHEDULED = "scheduled"
STATUS_PAID = "paid"
STATUS_OVERDUE = "overdue"
STATUS_SKIPPED = "skipped"
STATUS_CANCELLED = "cancelled"

PAYMENT_STATUSES = [
    STATUS_SCHEDULED,
    STATUS_PAID,
    STATUS_OVERDUE,
    STATUS_SKIPPED,
    STATUS_CANCELLED,
]

#: `overdue` is absent on purpose: nothing may ever write it.
PAYMENT_STATUS_CHOICES = [
    (STATUS_SCHEDULED, "Scheduled"),
    (STATUS_PAID, "Paid"),
    (STATUS_SKIPPED, "Skipped"),
    (STATUS_CANCELLED, "Cancelled"),
]

KIND_ACTUAL = "actual"
KIND_UPCOMING = "upcoming"
KIND_OVERDUE = "overdue"
KIND_INACTIVE = "inactive"


@dataclass(frozen=True)
class PaymentLike:
    """The minimum needed to reason about one occurrence."""

    due_date: date
    status: str
    amount: Decimal
    currency: str
    paid_date: date | None = None


def effective_status(due_date: date, status: str, today: date) -> str:
    """The status as a reader should see it today.

    Anything already settled keeps its own status - a paid payment does not
    become overdue because time passed.
    """
    if status != STATUS_SCHEDULED:
        return status
    return STATUS_OVERDUE if due_date < today else STATUS_SCHEDULED


def obligation_kind(due_date: date, status: str, today: date) -> str:
    status = effective_status(due_date, status, today)
    if status == STATUS_PAID:
        return KIND_ACTUAL
    if status == STATUS_SCHEDULED:
        return KIND_UPCOMING
    if status == STATUS_OVERDUE:
        return KIND_OVERDUE
    return KIND_INACTIVE


@dataclass
class MonthlyTotals:
    paid: dict[str, Decimal]
    upcoming: dict[str, Decimal]
    overdue: dict[str, Decimal]
    expected: dict[str, Decimal]
    remaining: dict[str, Decimal]
    currencies: list[str]

    @classmethod
    def empty(cls) -> "MonthlyTotals":
        return cls({}, {}, {}, {}, {}, [])


def _rows(payments: list[PaymentLike]) -> list[dict[str, object]]:
    return [{"amount": p.amount, "currency": p.currency} for p in payments]


def monthly_totals(
    payments: list[PaymentLike], month: str, today: date
) -> MonthlyTotals:
    """The three figures for one month, per currency.

    A paid occurrence lands in the month its money moved; everything else lands
    in the month it is due. Mixing those is how a dashboard ends up claiming a
    bill was paid in a month it was merely scheduled for.
    """
    paid: list[PaymentLike] = []
    upcoming: list[PaymentLike] = []
    overdue: list[PaymentLike] = []

    for payment in payments:
        kind = obligation_kind(payment.due_date, payment.status, today)

        if kind == KIND_ACTUAL:
            if payment.paid_date and month_key(payment.paid_date) == month:
                paid.append(payment)
            continue
        if kind == KIND_INACTIVE:
            continue
        if month_key(payment.due_date) != month:
            continue
        if kind == KIND_UPCOMING:
            upcoming.append(payment)
        else:
            overdue.append(payment)

    expected = sum_by_currency(_rows(paid + upcoming + overdue))
    return MonthlyTotals(
        paid=sum_by_currency(_rows(paid)),
        upcoming=sum_by_currency(_rows(upcoming)),
        overdue=sum_by_currency(_rows(overdue)),
        expected=expected,
        remaining=sum_by_currency(_rows(upcoming + overdue)),
        # Driven off `expected`, which by construction holds every currency the
        # month touches, so a template cannot iterate one bucket and miss
        # another.
        currencies=sorted(expected.keys()),
    )


def combine_totals(parts: list[MonthlyTotals]) -> MonthlyTotals:
    """Adds several months together, per currency and per bucket."""
    combined = MonthlyTotals.empty()
    for part in parts:
        for name in ("paid", "upcoming", "overdue", "expected", "remaining"):
            target: dict[str, Decimal] = getattr(combined, name)
            for currency, value in getattr(part, name).items():
                target[currency] = to_money(target.get(currency, ZERO) + value)
    combined.currencies = sorted(combined.expected.keys())
    return combined


def paid_percent(totals: MonthlyTotals, currency: str) -> int:
    """How much of the month has gone out, 0-100, for the progress bar."""
    expected = totals.expected.get(currency, ZERO)
    if expected == ZERO:
        return 0
    paid = totals.paid.get(currency, ZERO)
    return max(0, min(100, int((paid / expected) * 100)))
