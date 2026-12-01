"""Choosing who paid.

The two household members are the common case and what a split divides
between. Anybody else may also be recorded as having paid, which is looser on
purpose — but loose in a way that cannot create two spellings of the same
person, or store a name nothing can filter on afterwards.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from tracker.domain.payers import (
    DEFAULT_PAYER,
    OTHER_PAYER,
    clean_payer_name,
    is_household_payer,
)
from tracker.models import Household, Item, User
from tracker.services import ensure_categories, known_payers

pytestmark = pytest.mark.django_db

TODAY = date(2026, 11, 16)


@pytest.fixture
def household(db):
    household = Household.objects.create(name="Test House")
    ensure_categories(household)
    return household


@pytest.fixture
def client_in(client, db, household):
    user = User.objects.create_user(
        email="choon@example.com",
        password="correct-horse-battery",
        username="choon",
        payer_name="Choon",
        household=household,
    )
    client.force_login(user)
    return client


def post_item(client, **overrides):
    data = {
        "name": "Dinner",
        "type": "payment",
        "status": "pending",
        "amount": "40.00",
        "currency": "SGD",
        "split_mode": "solo",
        "frequency": "none",
        "next_date": TODAY.isoformat(),
        "paid_by": "Yasmin",
    }
    data.update(overrides)
    return client.post(reverse("item_create"), data)


# --- the name cleaner -------------------------------------------------------


class TestCleanPayerName:
    def test_trims_and_collapses_whitespace(self):
        # "  Mum " and "Mum" must not become two entries in every filter.
        assert clean_payer_name("  Mum ") == "Mum"
        assert clean_payer_name("Aunt   May") == "Aunt May"

    def test_snaps_to_a_household_member_regardless_of_case(self):
        # Otherwise typing "choon" creates a second Choon beside the real one.
        assert clean_payer_name("choon") == "Choon"
        assert clean_payer_name("  YASMIN ") == "Yasmin"

    def test_empty_input_is_empty_output(self):
        for blank in ["", "   ", None, 42]:
            assert clean_payer_name(blank) == ""

    def test_truncates_rather_than_overflowing_the_column(self):
        assert len(clean_payer_name("x" * 200)) == 40

    def test_household_membership_is_still_the_fixed_pair(self):
        assert is_household_payer("Choon") is True
        assert is_household_payer("Mum") is False


# --- the form ---------------------------------------------------------------


def test_the_form_opens_on_yasmin(client_in):
    response = client_in.get(reverse("item_create"))
    assert response.context["form"]["paid_by"].value() == DEFAULT_PAYER == "Yasmin"


def test_the_dropdown_offers_both_members_and_someone_else(client_in):
    response = client_in.get(reverse("item_create"))
    values = [v for v, _ in response.context["form"].fields["paid_by"].choices]
    assert "Choon" in values and "Yasmin" in values
    assert OTHER_PAYER in values


def test_choosing_choon_records_choon(client_in, household):
    post_item(client_in, paid_by="Choon")
    assert Item.objects.get(name="Dinner").paid_by == "Choon"


def test_someone_else_records_the_typed_name(client_in, household):
    post_item(client_in, paid_by=OTHER_PAYER, paid_by_other="  Mum ")
    assert Item.objects.get(name="Dinner").paid_by == "Mum"


def test_someone_else_without_a_name_is_refused(client_in, household):
    """Storing nothing there would look like the choice was ignored."""
    response = post_item(client_in, paid_by=OTHER_PAYER, paid_by_other="   ")
    assert response.status_code == 200
    assert not Item.objects.filter(name="Dinner").exists()
    assert b"Enter a name" in response.content


def test_someone_else_spelled_like_a_member_snaps_to_them(client_in, household):
    post_item(client_in, paid_by=OTHER_PAYER, paid_by_other="choon")
    assert Item.objects.get(name="Dinner").paid_by == "Choon"


def test_not_set_is_allowed(client_in, household):
    post_item(client_in, paid_by="")
    assert Item.objects.get(name="Dinner").paid_by == ""


def test_a_split_records_who_fronted_the_money(client_in, household):
    """The shares are symmetrical, so who paid is the whole debt.

    This used to be blanked, on the grounds that a shared cost belongs to the
    pair rather than to one person. True for dividing a bill; exactly
    backwards for settling one, and it made "Yasmin owes Choon 20"
    uncomputable.
    """
    post_item(client_in, split_mode="even", paid_by="Yasmin")
    item = Item.objects.get(name="Dinner")
    assert item.paid_by == "Yasmin"
    assert [s["amount"] for s in item.splits] == ["20.00", "20.00"]


def test_a_split_without_a_payer_is_refused(client_in, household):
    """Otherwise it silently becomes a shared cost nobody can settle."""
    post_item(client_in, split_mode="even", paid_by="")
    assert not Item.objects.filter(name="Dinner").exists()


def test_a_guest_cannot_front_a_split(client_in, household):
    """A split is between the two of them; a guest paying is something else."""
    post_item(client_in, split_mode="even", paid_by=OTHER_PAYER, paid_by_other="Mum")
    assert not Item.objects.filter(name="Dinner").exists()


def test_editing_an_item_paid_by_a_guest_keeps_the_name(client_in, household):
    """It must open on "Someone else" with the name, not silently lose it."""
    item = Item.objects.create(
        household=household, name="Taxi", type="payment", status="pending",
        currency="SGD", amount=Decimal("30.00"), paid_by="Mum",
        frequency="none", start_date=TODAY, next_date=TODAY,
    )
    response = client_in.get(reverse("item_edit", args=[item.pk]))
    form = response.context["form"]
    assert form["paid_by"].value() == OTHER_PAYER
    assert form["paid_by_other"].value() == "Mum"


# --- quick add --------------------------------------------------------------


def test_quick_add_handles_someone_else(client_in, household):
    client_in.post(
        reverse("quick_add"),
        {
            "name": "Kopi",
            "amount": "1.60",
            "currency": "SGD",
            "spent_on": TODAY.isoformat(),
            "split_mode": "solo",
            "paid_by": OTHER_PAYER,
            "paid_by_other": "Brandon",
        },
    )
    assert Item.objects.get(name="Kopi").paid_by == "Brandon"


# --- filters ----------------------------------------------------------------


def test_known_payers_always_includes_the_household_pair(household):
    assert known_payers(household) == ["Choon", "Yasmin"]


def test_known_payers_picks_up_guests(client_in, household):
    post_item(client_in, name="Dinner", paid_by=OTHER_PAYER, paid_by_other="Mum")
    assert known_payers(household) == ["Choon", "Yasmin", "Mum"]


def test_a_guest_is_filterable(client_in, household):
    """A name that cannot be filtered on looks like the entry was lost."""
    post_item(client_in, name="Dinner", paid_by=OTHER_PAYER, paid_by_other="Mum")
    post_item(client_in, name="Lunch", paid_by="Choon")

    response = client_in.get(reverse("item_list"), {"payer": "Mum"})
    names = {row["item"].name for row in response.context["rows"]}
    assert names == {"Dinner"}


def test_the_filter_pills_offer_the_guest(client_in, household):
    post_item(client_in, name="Dinner", paid_by=OTHER_PAYER, paid_by_other="Mum")
    response = client_in.get(reverse("item_list"))
    assert "Mum" in response.context["payers"]
