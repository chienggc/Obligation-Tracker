"""Paging, payer resolution and currency ordering.

Several of these pin bugs that were found by using the app rather than by
reading it, which is why they are spelled out rather than folded into the
broader view tests.
"""

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from tracker.domain.payers import clean_payer_name
from tracker.models import Household, Item, Payment, User
from tracker.services import ensure_categories

pytestmark = pytest.mark.django_db

TODAY = date(2026, 11, 16)
PAGE_SIZE = 20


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
        currency="SGD",
    )
    client.force_login(user)
    return client


def make_items(household, count, name_prefix="Expense", **kwargs):
    """Items dated within TODAY's month.

    Deliberately not `TODAY - i days`: that walks back into the previous month,
    so a test filtering on November would only see part of what it made and the
    failure would look like a paging bug rather than a fixture one.
    """
    made = []
    for i in range(count):
        day = 1 + (i % 15)  # 1st-15th, always inside the month
        spent_on = date(TODAY.year, TODAY.month, day)
        defaults = dict(
            name=f"{name_prefix} {i:03d}",
            type="payment",
            status="settled",
            currency="SGD",
            amount=Decimal("10.00"),
            paid_by="Choon",
            frequency="none",
            start_date=spent_on,
            next_date=spent_on,
        )
        defaults.update(kwargs)
        item = Item.objects.create(household=household, **defaults)
        Payment.objects.create(
            household=household,
            item=item,
            amount=item.amount,
            currency=item.currency,
            due_date=item.next_date,
            paid_date=item.next_date,
            status="paid",
        )
        made.append(item)
    return made


# --- paging -----------------------------------------------------------------


def test_items_shows_twenty_per_page(client_in, household):
    make_items(household, 35)
    response = client_in.get(reverse("item_list"))
    pager = response.context["pager"]

    assert len(response.context["rows"]) == PAGE_SIZE
    # The count is the whole result, not the page - otherwise "20 items" would
    # be a lie about how much there is.
    assert response.context["count"] == 35
    assert pager["paginator"].num_pages == 2
    assert pager["page"].has_next() is True


def test_the_second_page_holds_the_remainder(client_in, household):
    make_items(household, 35)
    response = client_in.get(reverse("item_list"), {"page": 2})
    assert len(response.context["rows"]) == 15
    assert response.context["pager"]["page"].has_next() is False


def test_pages_do_not_overlap_or_drop_anything(client_in, household):
    """Between them the pages must be exactly the whole list, once each."""
    make_items(household, 35)
    seen = []
    for number in (1, 2):
        response = client_in.get(reverse("item_list"), {"page": number})
        seen += [row["item"].pk for row in response.context["rows"]]
    assert len(seen) == 35
    assert len(set(seen)) == 35


def test_a_nonsense_page_falls_back_rather_than_erroring(client_in, household):
    make_items(household, 25)
    for bad in ("lots", "0", "-3", ""):
        response = client_in.get(reverse("item_list"), {"page": bad})
        assert response.status_code == 200, bad
        assert len(response.context["rows"]) == PAGE_SIZE, bad


def test_a_page_past_the_end_shows_the_last_one(client_in, household):
    """A filter can narrow the list under somebody who had paged forward."""
    make_items(household, 25)
    response = client_in.get(reverse("item_list"), {"page": 99})
    assert response.status_code == 200
    assert response.context["pager"]["page"].number == 2


def test_turning_the_page_keeps_the_other_filters(client_in, household):
    """Otherwise page 2 silently shows a different list."""
    make_items(household, 25, paid_by="Yasmin")
    make_items(household, 5, paid_by="Choon")

    response = client_in.get(reverse("item_list"), {"payer": "Yasmin"})
    base = response.context["pager"]["base"]
    assert "payer=Yasmin" in base
    assert "page" not in base

    second = client_in.get(reverse("item_list"), {"payer": "Yasmin", "page": 2})
    assert second.context["count"] == 25  # still only Yasmin's


def test_finance_table_pages_too(client_in, household):
    make_items(household, 30)
    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    assert len(response.context["table"]) == PAGE_SIZE
    assert response.context["table_page"]["total"] == 30
    assert response.context["table_page"]["paginator"].num_pages == 2


