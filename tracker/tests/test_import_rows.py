"""Backfilling expenses recorded outside the app.

The rules here were read off real data, and two of them are the kind that
look like rounding trivia until they silently corrupt a total:

* a source that divides 38.95 in half writes 19.475 twice, which is not money;
* a written-down share is the share of the person who did NOT pay.

Both are pinned below, because a wrong split is invisible - the item still
looks right, and only the month's "who owes what" comes out wrong.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tracker.models import Category, Household, Item, Payment, User
from tracker.services import ensure_categories

pytestmark = pytest.mark.django_db


@pytest.fixture
def household(db):
    house = Household.objects.create(name="Test House")
    ensure_categories(house)
    # Two of these are categories the household added by hand rather than
    # defaults, and the real backfill uses them.
    for name in ("Thanksgiving", "Health"):
        Category.objects.get_or_create(
            household=house, slug=name.lower(), defaults={"name": name}
        )
    User.objects.create_user(
        email="choon@example.com",
        password="correct-horse-battery",
        username="choon",
        payer_name="Choon",
        household=house,
        currency="SGD",
    )
    return house


def write(tmp_path, rows):
    path = tmp_path / "rows.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return str(path)


def run(path, **kwargs):
    out = StringIO()
    call_command("import_rows", file=path, stdout=out, **kwargs)
    return out.getvalue()


ROW = {
    "row": 1,
    "date": "8-Nov-2026",
    "expense": "Church offerings",
    "currency": "SGD",
    "amount": "2",
    "category": "Thanksgiving",
    "paidBy": "Yasmin",
    "split5050": "FALSE",
    "splitChoon": "",
    "splitYasmin": "",
    "notes": "",
}


def test_creates_a_settled_item_and_a_paid_payment(tmp_path, household):
    run(write(tmp_path, [ROW]))

    item = Item.objects.get(name="Church offerings")
    assert item.status == "settled"
    assert item.type == "payment"
    assert item.frequency == "none"
    assert item.amount == Decimal("2.00")
    assert item.next_date == date(2026, 11, 8)
    assert item.paid_by == "Yasmin"
    assert item.splits is None
    assert item.category.name == "Thanksgiving"

    payment = Payment.objects.get(item=item)
    assert payment.status == "paid"
    assert payment.paid_date == date(2026, 11, 8)
    assert payment.amount == Decimal("2.00")


def test_running_twice_does_not_duplicate(tmp_path, household):
    path = write(tmp_path, [ROW])
    run(path)
    output = run(path)

    assert Item.objects.filter(name="Church offerings").count() == 1
    assert "1 already present" in output


def test_dry_run_writes_nothing(tmp_path, household):
    run(write(tmp_path, [ROW]), dry_run=True)
    assert Item.objects.count() == 0
    assert Payment.objects.count() == 0


def test_fifty_fifty_uses_exact_cents_not_the_written_halves(tmp_path, household):
    """38.95 halved is 19.475 on paper. Money has two places."""
    row = ROW | {
        "expense": "Fairprice",
        "amount": "38.95",
        "category": "Groceries",
        "paidBy": "Choon",
        "split5050": "TRUE",
        "splitYasmin": "19.475",
    }
    run(write(tmp_path, [row]))

    item = Item.objects.get(name="Fairprice")
    shares = {s["payer"]: Decimal(s["amount"]) for s in item.splits}
    assert shares == {"Choon": Decimal("19.48"), "Yasmin": Decimal("19.47")}
    # The invariant worth having: the shares are the total.
    assert sum(shares.values()) == item.amount
    # And who fronted it, which is what makes the split settle-able.
    assert item.paid_by == "Choon"


def test_a_written_share_belongs_to_the_person_who_did_not_pay(tmp_path, household):
    """111.18 paid by Choon, "71.18" against Yasmin -> Choon 40.00."""
    row = ROW | {
        "expense": "TCM yas",
        "amount": "111.18",
        "category": "Health",
        "paidBy": "Choon",
        "split5050": "FALSE",
        "splitYasmin": "71.18",
    }
    run(write(tmp_path, [row]))

    shares = {s["payer"]: Decimal(s["amount"]) for s in Item.objects.get(name="TCM yas").splits}
    assert shares == {"Choon": Decimal("40.00"), "Yasmin": Decimal("71.18")}


def test_a_share_equal_to_the_whole_amount_leaves_the_payer_nothing(tmp_path, household):
    """Choon pays, but it is entirely Yasmin's: Choon 0.00."""
    row = ROW | {
        "expense": "Watson",
        "amount": "42",
        "category": "Shopping",
        "paidBy": "Choon",
        "split5050": "FALSE",
        "splitYasmin": "42",
    }
    run(write(tmp_path, [row]))

    shares = {s["payer"]: Decimal(s["amount"]) for s in Item.objects.get(name="Watson").splits}
    assert shares == {"Choon": Decimal("0.00"), "Yasmin": Decimal("42.00")}


def test_a_split_that_does_not_add_up_is_refused(tmp_path, household):
    row = ROW | {
        "expense": "Bad one",
        "amount": "10.00",
        "paidBy": "Choon",
        "split5050": "FALSE",
        "splitChoon": "3.00",
        "splitYasmin": "4.00",
    }
    with pytest.raises(CommandError, match="add up"):
        run(write(tmp_path, [row]))
    assert Item.objects.count() == 0


def test_an_unknown_category_stops_the_import(tmp_path, household):
    """Better to stop than to file 49 expenses under nothing."""
    row = ROW | {"expense": "Mystery", "category": "Nonexistent"}
    with pytest.raises(CommandError):
        run(write(tmp_path, [row]))
    assert Item.objects.count() == 0


def test_foreign_currency_is_kept(tmp_path, household):
    row = ROW | {"expense": "Proya", "currency": "MYR", "amount": "381.77",
                 "category": "Shopping"}
    run(write(tmp_path, [row]))
    assert Item.objects.get(name="Proya").currency == "MYR"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("8-Nov-2026", date(2026, 11, 8)),
        ("2026-11-08", date(2026, 11, 8)),
        ("08/11/2026", date(2026, 11, 8)),
    ],
)
def test_date_formats(tmp_path, household, raw, expected):
    run(write(tmp_path, [ROW | {"expense": f"X {raw}", "date": raw}]))
    assert Item.objects.get(name=f"X {raw}").next_date == expected
