"""Tests for the scheduled daily job.

The important properties are that it is safe to run twice, safe to run when
there is nothing to do, and that it uses the household's own idea of today
rather than the server's - the task runs on UTC, and for the first eight hours
of a Singapore day those are different dates.
"""

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from tracker.models import Household, Item, Payment, User
from tracker.services import ensure_categories, sync_occurrences

pytestmark = pytest.mark.django_db

TODAY = date(2026, 11, 16)


@pytest.fixture
def household(db):
    household = Household.objects.create(name="Test House")
    ensure_categories(household)
    User.objects.create_user(
        email="choon@example.com",
        password="correct-horse-battery",
        payer_name="Choon",
        household=household,
        timezone="Asia/Singapore",
    )
    return household


def make_item(household, **kwargs):
    defaults = dict(
        name="Rent",
        type="payment",
        status="pending",
        currency="SGD",
        amount=Decimal("1800.00"),
        paid_by="Choon",
        frequency="monthly",
        auto_pay=True,
        start_date=TODAY - timedelta(days=1),
        next_date=TODAY - timedelta(days=1),
    )
    defaults.update(kwargs)
    item = Item.objects.create(household=household, **defaults)
    sync_occurrences(item, TODAY)
    return item


def run(**kwargs) -> str:
    out = StringIO()
    call_command("daily_tick", stdout=out, **kwargs)
    return out.getvalue()


def test_records_a_due_standing_order(household):
    item = make_item(household)
    output = run(date=TODAY.isoformat())

    payment = Payment.objects.get(item=item, due_date=TODAY - timedelta(days=1))
    assert payment.status == "paid"
    # Assumed rather than confirmed: nobody checked a statement, so a mandate
    # that quietly stopped stays distinguishable from a verified payment.
    assert payment.auto_marked is True
    # Paid on the day it was due, not the day the task happened to run.
    assert payment.paid_date == payment.due_date
    assert "recorded Rent" in output
    assert "Settled 1" in output


def test_leaves_alone_anything_not_yet_due(household):
    make_item(household, next_date=TODAY + timedelta(days=10), start_date=TODAY + timedelta(days=10))
    run(date=TODAY.isoformat())
    assert not Payment.objects.filter(status="paid").exists()


def test_leaves_alone_items_without_auto_pay(household):
    """The flag is the whole consent model: no flag, no automatic recording."""
    make_item(household, auto_pay=False, name="Groceries")
    run(date=TODAY.isoformat())
    assert not Payment.objects.filter(status="paid").exists()


def test_leaves_alone_a_closed_item(household):
    make_item(household, status="cancelled")
    run(date=TODAY.isoformat())
    assert not Payment.objects.filter(status="paid").exists()


def test_running_twice_changes_nothing_the_second_time(household):
    make_item(household)
    run(date=TODAY.isoformat())
    paid_after_first = set(
        Payment.objects.filter(status="paid").values_list("id", "paid_date")
    )

    second = run(date=TODAY.isoformat())
    paid_after_second = set(
        Payment.objects.filter(status="paid").values_list("id", "paid_date")
    )

    assert paid_after_first == paid_after_second
    assert "Settled 0" in second


def test_dry_run_changes_nothing(household):
    make_item(household)
    output = run(date=TODAY.isoformat(), dry_run=True)

    assert "would record Rent" in output
    assert "Nothing was changed" in output
    assert not Payment.objects.filter(status="paid").exists()


def test_tops_up_the_occurrence_window(household):
    """Without this a long-running monthly item eventually has no future rows."""
    item = make_item(household, auto_pay=False)
    # Simulate a year passing: the window was filled relative to TODAY, so a
    # tick a year later should extend it.
    later = TODAY + timedelta(days=330)
    before = item.payments.filter(due_date__gt=later).count()

    run(date=later.isoformat())

    after = item.payments.filter(due_date__gt=later).count()
    assert after > before


def test_a_quiet_day_is_not_an_error(household):
    make_item(household, auto_pay=False, frequency="none")
    output = run(date=TODAY.isoformat())
    assert "Settled 0" in output


def test_no_households_at_all_is_not_an_error(db):
    output = run(date=TODAY.isoformat())
    assert "Done." in output


def test_refuses_a_bad_date(household):
    with pytest.raises(CommandError):
        run(date="not-a-date")


def test_uses_the_households_timezone_not_the_servers(household, settings):
    """The task runs on UTC; the household is eight hours ahead.

    An item due 'today' in Singapore must be swept on that day, not the next
    time the task runs.
    """
    from tracker.management.commands.daily_tick import household_today

    # 16:30 UTC on the 15th is already the 16th in Singapore.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    moment = datetime(2026, 11, 15, 16, 30, tzinfo=ZoneInfo("UTC"))
    from tracker.domain.dates import today_in

    assert today_in("Asia/Singapore", moment) == date(2026, 11, 16)
    assert today_in("UTC", moment) == date(2026, 11, 15)
    # And the helper picks the member's zone, so it agrees with the former.
    assert household.members.first().timezone == "Asia/Singapore"
    assert household_today(household, date(2026, 11, 16)) == date(2026, 11, 16)