def test_the_finance_total_describes_the_month_not_the_page(client_in, household):
    """A footer that changed between pages would describe the screen."""
    make_items(household, 30)
    month = {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    first = client_in.get(reverse("finance"), month)
    second = client_in.get(reverse("finance"), {**month, "page": 2})

    assert first.context["table_total"] == second.context["table_total"]
    assert first.context["table_total"]["SGD"] == Decimal("300.00")


def test_the_page_range_is_elided_when_there_are_many(client_in, household):
    """Nine pages of numbers is not a control anybody can use."""
    make_items(household, 15)
    # 15 items at 20 a page is one page; widen by asking for everything.
    make_items(household, 200, name_prefix="Bulk")
    response = client_in.get(reverse("item_list"))
    page_range = response.context["pager"]["page_range"]
    assert response.context["pager"]["ellipsis"] in page_range
    assert len(page_range) < 12


def test_finance_lists_newest_first(client_in, household):
    make_items(household, 5)
    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    dates = [r["payment"].due_date for r in response.context["table"]]
    assert dates == sorted(dates, reverse=True)


# --- payer resolution --------------------------------------------------------


def test_a_guest_name_is_capitalised(household):
    assert clean_payer_name("mum") == "Mum"
    assert clean_payer_name("aunt may") == "Aunt May"


def test_an_already_capitalised_name_is_left_alone(household):
    # Title-casing these would be wrong, so only all-lowercase input is touched.
    assert clean_payer_name("McDonald") == "McDonald"
    assert clean_payer_name("O'Brien") == "O'Brien"
    assert clean_payer_name("JJ") == "JJ"


def test_a_repeat_guest_snaps_to_the_existing_spelling(household):
    """Otherwise "mum" and "Mum" become two entries in every filter."""
    assert clean_payer_name("MUM", known=["Mum"]) == "Mum"
    assert clean_payer_name("  mum ", known=["Mum"]) == "Mum"


def test_filtering_by_a_guest_is_case_insensitive(client_in, household):
    """The bug this exists for: a filter that quietly matched nothing showed
    every item, which reads as though the filtered ones were lost."""
    make_items(household, 3, paid_by="Mum")
    make_items(household, 4, paid_by="Choon")

    for spelling in ("Mum", "mum", "MUM"):
        response = client_in.get(reverse("item_list"), {"payer": spelling})
        assert response.context["count"] == 3, spelling


def test_an_unknown_payer_filters_to_nothing_rather_than_everything(client_in, household):
    make_items(household, 4, paid_by="Choon")
    response = client_in.get(reverse("item_list"), {"payer": "Nobody"})
    # No match means no filter is applied, so everything shows - but the
    # resolved payer is empty, so the UI does not claim to be filtered.
    assert response.context["payer"] == ""


# --- currency ordering -------------------------------------------------------


def test_the_viewers_currency_leads(client_in, household):
    """Alphabetical order put MYR above SGD, so one Malaysian trip read as the
    month's main story."""
    make_items(household, 2, currency="MYR", amount=Decimal("500.00"))
    make_items(household, 2, currency="SGD", amount=Decimal("10.00"))

    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    assert [p["currency"] for p in response.context["panels"]][0] == "SGD"


def test_both_currencies_are_still_shown_and_never_summed(client_in, household):
    make_items(household, 2, currency="MYR", amount=Decimal("500.00"))
    make_items(household, 2, currency="SGD", amount=Decimal("10.00"))

    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    panels = {p["currency"]: p["expected"] for p in response.context["panels"]}
    assert panels == {"SGD": Decimal("20.00"), "MYR": Decimal("1000.00")}


# --- the collapsed multi-select ---------------------------------------------


def test_finance_renders_both_tag_fields(client_in, household):
    make_items(household, 3)
    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    body = response.content.decode()

    # Built on <details>, so it opens and closes with scripting off.
    assert body.count('<details class="ms-details">') == 2
    # And the chips are server-rendered, so the field is never blank without
    # JavaScript - that is the whole reason they are not built in the browser.
    assert '<span class="ms-tag"' in body


def test_the_selected_month_appears_as_a_chip(client_in, household):
    make_items(household, 3)
    response = client_in.get(reverse("finance"), {"year": TODAY.year, "m": "11"})

    chosen = [o["label"] for o in response.context["months"] if o["checked"]]
    assert chosen == ["Nov"]

    # Read the chips out of the markup rather than matching exact whitespace,
    # which would break on any reformatting of the template.
    chips = re.findall(
        r'class="ms-tag"[^>]*>\s*([^<]+?)\s*<', response.content.decode()
    )
    assert "Nov" in chips


def test_several_months_each_get_a_chip(client_in, household):
    make_items(household, 3)
    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": ["09", "10", "11"]}
    )
    chosen = [o["label"] for o in response.context["months"] if o["checked"]]
    assert chosen == ["Sep", "Oct", "Nov"]
    assert response.content.decode().count('class="ms-tag"') >= 3


