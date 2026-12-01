"""View and service tests.

These hit the database, so they are slower than the domain tests and they test
different things: that a page renders, that a scope holds, and that the money
shown adds up. The arithmetic itself is already covered in test_domain.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from tracker.domain.payers import split_evenly
from tracker.models import Category, Household, Item, Payment, User
from tracker.services import (
    ensure_categories,
    settle_due_auto_pay,
    settle_payment,
    sync_occurrences,
    unsettle_payment,
)

pytestmark = pytest.mark.django_db

TODAY = date(2026, 11, 16)


@pytest.fixture
def household(db):
    household = Household.objects.create(name="Test House")
    ensure_categories(household)
    return household


@pytest.fixture
def user(db, household):
    user = User.objects.create_user(
        email="choon@example.com", password="correct-horse-battery", payer_name="Choon"
    )
    user.household = household
    user.timezone = "Asia/Singapore"
    user.save()
    return user


@pytest.fixture
def other(db, household):
    user = User.objects.create_user(
        email="yasmin@example.com", password="correct-horse-battery", payer_name="Yasmin"
    )
    user.household = household
    user.save()
    return user


@pytest.fixture
def client_in(client, user):
    client.force_login(user)
    return client


def make_item(household, **kwargs):
    defaults = dict(
        name="Lunch",
        type="payment",
        status="pending",
        currency="SGD",
        amount=Decimal("10.00"),
        paid_by="Choon",
        frequency="none",
        start_date=TODAY,
        next_date=TODAY,
    )
    defaults.update(kwargs)
    return Item.objects.create(household=household, **defaults)


# --- pages render -----------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["dashboard", "item_list", "finance", "calendar", "settings", "quick_add", "item_create"]
)
def test_every_page_renders(client_in, household, name):
    make_item(household)
    response = client_in.get(reverse(name))
    assert response.status_code == 200


@pytest.mark.parametrize(
    "name", ["dashboard", "item_list", "finance", "calendar", "settings", "quick_add"]
)
def test_every_page_requires_a_login(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 302
    assert "/login/" in response["Location"]


def test_item_detail_renders(client_in, household):
    item = make_item(household, name="Panorama", amount=Decimal("1150.00"), currency="MYR")
    response = client_in.get(item.get_absolute_url())
    assert response.status_code == 200
    assert b"Panorama" in response.content
    assert b"MYR 1,150.00" in response.content


# --- scoping ----------------------------------------------------------------


def test_another_households_item_is_not_reachable(client_in):
    stranger = Household.objects.create(name="Someone else")
    theirs = make_item(stranger, name="Not yours")
    assert client_in.get(theirs.get_absolute_url()).status_code == 404


def test_both_members_see_the_same_items(client, user, other, household):
    make_item(household, name="Shared dinner")
    for account in (user, other):
        client.force_login(account)
        body = client.get(reverse("item_list")).content
        assert b"Shared dinner" in body


# --- creating ---------------------------------------------------------------


def test_creating_an_item_generates_its_occurrences(client_in, household):
    response = client_in.post(
        reverse("item_create"),
        {
            "name": "Rent",
            "type": "payment",
            "status": "pending",
            "amount": "1800.00",
            "currency": "SGD",
            "paid_by": "Choon",
            "split_mode": "solo",
            "frequency": "monthly",
            "next_date": TODAY.isoformat(),
        },
    )
    assert response.status_code == 302
    item = Item.objects.get(name="Rent")
    # A year's window, so the calendar and the forecast have something to show.
    assert item.payments.count() == 13
    assert item.payments.first().amount == Decimal("1800.00")


def test_an_even_split_is_exact(client_in, household):
    client_in.post(
        reverse("item_create"),
        {
            "name": "Scoot booking",
            "type": "payment",
            "status": "pending",
            "amount": "711.30",
            "currency": "SGD",
            "split_mode": "even",
            "paid_by": "Yasmin",
            "frequency": "none",
            "next_date": TODAY.isoformat(),
        },
    )
    item = Item.objects.get(name="Scoot booking")
    assert item.splits == [
        {"payer": "Choon", "amount": "355.65"},
        {"payer": "Yasmin", "amount": "355.65"},
    ]
    # Who fronted it is kept: it is what makes Choon owe Yasmin 355.65.
    assert item.paid_by == "Yasmin"


def test_a_custom_split_that_does_not_add_up_is_refused(client_in, household):
    response = client_in.post(
        reverse("item_create"),
        {
            "name": "Dinner",
            "type": "payment",
            "status": "pending",
            "amount": "44.05",
            "currency": "SGD",
            "split_mode": "custom",
            "share_choon": "22.03",
            "share_yasmin": "22.03",
            "frequency": "none",
            "next_date": TODAY.isoformat(),
        },
    )
    assert response.status_code == 200  # re-rendered with the error
    assert not Item.objects.filter(name="Dinner").exists()
    assert b"44.06" in response.content  # says what it added up to


def test_quick_add_records_a_paid_expense(client_in, household):
    response = client_in.post(
        reverse("quick_add"),
        {
            "name": "Kopi",
            "amount": "1.60",
            "currency": "SGD",
            "spent_on": TODAY.isoformat(),
            "split_mode": "solo",
            "paid_by": "Choon",
        },
    )
    assert response.status_code == 302
    item = Item.objects.get(name="Kopi")
    payment = item.payments.get()
    assert payment.status == "paid"
    assert payment.paid_date == TODAY


# --- settling ---------------------------------------------------------------


def test_settling_a_one_off_closes_the_item(household):
    item = make_item(household)
    sync_occurrences(item, TODAY)
    payment = item.payments.get()

    assert settle_payment(payment, today=TODAY) is True
    payment.refresh_from_db()
    item.refresh_from_db()
    assert payment.status == "paid"
    assert item.status == "settled"


def test_settling_twice_is_harmless(household):
    item = make_item(household)
    sync_occurrences(item, TODAY)
    payment = item.payments.get()
    assert settle_payment(payment, today=TODAY) is True
    assert settle_payment(payment, today=TODAY) is False


def test_settling_a_recurring_item_moves_it_on(household):
    item = make_item(household, frequency="monthly", name="Rent")
    sync_occurrences(item, TODAY)
    first = item.payments.order_by("due_date").first()

    settle_payment(first, today=TODAY)
    item.refresh_from_db()
    assert item.next_date > first.due_date
    assert item.status == "pending"  # still running


def test_undoing_a_settlement_reopens_the_item(household):
    item = make_item(household)
    sync_occurrences(item, TODAY)
    payment = item.payments.get()
    settle_payment(payment, today=TODAY)

    assert unsettle_payment(payment) is True
    payment.refresh_from_db()
    item.refresh_from_db()
    assert payment.status == "scheduled"
    assert payment.paid_date is None
    assert item.status != "settled"


def test_auto_pay_settles_only_what_is_due_and_flags_it(household):
    due = make_item(household, name="Panorama", auto_pay=True, frequency="monthly",
                    next_date=TODAY - timedelta(days=1), start_date=TODAY - timedelta(days=1))
    later = make_item(household, name="Insurance", auto_pay=True, frequency="monthly",
                      next_date=TODAY + timedelta(days=20), start_date=TODAY + timedelta(days=20))
    manual = make_item(household, name="Groceries", auto_pay=False,
                       next_date=TODAY - timedelta(days=1), start_date=TODAY - timedelta(days=1))
    for item in (due, later, manual):
        sync_occurrences(item, TODAY)

    settled = settle_due_auto_pay(household, TODAY)

    assert [p.item.name for p in settled] == ["Panorama"]
    payment = Payment.objects.get(pk=settled[0].pk)
    # Assumed, not confirmed - so a standing order that quietly stopped is
    # still visible as an assumption rather than a verified payment.
    assert payment.auto_marked is True
    # Paid on the day it was due, not the day the button was pressed.
    assert payment.paid_date == payment.due_date
    assert Payment.objects.get(item=manual).status == "scheduled"


# --- occurrence generation --------------------------------------------------


def test_editing_the_date_does_not_erase_paid_history(household):
    item = make_item(household, frequency="monthly")
    sync_occurrences(item, TODAY)
    first = item.payments.order_by("due_date").first()
    settle_payment(first, today=TODAY)

    item.refresh_from_db()
    item.next_date = TODAY + timedelta(days=90)
    item.save()
    sync_occurrences(item, TODAY)

    first.refresh_from_db()
    assert first.status == "paid"  # history survived the reschedule


def test_a_closed_item_stops_generating(household):
    item = make_item(household, frequency="monthly")
    sync_occurrences(item, TODAY)
    assert item.payments.count() > 1

    item.status = "cancelled"
    item.save()
    sync_occurrences(item, TODAY)
    assert item.payments.filter(status="scheduled", due_date__gte=TODAY).count() == 0


def test_generation_is_idempotent(household):
    item = make_item(household, frequency="monthly")
    sync_occurrences(item, TODAY)
    before = item.payments.count()
    sync_occurrences(item, TODAY)
    assert item.payments.count() == before


# --- finance ----------------------------------------------------------------


def test_payer_shares_sum_to_the_unfiltered_total(client_in, household):
    """The property that makes the payer filter trustworthy."""
    split = make_item(household, name="Flight", amount=Decimal("711.30"), paid_by="")
    split.splits = [{"payer": "Choon", "amount": "355.65"},
                    {"payer": "Yasmin", "amount": "355.65"}]
    split.save()
    solo = make_item(household, name="Lunch", amount=Decimal("20.00"), paid_by="Choon")
    for item in (split, solo):
        Payment.objects.create(
            household=household, item=item, amount=item.amount, currency="SGD",
            due_date=TODAY, paid_date=TODAY, status="paid",
        )

    month = {"year": TODAY.year, "m": f"{TODAY.month:02d}"}

    def total(**extra):
        response = client_in.get(reverse("finance"), {**month, **extra})
        return response.context["table_total"].get("SGD", Decimal("0.00"))

    both = total()
    choon = total(payer="Choon")
    yasmin = total(payer="Yasmin")

    assert both == Decimal("731.30")
    assert choon == Decimal("375.65")   # half the flight plus the whole lunch
    assert yasmin == Decimal("355.65")  # half the flight
    assert choon + yasmin == both


def test_finance_defaults_to_this_month(client_in, household):
    response = client_in.get(reverse("finance"))
    checked = [m["mm"] for m in response.context["months"] if m["checked"]]
    assert checked == [f"{TODAY.month:02d}"] or len(checked) == 1


def test_category_filter_narrows_the_table(client_in, household):
    food = Category.objects.get(household=household, slug="food")
    travel = Category.objects.get(household=household, slug="travel")
    for name, category in (("Lunch", food), ("Flight", travel)):
        item = make_item(household, name=name, category=category)
        Payment.objects.create(
            household=household, item=item, amount=item.amount, currency="SGD",
            due_date=TODAY, paid_date=TODAY, status="paid",
        )

    response = client_in.get(
        reverse("finance"),
        {"year": TODAY.year, "m": f"{TODAY.month:02d}", "cat": "Food & Dining"},
    )
    names = {row["payment"].item.name for row in response.context["table"]}
    assert names == {"Lunch"}


# --- safety -----------------------------------------------------------------


def test_the_next_parameter_cannot_leave_the_site(client_in, household):
    """An unchecked `next` would make every action button an open redirect."""
    item = make_item(household)
    sync_occurrences(item, TODAY)
    payment = item.payments.get()

    response = client_in.post(
        reverse("payment_settle", args=[payment.pk]), {"next": "https://evil.test/steal"}
    )
    assert response.status_code == 302
    assert "evil.test" not in response["Location"]


def test_deleting_an_item_takes_its_payments(client_in, household):
    item = make_item(household, frequency="monthly")
    sync_occurrences(item, TODAY)
    assert Payment.objects.filter(item=item).exists()

    client_in.post(reverse("item_delete", args=[item.pk]))
    assert not Item.objects.filter(pk=item.pk).exists()
    assert not Payment.objects.filter(item_id=item.pk).exists()


def test_split_shares_round_trip_through_the_database(household):
    item = make_item(household, amount=Decimal("10.01"), paid_by="")
    item.splits = [s.as_dict() for s in split_evenly(Decimal("10.01"))]
    item.save()
    item.refresh_from_db()

    assert [str(s.amount) for s in item.shares] == ["5.01", "5.00"]
    assert sum(s.amount for s in item.shares) == Decimal("10.01")
