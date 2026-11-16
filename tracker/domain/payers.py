"""Who paid, and how a cost divides between people.

Deliberately a small fixed list of names rather than real user accounts. This
runs for one household, and "paid by" is a label on an item that the dashboard
and Finance view filter on. Edit :data:`PAYERS` to change the set.

The splitting maths stays in exact cents, so half of an odd amount never loses
or invents one.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Sequence

from .money import CENT, MoneyError, ZERO, to_money

CHOON = "Choon"
YASMIN = "Yasmin"

#: The two people who share this household's costs.
#:
#: This pair is what *splitting* means here - an even split is between these
#: two - so it stays a fixed list rather than growing with whoever else turns
#: up. Attribution is looser: `paid_by` may be anybody (see
#: :func:`clean_payer_name`), because "Mum paid for dinner" is a thing that
#: happens and is worth recording without making her a member of the household.
PAYERS = [CHOON, YASMIN]
PAYER_CHOICES = [(p, p) for p in PAYERS]

#: Preselected on a new item. Most entries are hers, so the form opens on it.
DEFAULT_PAYER = YASMIN

#: The sentinel the form uses for "somebody else, named below".
OTHER_PAYER = "__other__"

#: A guest name has to fit the column and not be a disguised blank.
MAX_PAYER_NAME = 40


def is_household_payer(value: object) -> bool:
    """One of the two who split costs."""
    return isinstance(value, str) and value in PAYERS


def clean_payer_name(value: object, known: Sequence[str] = ()) -> str:
    """Normalises a typed payer name, or returns "" when there is none.

    Three things, each guarding against the same failure — the same person
    ending up as two entries in every filter, which reads as though an entry
    was lost:

    * Whitespace is collapsed and trimmed, so "  Mum " is "Mum".
    * A name matching one already in use is snapped to that spelling, so
      typing "mum" after "Mum" exists does not fork the two. `known` should be
      every payer the household has recorded; the two members are always
      checked, so a bare call still catches "choon".
    * An all-lowercase name is capitalised, because "mum" in a filter pill
      looks like a mistake. Only when it is *entirely* lowercase, so "McDonald"
      and "O'Brien" are left exactly as typed.
    """
    if not isinstance(value, str):
        return ""
    name = " ".join(value.split())[:MAX_PAYER_NAME]
    if not name:
        return ""

    for candidate in list(PAYERS) + [k for k in known if k]:
        if name.casefold() == candidate.casefold():
            return candidate

    if name.islower():
        name = name.title()
    return name


@dataclass(frozen=True)
class Share:
    """One person's part of a split."""

    payer: str
    amount: Decimal

    def as_dict(self) -> dict[str, str]:
        return {"payer": self.payer, "amount": f"{self.amount:.2f}"}


def shares_from_json(raw: object) -> list[Share]:
    """Rebuilds shares from the JSON stored on an item."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise MoneyError(f"Not a list of shares: {raw!r}")
    return [
        Share(payer=str(entry["payer"]), amount=to_money(entry["amount"]))
        for entry in raw
    ]


def shares_to_json(shares: Iterable[Share]) -> list[dict[str, str]]:
    return [share.as_dict() for share in shares]


def split_evenly(amount: object, payers: Sequence[str] = tuple(PAYERS)) -> list[Share]:
    """Divides a total evenly, in exact cents.

    Any indivisible remainder goes to the earlier payers one cent at a time, so
    the shares always sum back to the original total: 10.01 between two people
    is 5.01 and 5.00, never 5.005 twice and never 5.00 twice.
    """
    if not payers:
        raise MoneyError("Cannot split between nobody")

    total = to_money(amount)
    cents = int((total / CENT).to_integral_value())
    base, remainder = divmod(abs(cents), len(payers))
    sign = -1 if cents < 0 else 1

    shares: list[Share] = []
    for index, payer in enumerate(payers):
        part = base + (1 if index < remainder else 0)
        shares.append(Share(payer=payer, amount=to_money(Decimal(sign * part) * CENT)))
    return shares


def validate_splits(amount: object, shares: Sequence[Share]) -> str | None:
    """Why these shares are not a valid division, or ``None`` when they are.

    Returns a sentence fit to show the user rather than raising, because this
    runs against form input and a half-filled form is normal, not exceptional.
    """
    if len(shares) < 2:
        return "A split needs at least two people"

    seen: set[str] = set()
    total = ZERO
    for share in shares:
        if not share.payer:
            return "Each share needs a person"
        if share.payer in seen:
            return f"{share.payer} appears more than once"
        seen.add(share.payer)
        if share.amount < ZERO:
            return "A share cannot be negative"
        total += share.amount

    expected = to_money(amount)
    if to_money(total) != expected:
        return f"The shares add up to {total:.2f}, but the total is {expected:.2f}"
    return None


def payers_of(paid_by: str | None, shares: Sequence[Share]) -> list[str]:
    """Everyone attributed to an item, split or not."""
    if shares:
        return [share.payer for share in shares]
    return [paid_by] if paid_by else []


def share_for(
    payer: str,
    amount: object,
    paid_by: str | None,
    shares: Sequence[Share],
) -> Decimal:
    """What one person owes on an item.

    The reason the Finance view can be filtered by person and still add up: a
    split row contributes only that person's half, so the two payers' totals sum
    to the unfiltered total instead of double-counting every shared cost.
    """
    if shares:
        for share in shares:
            if share.payer == payer:
                return share.amount
        return ZERO
    if paid_by == payer and amount is not None:
        return to_money(amount)
    return ZERO


def describe_shares(shares: Sequence[Share]) -> str:
    """"Choon 355.65 / Yasmin 355.65" - the breakdown shown on a split row."""
    return " / ".join(f"{s.payer} {s.amount:.2f}" for s in shares)
