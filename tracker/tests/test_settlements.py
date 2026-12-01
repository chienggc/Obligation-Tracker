"""Who owes whom.

The arithmetic is pure, so most of this needs no database. That matters here
more than usual: a wrong balance is invisible. The item still looks right, the
shares still add up, and the only symptom is two people disagreeing about
money months later.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from tracker.domain.payers import Share, split_evenly
from tracker.domain.settlements import Debt, counterpart, debt_from, summarise

D = Decimal


# --- what one item makes somebody owe ---------------------------------------


def test_the_other_person_owes_their_share():
    """Choon pays 100 split evenly -> Yasmin owes 50, not Choon."""
    debt = debt_from(D("100.00"), "SGD", "Choon", split_evenly(D("100.00")))
    assert debt == Debt(debtor="Yasmin", creditor="Choon", amount=D("50.00"), currency="SGD")


def test_the_debt_reverses_with_the_payer():
    debt = debt_from(D("100.00"), "SGD", "Yasmin", split_evenly(D("100.00")))
    assert debt.debtor == "Choon"
    assert debt.creditor == "Yasmin"


def test_an_uneven_split_owes_the_recorded_share():
    """111.18 paid by Choon, Yasmin's share 71.18."""
    shares = [Share("Choon", D("40.00")), Share("Yasmin", D("71.18"))]
    debt = debt_from(D("111.18"), "SGD", "Choon", shares)
    assert debt.amount == D("71.18")


def test_a_share_of_the_whole_amount_is_owed_in_full():
    """Choon pays 42 for something entirely Yasmin's."""
    shares = [Share("Choon", D("0.00")), Share("Yasmin", D("42.00"))]
    debt = debt_from(D("42.00"), "SGD", "Choon", shares)
    assert debt.amount == D("42.00")


def test_an_odd_amount_still_owes_a_whole_number_of_cents():
    """10.01 halved is 5.01 and 5.00, never 5.005."""
    debt = debt_from(D("10.01"), "SGD", "Choon", split_evenly(D("10.01")))
    assert debt.amount == D("5.00")


# --- and the cases that owe nothing at all ----------------------------------


def test_an_unsplit_cost_is_not_a_debt():
    """It is simply that person's own spending."""
    assert debt_from(D("20.00"), "SGD", "Choon", []) is None


def test_a_split_with_no_recorded_payer_owes_nobody():
    """Items from before the payer was kept. This is what lets the feature
    start from today without inventing history."""
    assert debt_from(D("100.00"), "SGD", "", split_evenly(D("100.00"))) is None


def test_a_guest_payer_owes_nobody():
    """A split is between the pair; a guest paying is a different thing."""
    assert debt_from(D("100.00"), "SGD", "Mum", split_evenly(D("100.00"))) is None


def test_a_zero_share_is_not_a_debt():
    """Yasmin pays, and the whole cost is hers: Choon owes nothing."""
    shares = [Share("Choon", D("0.00")), Share("Yasmin", D("30.00"))]
    assert debt_from(D("30.00"), "SGD", "Yasmin", shares) is None


def test_counterpart():
    assert counterpart("Choon") == "Yasmin"
    assert counterpart("Yasmin") == "Choon"
    assert counterpart("Mum") is None


# --- the balance ------------------------------------------------------------


def debt(debtor, amount, currency="SGD"):
    creditor = counterpart(debtor)
    return Debt(debtor=debtor, creditor=creditor, amount=D(amount), currency=currency)


def test_one_line_per_currency_and_they_never_mix():
    """An SGD debt and a MYR debt are separate debts, settled separately.

    Netting them would need an exchange rate nobody recorded, and the answer
    would be wrong tomorrow anyway.
    """
    rows = summarise([debt("Yasmin", "50.00"), debt("Choon", "721.98", "MYR")])
    assert [r["currency"] for r in rows] == ["MYR", "SGD"]

    myr = next(r for r in rows if r["currency"] == "MYR")
    sgd = next(r for r in rows if r["currency"] == "SGD")
    assert myr["net"] == D("721.98")
    assert sgd["net"] == D("50.00")


def test_opposite_debts_net_off():
    """527.23 against 563.90 is 36.67 owed, which is the number people act on."""
    rows = summarise([debt("Yasmin", "527.23"), debt("Choon", "563.90")])
    row = rows[0]
    assert row["net"] == D("36.67")
    assert row["net_debtor"] == "Choon"
    assert row["net_creditor"] == "Yasmin"
    # Both gross figures survive, so the net is not a number from nowhere.
    assert row["owed_by_first"] == D("563.90")      # Choon
    assert row["owed_by_second"] == D("527.23")     # Yasmin


def test_equal_debts_are_square():
    rows = summarise([debt("Yasmin", "30.00"), debt("Choon", "30.00")])
    assert rows[0]["square"] is True
    assert rows[0]["net"] == D("0.00")


def test_many_debts_in_one_direction_add_up():
    rows = summarise([debt("Yasmin", "10.65"), debt("Yasmin", "20.25"), debt("Yasmin", "9.65")])
    assert rows[0]["net"] == D("40.55")
    assert rows[0]["net_debtor"] == "Yasmin"


def test_no_debts_is_no_rows():
    assert summarise([]) == []
