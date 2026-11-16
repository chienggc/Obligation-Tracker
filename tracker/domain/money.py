"""Decimal-safe money.

Every amount is a ``Decimal`` quantised to two places, matching the
``DecimalField(max_digits=14, decimal_places=2)`` columns. A float never touches
an amount: ``0.1 + 0.2`` must not be allowed anywhere near someone's loan
balance, and SQLite will happily hand back a REAL if you let it.

Scale is fixed at 2, so a zero-decimal currency such as JPY displays as
"JPY 1,000.00". That is a display quirk, not a precision loss.

Rounding is half away from zero (``ROUND_HALF_UP`` in Python's terms), so 1.005
becomes 1.01 and -1.005 becomes -1.01.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable, Mapping, Sequence

MONEY_SCALE = 2
CENT = Decimal("0.01")
ZERO = Decimal("0.00")


class MoneyError(ValueError):
    """Raised for anything that is not an amount this app can store."""


def to_money(value: object) -> Decimal:
    """Parses any accepted input to a quantised Decimal.

    Accepts a Decimal, an int, or a string. A float is refused outright rather
    than silently rounded: if one has reached this function, something upstream
    has already lost precision and quietly papering over it is worse than the
    error.
    """
    if isinstance(value, float):
        raise MoneyError(
            "Refusing a float as money; pass a string or Decimal instead"
        )
    if isinstance(value, Decimal):
        candidate = value
    elif isinstance(value, int):
        candidate = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if text == "":
            raise MoneyError("Amount is empty")
        try:
            candidate = Decimal(text)
        except InvalidOperation as exc:
            raise MoneyError(f"Not a decimal amount: {value!r}") from exc
    else:
        raise MoneyError(f"Not an amount: {value!r}")

    if not candidate.is_finite():
        raise MoneyError(f"Not a finite amount: {value!r}")

    return candidate.quantize(CENT, rounding=ROUND_HALF_UP)


def money_str(value: object) -> str:
    """The canonical stored form, e.g. "1234.56"."""
    return f"{to_money(value):.2f}"


def add_money(a: object, b: object) -> Decimal:
    return to_money(to_money(a) + to_money(b))


def subtract_money(a: object, b: object) -> Decimal:
    return to_money(to_money(a) - to_money(b))


def multiply_money(amount: object, factor: int) -> Decimal:
    """Multiplies by a whole number - installment counts, never a rate."""
    if isinstance(factor, bool) or not isinstance(factor, int):
        raise MoneyError(f"Money may only be multiplied by an integer, got {factor!r}")
    return to_money(to_money(amount) * factor)


def sum_money(amounts: Iterable[object]) -> Decimal:
    """Sums a list. An empty list is 0.00, never None."""
    total = ZERO
    for amount in amounts:
        total += to_money(amount)
    return to_money(total)


def compare_money(a: object, b: object) -> int:
    left, right = to_money(a), to_money(b)
    return -1 if left < right else (1 if left > right else 0)


def is_zero(amount: object) -> bool:
    return to_money(amount) == ZERO


def is_negative(amount: object) -> bool:
    return to_money(amount) < ZERO


def sum_by_currency(rows: Sequence[Mapping[str, object]]) -> dict[str, Decimal]:
    """Totals grouped by currency.

    Currencies must never be summed together, so this returns a mapping rather
    than one figure. Anything rendering a "total" then has to decide what to do
    with more than one entry, which is the point.
    """
    totals: dict[str, Decimal] = {}
    for row in rows:
        currency = str(row["currency"])
        totals[currency] = totals.get(currency, ZERO) + to_money(row["amount"])
    return {currency: to_money(total) for currency, total in sorted(totals.items())}


def format_money(amount: object, currency: str) -> str:
    """Display form: "SGD 1,234.56".

    The code goes in front rather than a symbol, because this household deals in
    several currencies and "$" would be ambiguous between SGD, USD, AUD, NZD and
    HKD - five of the codes actually in use.
    """
    return f"{currency} {to_money(amount):,.2f}"


def describe_currency_totals(totals: Mapping[str, Decimal]) -> str:
    """Several currencies as one line: "MYR 1,150.00 · SGD 3,065.47"."""
    if not totals:
        return ""
    return " · ".join(format_money(v, k) for k, v in sorted(totals.items()))
