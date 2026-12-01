"""What the forms open on, and the date format they must emit.

The date one is here because it fails in a way nothing else catches. Django
localises dates on the way out, and `LANGUAGE_CODE = "en-gb"` turns
2026-12-01 into `value="01/12/2026"`. An `<input type="date">` takes
YYYY-MM-DD and nothing else, so the browser discards that and draws an empty
box - while the value sits in the HTML looking perfectly correct.

The server is right, the page is wrong, and no view test that checks context
or status codes will ever see it. Hence an assertion on the rendered
attribute itself.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from tracker.models import Category, Household, Item, User
from tracker.services import DEFAULT_CATEGORY_SLUG, ensure_categories

pytestmark = pytest.mark.django_db

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_INPUT = re.compile(r'<input[^>]*type="date"[^>]*>')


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
        timezone="Asia/Singapore",
    )
    client.force_login(user)
    return client


def date_inputs(html: str) -> dict[str, str]:
    """Every native date field on the page, by name, with its value."""
    found = {}
    for match in DATE_INPUT.finditer(html):
        tag = match.group(0)
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            found[name.group(1)] = value.group(1) if value else ""
    return found


# --- the date format ---------------------------------------------------------


def test_quick_add_emits_an_iso_date(client_in, household):
    """Anything else and the browser shows an empty field."""
    values = date_inputs(client_in.get(reverse("quick_add")).content.decode())
    assert "spent_on" in values
    assert ISO.match(values["spent_on"]), (
        f'spent_on rendered as {values["spent_on"]!r}; '
        f"<input type=\"date\"> needs YYYY-MM-DD or the browser blanks it"
    )


def test_editing_an_item_keeps_its_date_on_screen(client_in, household):
    """This one cost a date on every single edit."""
    item = Item.objects.create(
        household=household, name="Netflix", type="subscription", status="pending",
        currency="SGD", amount=Decimal("22.98"), paid_by="Choon",
        frequency="monthly", start_date=date(2026, 11, 8), next_date=date(2026, 11, 8),
    )
    values = date_inputs(
        client_in.get(reverse("item_edit", args=[item.pk])).content.decode()
    )
    assert values["next_date"] == "2026-11-08"


@pytest.mark.parametrize("name", ["quick_add", "item_create"])
def test_no_form_emits_a_localised_date(client_in, household, name):
    """A blanket guard: every date field on every form, or empty."""
    values = date_inputs(client_in.get(reverse(name)).content.decode())
    for field, value in values.items():
        assert value == "" or ISO.match(value), f"{name}.{field} = {value!r}"


# --- what the quick expense form opens on ------------------------------------


def test_the_date_defaults_to_today(client_in, household):
    """In the viewer's timezone, not the server's.

    At 08:00 in Singapore a UTC server still thinks it is yesterday, which
    would file a morning coffee under the wrong day.
    """
    from tracker.domain.dates import today_in

    values = date_inputs(client_in.get(reverse("quick_add")).content.decode())
    assert values["spent_on"] == today_in("Asia/Singapore").isoformat()


def test_the_category_defaults_to_food_and_dining(client_in, household):
    form = client_in.get(reverse("quick_add")).context["form"]
    expected = Category.objects.get(household=household, slug=DEFAULT_CATEGORY_SLUG)
    assert form["category"].value() == expected.pk
    assert expected.name == "Food & Dining"


def test_the_default_does_not_overwrite_what_was_submitted(client_in, household):
    """A rejected form must come back showing what the person actually chose."""
    shopping = Category.objects.get(household=household, slug="shopping")
    response = client_in.post(
        reverse("quick_add"),
        {
            "name": "",  # invalid, so the form re-renders
            "amount": "12.00",
            "currency": "SGD",
            "spent_on": "2026-12-01",
            "category": str(shopping.pk),
            "split_mode": "solo",
            "paid_by": "Yasmin",
        },
    )
    assert response.context["form"]["category"].value() == str(shopping.pk)


def test_the_full_item_form_has_no_category_default(client_in, household):
    """Only the expense form. An insurance policy is not Food & Dining."""
    form = client_in.get(reverse("item_create")).context["form"]
    assert not form["category"].value()