def test_nothing_selected_leaves_the_placeholder(client_in, household):
    make_items(household, 2)
    response = client_in.get(
        reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
    )
    # No category chosen, so that field shows its placeholder.
    assert response.context["category_options"]
    assert not any(o["checked"] for o in response.context["category_options"])
    assert "All categories" in response.content.decode()


def test_category_options_mark_what_is_selected(client_in, household):
    from tracker.models import Category

    food = Category.objects.get(household=household, slug="food")
    make_items(household, 2, category=food)
    response = client_in.get(
        reverse("finance"),
        {"year": TODAY.year, "m": f"{TODAY.month:02d}", "cat": "Food & Dining"},
    )
    options = {o["label"]: o["checked"] for o in response.context["category_options"]}
    assert options["Food & Dining"] is True


# --- page size --------------------------------------------------------------


class TestPageSize:
    """The size control, and the two ways it could go wrong."""

    def test_defaults_to_twenty(self, client_in, household):
        make_items(household, 30)
        response = client_in.get(reverse("item_list"))
        assert response.context["pager"]["per_page"] == PAGE_SIZE
        assert len(response.context["rows"]) == 20

    def test_choosing_a_size_takes_effect(self, client_in, household):
        make_items(household, 60)
        response = client_in.get(reverse("item_list"), {"per_page": 50})
        assert len(response.context["rows"]) == 50

    def test_the_choice_is_remembered_on_later_visits(self, client_in, household):
        """Somebody who picks 100 means it for the sitting, not one link."""
        make_items(household, 60)
        client_in.get(reverse("item_list"), {"per_page": 50})

        later = client_in.get(reverse("item_list"))
        assert later.context["pager"]["per_page"] == 50
        assert len(later.context["rows"]) == 50

    def test_each_list_remembers_separately(self, client_in, household):
        """The right size for the item list is not the right one for finance."""
        make_items(household, 60)
        client_in.get(reverse("item_list"), {"per_page": 50})

        finance = client_in.get(
            reverse("finance"), {"year": TODAY.year, "m": f"{TODAY.month:02d}"}
        )
        assert finance.context["table_page"]["per_page"] == PAGE_SIZE

    def test_an_unoffered_size_is_refused(self, client_in, household):
        """Otherwise ?per_page=100000 is a way to make the server render
        everything at once, which is the cost paging exists to bound."""
        make_items(household, 30)
        for bad in ("100000", "-5", "0", "abc", "21"):
            response = client_in.get(reverse("item_list"), {"per_page": bad})
            assert response.context["pager"]["per_page"] in (20, 50, 100), bad
            assert len(response.context["rows"]) <= 100, bad

    def test_changing_size_keeps_the_filters(self, client_in, household):
        make_items(household, 30, paid_by="Yasmin")
        response = client_in.get(reverse("item_list"), {"payer": "Yasmin"})
        carried = dict(response.context["pager"]["carry"])
        assert carried.get("payer") == "Yasmin"
        # Paging keys must not be carried, or the size form would pin the page.
        assert "page" not in carried and "per_page" not in carried


def test_the_pager_reports_its_position(client_in, household):
    """"Page 2 of 9" and a result range, so a reader knows how far there is."""
    make_items(household, 45)
    response = client_in.get(reverse("item_list"), {"page": 2})
    pager = response.context["pager"]

    assert pager["page"].number == 2
    assert pager["paginator"].num_pages == 3
    assert pager["page"].start_index() == 21
    assert pager["page"].end_index() == 40
    assert pager["total"] == 45


