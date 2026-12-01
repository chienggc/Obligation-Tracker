"""Who owes whom, and whether it has been paid back.

A split item says a cost was divided. `Item.paid_by` says who was out of
pocket. Neither alone means anything for settling up: the shares are
symmetrical, so "Yasmin owes Choon 50" is entirely a statement about who
fronted the money.

Nothing here touches Django. A debt is a function of four values - amount,
currency, who paid, and the shares - so it can be tested without a database,
which is where the arithmetic that actually matters belongs.

Two rules are worth stating because getting either wrong is invisible:

* **Currencies never meet.** An SGD debt and a MYR debt are separate, settled
  separately. Netting them would need an exchange rate nobody has recorded,
  and the answer would be wrong the next day anyway.
* **A split with no recorded payer owes nobody.** Items created before the
  payer was kept simply produce no debt, rather than guessing at one. That is
  what lets this feature start from today without rewriting any history.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Sequence

from .money import ZERO, to_money
from .payers import PAYERS, Share, is_household_payer, share_for


def counterpart(payer: str) -> str | None:
    """The other half of the splitting pair, or None if `payer` is not in it."""
    if not is_household_payer(payer):
        return None
    for candidate in PAYERS:
        if candidate != payer:
            return candidate
    return None


@dataclass(frozen=True)
class Debt:
    """One person owing another, arising from a single shared cost."""

    debtor: str
    creditor: str
    amount: Decimal
    currency: str


def debt_from(
    amount: object,
    currency: str,
    paid_by: str | None,
    shares: Sequence[Share],
) -> Debt | None:
    """What one item makes one person owe the other, or None.

    None in every case where there is genuinely nothing to settle:

    * not split - the cost is that person's own spending, not a debt;
    * no recorded payer - an item from before who-paid was kept;
    * a payer outside the pair, e.g. a guest;
    * the other person's share is zero, so they owe nothing.
    """
    if not shares or not paid_by:
        return None

    other = counterpart(paid_by)
    if other is None:
        return None

    owed = share_for(other, amount, paid_by, shares)
    if owed <= ZERO:
        return None

    return Debt(
        debtor=other,
        creditor=paid_by,
        amount=to_money(owed),
        currency=(currency or "").upper(),
    )


def summarise(debts: Iterable[Debt]) -> list[dict]:
    """One row per currency: both directions, and the net between them.

    The net is the number people actually act on. Over a few months the two
    gross figures drift into the hundreds while the difference between them
    stays small - 527.23 against 563.90 is a real example, and what is owed is
    36.67. Showing only the gross totals would make settling up look far more
    daunting than it is; showing only the net hides which costs it came from.
    So both.
    """
    first, second = PAYERS

    totals: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {first: ZERO, second: ZERO}
    )
    for debt in debts:
        if debt.debtor in totals[debt.currency]:
            totals[debt.currency][debt.debtor] += debt.amount

    rows = []
    for currency in sorted(totals):
        owed_by_first = to_money(totals[currency][first])
        owed_by_second = to_money(totals[currency][second])
        net = owed_by_first - owed_by_second

        rows.append(
            {
                "currency": currency,
                "first": first,
                "second": second,
                "owed_by_first": owed_by_first,
                "owed_by_second": owed_by_second,
                "net": to_money(abs(net)),
                "net_debtor": first if net > ZERO else second,
                "net_creditor": second if net > ZERO else first,
                "square": net == ZERO,
            }
        )
    return rows
