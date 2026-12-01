"""The settle-up page, end to end.

The behaviours pinned here are the ones two people would argue about: that
settling records who said so, that it can be undone, that a double-tap does
not halve the balance twice, and that the headline figure describes the money
rather than whatever filter happens to be on.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from tracker.domain.payers import shares_to_json, split_evenly
from tracker.models import Household, Item, Settlement, User
from tracker.services import ensure_categories

pytestmark = pytest.mark.django_db

TODAY = date(2026, 12, 1)
D = Decimal


@pytest.fixture
def household(db):
    house = Household.objects.create(name="Test House")
    ensure_categories(house)
    return house


@pytest.fixture
def client_in(client, db, household):
    user = User.objects.create_user(
        email="choon@example.com",
        password="correct-horse-battery",
        username="choon",
        payer_name="Choon",
        household=household,
        currency="SGD",
    )
    client.force_login(user)
    return client


def split_item(household, name, amount, paid_by, currency="SGD", when=TODAY):
    """A shared cost somebody fronted."""
    return Item.objects.create(
        household=household,
        name=name,
        type="payment",
        status="settled",
        currency=currency,
        amount=D(amount),
        paid_by=paid_by,
        splits=shares_to_json(split_evenly(D(amount))),
        frequency="none",
        start_date=when,
        next_date=when,
    )


# --- what appears ------------------------------------------------------------


def test_a_shared_cost_shows_as_a_debt(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")
    response = client_in.get(reverse("settle"))

    assert response.status_code == 200
    rows = response.context["rows"]
    assert len(rows) == 1
    assert rows[0]["debt"].debtor == "Yasmin"
    assert rows[0]["debt"].amount == D("50.00")
    assert rows[0]["settlement"] is None


def test_an_unsplit_cost_never_appears(client_in, household):
    Item.objects.create(
        household=household, name="Lunch", type="payment", status="settled",
        currency="SGD", amount=D("12.00"), paid_by="Choon",
        frequency="none", start_date=TODAY, next_date=TODAY,
    )
    assert client_in.get(reverse("settle")).context["rows"] == []


def test_a_split_with_no_recorded_payer_never_appears(client_in, household):
    """The older items. They must be absent, not guessed at."""
    item = split_item(household, "Old dinner", "100.00", "Choon")
    Item.objects.filter(pk=item.pk).update(paid_by="")

    response = client_in.get(reverse("settle"))
    assert response.context["rows"] == []
    assert response.context["summary"] == []


# --- settling ----------------------------------------------------------------


def test_settling_records_who_said_so(client_in, household):
    item = split_item(household, "Dinner", "100.00", "Choon")
    client_in.post(reverse("settle_mark", args=[item.pk]))

    settlement = Settlement.objects.get(item=item)
    assert settlement.debtor == "Yasmin"
    assert settlement.creditor == "Choon"
    assert settlement.amount == D("50.00")
    assert settlement.currency == "SGD"
    assert settlement.settled_by.username == "choon"


def test_settling_twice_does_not_record_it_twice(client_in, household):
    """Two taps, or both of them pressing at once, must not halve the
    balance twice over."""
    item = split_item(household, "Dinner", "100.00", "Choon")
    client_in.post(reverse("settle_mark", args=[item.pk]))
    client_in.post(reverse("settle_mark", args=[item.pk]))

    assert Settlement.objects.filter(item=item).count() == 1


def test_undo_puts_it_back(client_in, household):
    item = split_item(household, "Dinner", "100.00", "Choon")
    client_in.post(reverse("settle_mark", args=[item.pk]))
    client_in.post(reverse("settle_unmark", args=[item.pk]))

    assert not Settlement.objects.filter(item=item).exists()
    rows = client_in.get(reverse("settle")).context["rows"]
    assert rows[0]["settlement"] is None


def test_settling_an_unsplit_item_is_refused(client_in, household):
    item = Item.objects.create(
        household=household, name="Lunch", type="payment", status="settled",
        currency="SGD", amount=D("12.00"), paid_by="Choon",
        frequency="none", start_date=TODAY, next_date=TODAY,
    )
    client_in.post(reverse("settle_mark", args=[item.pk]))
    assert Settlement.objects.count() == 0


def test_another_households_item_cannot_be_settled(client_in, household):
    other = Household.objects.create(name="Someone else")
    item = split_item(other, "Theirs", "100.00", "Choon")

    assert client_in.post(reverse("settle_mark", args=[item.pk])).status_code == 404
    assert Settlement.objects.count() == 0


# --- the balance -------------------------------------------------------------


def test_the_balance_counts_only_what_is_outstanding(client_in, household):
    a = split_item(household, "Dinner", "100.00", "Choon")
    split_item(household, "Taxi", "40.00", "Choon")

    summary = client_in.get(reverse("settle")).context["summary"]
    assert summary[0]["net"] == D("70.00")

    client_in.post(reverse("settle_mark", args=[a.pk]))
    summary = client_in.get(reverse("settle")).context["summary"]
    assert summary[0]["net"] == D("20.00")


def test_the_balance_ignores_the_filter(client_in, household):
    """A headline that moved when you clicked "Settled" would be describing
    the filter, not the money."""
    split_item(household, "Dinner", "100.00", "Choon")

    both = client_in.get(reverse("settle")).context["summary"]
    filtered = client_in.get(reverse("settle"), {"state": "settled"}).context["summary"]
    assert both[0]["net"] == filtered[0]["net"] == D("50.00")


def test_currencies_stay_apart(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")
    split_item(household, "Nars", "70.00", "Choon", currency="MYR")

    summary = client_in.get(reverse("settle")).context["summary"]
    assert {r["currency"]: r["net"] for r in summary} == {
        "SGD": D("50.00"),
        "MYR": D("35.00"),
    }


# --- filters -----------------------------------------------------------------


def test_filtering_by_person_shows_only_their_debts(client_in, household):
    split_item(household, "Choon paid", "100.00", "Choon")    # Yasmin owes
    split_item(household, "Yasmin paid", "60.00", "Yasmin")   # Choon owes

    rows = client_in.get(reverse("settle"), {"who": "Yasmin"}).context["rows"]
    assert [r["item"].name for r in rows] == ["Choon paid"]
    assert all(r["debt"].debtor == "Yasmin" for r in rows)


def test_filtering_by_person_is_case_insensitive(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")
    rows = client_in.get(reverse("settle"), {"who": "yasmin"}).context["rows"]
    assert len(rows) == 1


def test_pending_and_settled_filters(client_in, household):
    a = split_item(household, "Dinner", "100.00", "Choon")
    split_item(household, "Taxi", "40.00", "Choon")
    client_in.post(reverse("settle_mark", args=[a.pk]))

    pending = client_in.get(reverse("settle"), {"state": "pending"}).context["rows"]
    settled = client_in.get(reverse("settle"), {"state": "settled"}).context["rows"]
    everything = client_in.get(reverse("settle"), {"state": "all"}).context["rows"]

    assert [r["item"].name for r in pending] == ["Taxi"]
    assert [r["item"].name for r in settled] == ["Dinner"]
    assert len(everything) == 2


# --- settle all --------------------------------------------------------------


def test_settle_all_squares_one_direction_and_currency(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")      # Yasmin owes SGD
    split_item(household, "Taxi", "40.00", "Choon")         # Yasmin owes SGD
    split_item(household, "Nars", "70.00", "Choon", currency="MYR")  # Yasmin owes MYR
    split_item(household, "Flights", "60.00", "Yasmin")     # Choon owes SGD

    client_in.post(reverse("settle_all"), {"debtor": "Yasmin", "currency": "SGD"})

    settled = {s.item.name for s in Settlement.objects.all()}
    assert settled == {"Dinner", "Taxi"}

    summary = {
        r["currency"]: r
        for r in client_in.get(reverse("settle")).context["summary"]
    }
    assert summary["SGD"]["net"] == D("30.00")      # only Choon's 30 left
    assert summary["SGD"]["net_debtor"] == "Choon"
    assert summary["MYR"]["net"] == D("35.00")      # untouched


def test_settle_all_writes_one_row_per_debt(client_in, household):
    """So the list still shows which costs the payment covered."""
    split_item(household, "Dinner", "100.00", "Choon")
    split_item(household, "Taxi", "40.00", "Choon")

    client_in.post(reverse("settle_all"), {"debtor": "Yasmin", "currency": "SGD"})
    assert Settlement.objects.count() == 2


def test_settle_all_with_no_direction_does_nothing(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")
    client_in.post(reverse("settle_all"), {"debtor": "", "currency": ""})
    assert Settlement.objects.count() == 0


# --- the page itself ---------------------------------------------------------


def test_the_page_names_who_owes_whom(client_in, household):
    split_item(household, "Dinner", "100.00", "Choon")
    html = client_in.get(reverse("settle")).content.decode()
    assert "Yasmin" in html and "Choon" in html
    assert "50.00" in html


def test_settle_is_in_the_nav(client_in, household):
    html = client_in.get(reverse("settle")).content.decode()
    assert reverse("settle") in html
    assert "Settle" in html


def test_signed_out_is_redirected(client, db):
    response = client.get(reverse("settle"))
    assert response.status_code == 302
    assert "/login/" in response["Location"]