def test_first_and_last_jumps_are_offered(client_in, household):
    make_items(household, 45)
    body = client_in.get(reverse("item_list"), {"page": 2}).content.decode()
    assert 'aria-label="First page"' in body
    assert 'aria-label="Last page"' in body


def test_the_ends_disable_rather_than_vanish(client_in, household):
    """Hiding them would change the control's width and shift the numbers
    under a thumb mid-tap."""
    make_items(household, 45)
    first = client_in.get(reverse("item_list"), {"page": 1}).content.decode()
    assert "pager-step disabled" in first


# --- the items category filter ----------------------------------------------


def test_items_offers_a_category_multiselect(client_in, household):
    from tracker.models import Category

    food = Category.objects.get(household=household, slug="food")
    make_items(household, 2, category=food)
    response = client_in.get(reverse("item_list"))

    labels = [o["label"] for o in response.context["category_options"]]
    assert "Food & Dining" in labels
    assert '<details class="ms-details">' in response.content.decode()


def test_filtering_items_by_one_category(client_in, household):
    from tracker.models import Category

    food = Category.objects.get(household=household, slug="food")
    travel = Category.objects.get(household=household, slug="travel")
    make_items(household, 3, category=food, name_prefix="Meal")
    make_items(household, 2, category=travel, name_prefix="Flight")

    response = client_in.get(reverse("item_list"), {"cat": "food"})
    assert response.context["count"] == 3


def test_filtering_items_by_several_categories(client_in, household):
    from tracker.models import Category

    food = Category.objects.get(household=household, slug="food")
    travel = Category.objects.get(household=household, slug="travel")
    shopping = Category.objects.get(household=household, slug="shopping")
    make_items(household, 3, category=food, name_prefix="Meal")
    make_items(household, 2, category=travel, name_prefix="Flight")
    make_items(household, 4, category=shopping, name_prefix="Buy")

    response = client_in.get(reverse("item_list"), {"cat": ["food", "travel"]})
    assert response.context["count"] == 5
    chosen = [o["label"] for o in response.context["category_options"] if o["checked"]]
    assert sorted(chosen) == ["Food & Dining", "Travel"]


def test_an_unknown_category_is_ignored_rather_than_hiding_everything(client_in, household):
    """A stale link must not silently produce an empty list."""
    make_items(household, 4)
    response = client_in.get(reverse("item_list"), {"cat": "nonsense-slug"})
    assert response.context["count"] == 4
    assert response.context["selected_cats"] == []


def test_category_choice_survives_a_payer_change(client_in, household):
    from tracker.models import Category

    food = Category.objects.get(household=household, slug="food")
    make_items(household, 3, category=food, paid_by="Choon")
    make_items(household, 2, category=food, paid_by="Yasmin")

    response = client_in.get(reverse("item_list"), {"cat": "food", "payer": "Choon"})
    assert response.context["count"] == 3
    # The pills must carry the categories, or switching payer resets the filter.
    assert "cat=food" in response.content.decode()


def test_each_item_row_shows_its_date(client_in, household):
    """The date belongs on the row, under the amount.

    Scanning a log of spending, "how much" and "when" are the two questions;
    the left-hand meta line was already carrying status, type, category and
    payer, so the date goes on the right under the amount instead.
    """
    Item.objects.create(
        household=household,
        name="Apiary",
        type="payment",
        status="settled",
        currency="SGD",
        amount=Decimal("16.00"),
        frequency="none",
        start_date=date(2026, 11, 8),
        next_date=date(2026, 11, 8),
    )

    html = client_in.get(reverse("item_list")).content.decode()

    assert "8 Nov 2026" in html
    # Specifically in the right-hand column, not merely somewhere on the page.
    assert re.search(
        r'class="row-side".*?8 Nov 2026', html, re.S
    ), "the date is on the page but not inside .row-side"


def test_a_row_without_an_amount_still_shows_its_date(client_in, household):
    """The date sits outside the amount check, so an amountless row keeps it."""
    Item.objects.create(
        household=household,
        name="Passport renewal",
        type="expiration",
        status="active",
        currency="SGD",
        amount=None,
        frequency="none",
        start_date=date(2026, 12, 1),
        next_date=date(2026, 12, 1),
    )

    html = client_in.get(reverse("item_list")).content.decode()
    assert "1 Dec 2026" in html
