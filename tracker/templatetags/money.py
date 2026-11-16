"""Template filters for amounts and dates."""

from __future__ import annotations

from django import template

from tracker.domain.money import ZERO, describe_currency_totals, format_money, to_money

register = template.Library()


@register.filter(name="money")
def money(amount, currency="SGD") -> str:
    """"SGD 1,234.56" - the code in front, never a bare symbol.

    This household deals in several currencies and "$" is ambiguous between
    SGD, USD, AUD, NZD and HKD, five of the codes actually in use.
    """
    if amount is None:
        return ""
    return format_money(amount, currency)


@register.filter(name="plain")
def plain(amount) -> str:
    """Just the figure, grouped: "1,234.56"."""
    if amount is None:
        return ""
    return f"{to_money(amount):,.2f}"


@register.filter(name="totals")
def totals(mapping) -> str:
    """A per-currency mapping as one line: "MYR 1,150.00 · SGD 3,065.47"."""
    return describe_currency_totals(mapping or {})


@register.filter(name="is_positive")
def is_positive(amount) -> bool:
    return amount is not None and to_money(amount) > ZERO


@register.filter(name="get")
def get(mapping, key):
    """Dictionary lookup by a variable key, which Django templates cannot do."""
    if hasattr(mapping, "get"):
        return mapping.get(key)
    return None
