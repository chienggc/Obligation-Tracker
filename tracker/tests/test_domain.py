"""Domain tests, ported from the TypeScript original's suite.

Pure functions only - no database, no settings - so these run on their own and
are the first thing to check when money or dates look wrong.
"""

from datetime import date
from decimal import Decimal

import pytest

from tracker.domain import payments as pay
from tracker.domain import urgency as urg
from tracker.domain.dates import (
    add_days,
    add_months,
    add_years,
    days_between,
    describe_months,
    month_bounds,
    month_key,
    today_in,
)
from tracker.domain.money import (
    MoneyError,
    compare_money,
    format_money,
    money_str,
    multiply_money,
    sum_by_currency,
    sum_money,
    to_money,
)
from tracker.domain.payers import (
    CHOON,
    YASMIN,
    Share,
    describe_shares,
    share_for,
    split_evenly,
    validate_splits,
)
from tracker.domain.recurrence import (
    Recurrence,
    RecurrenceError,
    advance_to,
    describe_frequency,
    generate_occurrences,
    next_occurrence,
)


# --- money ------------------------------------------------------------------


class TestMoney:
    def test_parses_and_quantises(self):
        assert money_str("1234.56") == "1234.56"
        assert money_str("8.5") == "8.50"
        assert money_str("4") == "4.00"
        assert money_str(Decimal("0")) == "0.00"

    def test_rounds_half_away_from_zero(self):
        assert money_str("1.005") == "1.01"
        assert money_str("-1.005") == "-1.01"
        assert money_str("1.004") == "1.00"

    def test_refuses_a_float(self):
        # A float here means precision was already lost upstream. Rounding it
        # quietly would hide that; the error is the point.
        with pytest.raises(MoneyError):
            to_money(0.1)

    def test_refuses_nonsense(self):
        for bad in ["", "   ", "abc", "1.2.3", None, object()]:
            with pytest.raises(MoneyError):
                to_money(bad)

    def test_sums_exactly_where_floats_would_drift(self):
        # 0.1 + 0.2 == 0.30000000000000004 as floats.
        assert money_str(sum_money(["0.10", "0.20"])) == "0.30"
        assert money_str(sum_money([])) == "0.00"
        assert money_str(sum_money(["0.01"] * 100)) == "1.00"

    def test_multiplies_only_by_integers(self):
        assert money_str(multiply_money("19.99", 12)) == "239.88"
        with pytest.raises(MoneyError):
            multiply_money("19.99", 1.5)

    def test_compares(self):
        assert compare_money("1.00", "2.00") == -1
        assert compare_money("2.00", "1.00") == 1
        assert compare_money("1.000", "1.00") == 0

    def test_never_adds_currencies_together(self):
        totals = sum_by_currency(
            [
                {"amount": "10.00", "currency": "SGD"},
                {"amount": "5.00", "currency": "SGD"},
                {"amount": "1150.00", "currency": "MYR"},
            ]
        )
        assert totals == {"MYR": Decimal("1150.00"), "SGD": Decimal("15.00")}

    def test_formats_with_the_code_in_front(self):
        assert format_money("1150.00", "MYR") == "MYR 1,150.00"
        assert format_money("3065.47", "SGD") == "SGD 3,065.47"


# --- splits -----------------------------------------------------------------


class TestSplits:
    def test_halves_an_even_amount(self):
        assert split_evenly("20.00") == [
            Share(CHOON, Decimal("10.00")),
            Share(YASMIN, Decimal("10.00")),
        ]

    def test_gives_the_odd_cent_to_the_first_payer(self):
        shares = split_evenly("20.01")
        assert [str(s.amount) for s in shares] == ["10.01", "10.00"]
        assert sum(s.amount for s in shares) == Decimal("20.01")

    def test_three_ways_still_sums_back(self):
        shares = split_evenly("10.00", [CHOON, YASMIN, "Guest"])
        assert [str(s.amount) for s in shares] == ["3.34", "3.33", "3.33"]
        assert sum(s.amount for s in shares) == Decimal("10.00")

    def test_the_real_scoot_booking(self):
        # The case this was built for: one flight, two people.
        shares = split_evenly("711.30")
        assert [str(s.amount) for s in shares] == ["355.65", "355.65"]

    def test_rejects_shares_that_do_not_sum(self):
        shares = [Share(CHOON, Decimal("22.03")), Share(YASMIN, Decimal("22.03"))]
        reason = validate_splits("44.05", shares)
        assert reason == "The shares add up to 44.06, but the total is 44.05"

    def test_rejects_one_person_and_duplicates(self):
        assert validate_splits("10.00", [Share(CHOON, Decimal("10.00"))])
        assert validate_splits(
            "10.00", [Share(CHOON, Decimal("5.00")), Share(CHOON, Decimal("5.00"))]
        )

    def test_accepts_an_uneven_but_correct_split(self):
        shares = [Share(CHOON, Decimal("4.00")), Share(YASMIN, Decimal("6.00"))]
        assert validate_splits("10.00", shares) is None

    def test_share_for_is_what_makes_payer_totals_add_up(self):
        shares = split_evenly("711.30")
        # Each person carries half, so the two filtered views sum to the whole.
        assert share_for(CHOON, "711.30", None, shares) == Decimal("355.65")
        assert share_for(YASMIN, "711.30", None, shares) == Decimal("355.65")

    def test_share_for_a_solo_item(self):
        assert share_for(CHOON, "30.57", CHOON, []) == Decimal("30.57")
        assert share_for(YASMIN, "30.57", CHOON, []) == Decimal("0.00")

    def test_describes_a_split(self):
        assert describe_shares(split_evenly("711.30")) == "Choon 355.65 / Yasmin 355.65"


# --- dates ------------------------------------------------------------------


class TestDates:
    def test_adds_days_across_a_month_end(self):
        assert add_days(date(2026, 10, 30), 3) == date(2026, 11, 2)

    def test_clamps_a_month_step_to_the_month_end(self):
        # The whole reason monthly items dated the 31st behave sanely.
        assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
        assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
        assert add_months(date(2026, 1, 31), 3) == date(2026, 4, 30)

    def test_steps_backwards_too(self):
        assert add_months(date(2026, 3, 31), -1) == date(2026, 2, 28)
        assert add_months(date(2026, 1, 15), -1) == date(2025, 12, 15)

    def test_leap_day_plus_a_year(self):
        assert add_years(date(2024, 2, 29), 1) == date(2025, 2, 28)

    def test_days_between_is_signed(self):
        assert days_between(date(2026, 10, 1), date(2026, 10, 8)) == 7
        assert days_between(date(2026, 10, 8), date(2026, 10, 1)) == -7

    def test_month_helpers(self):
        assert month_key(date(2026, 10, 18)) == "2026-10"
        assert month_bounds(2026, 2) == (date(2026, 2, 1), date(2026, 2, 28))
        assert month_bounds(2024, 2)[1] == date(2024, 2, 29)

    def test_describes_a_month_selection(self):
        assert describe_months([]) == "No months selected"
        assert describe_months(["2026-10"]) == "October 2026"
        assert describe_months(["2026-09", "2026-10"]) == "Sep, Oct 2026"
        assert "–" in describe_months(["2025-12", "2026-01"])

    def test_today_in_falls_back_rather_than_raising(self):
        # A page that renders a day out beats a page that will not render.
        assert isinstance(today_in("Not/AZone"), date)
        assert isinstance(today_in("Asia/Singapore"), date)


# --- recurrence -------------------------------------------------------------


class TestRecurrence:
    def test_one_off_has_no_next(self):
        assert next_occurrence(date(2026, 10, 1), Recurrence("none")) is None

    def test_each_frequency_steps_correctly(self):
        start = date(2026, 1, 15)
        assert next_occurrence(start, Recurrence("weekly")) == date(2026, 1, 22)
        assert next_occurrence(start, Recurrence("monthly")) == date(2026, 2, 15)
        assert next_occurrence(start, Recurrence("quarterly")) == date(2026, 4, 15)
        assert next_occurrence(start, Recurrence("yearly")) == date(2027, 1, 15)

    def test_custom_needs_both_parts(self):
        with pytest.raises(RecurrenceError):
            next_occurrence(date(2026, 1, 1), Recurrence("custom"))
        assert next_occurrence(
            date(2026, 1, 1), Recurrence("custom", 10, "day")
        ) == date(2026, 1, 11)

    def test_clamping_does_not_accumulate(self):
        # Measured from the anchor every time, so a 31 January monthly item
        # returns to the 31st instead of sticking at the 28th forever.
        got = generate_occurrences(
            date(2026, 1, 31),
            Recurrence("monthly"),
            after=date(2026, 1, 1),
            until=date(2026, 5, 31),
        )
        assert got == [
            date(2026, 1, 31),
            date(2026, 2, 28),
            date(2026, 3, 31),
            date(2026, 4, 30),
            date(2026, 5, 31),
        ]

    def test_window_is_inclusive_and_bounded(self):
        got = generate_occurrences(
            date(2026, 1, 1),
            Recurrence("monthly"),
            after=date(2026, 3, 1),
            until=date(2026, 5, 1),
        )
        assert got == [date(2026, 3, 1), date(2026, 4, 1), date(2026, 5, 1)]

    def test_one_off_only_if_it_lands_in_the_window(self):
        rec = Recurrence("none")
        anchor = date(2026, 6, 1)
        assert generate_occurrences(
            anchor, rec, after=date(2026, 1, 1), until=date(2026, 12, 31)
        ) == [anchor]
        assert (
            generate_occurrences(
                anchor, rec, after=date(2027, 1, 1), until=date(2027, 12, 31)
            )
            == []
        )

    def test_respects_max_count(self):
        got = generate_occurrences(
            date(2026, 1, 1),
            Recurrence("weekly"),
            after=date(2026, 1, 1),
            until=date(2030, 1, 1),
            max_count=5,
        )
        assert len(got) == 5

    def test_advance_to_catches_up_a_neglected_item(self):
        assert advance_to(
            date(2026, 1, 1), Recurrence("monthly"), date(2026, 6, 15)
        ) == date(2026, 7, 1)

    def test_advance_to_on_a_one_off(self):
        rec = Recurrence("none")
        assert advance_to(date(2026, 8, 1), rec, date(2026, 1, 1)) == date(2026, 8, 1)
        assert advance_to(date(2026, 1, 1), rec, date(2026, 8, 1)) is None

    def test_describes_itself(self):
        assert describe_frequency(Recurrence("none")) == "One-time"
        assert describe_frequency(Recurrence("quarterly")) == "Every 3 months"
        assert describe_frequency(Recurrence("custom", 1, "week")) == "Every week"
        assert describe_frequency(Recurrence("custom", 10, "day")) == "Every 10 days"


# --- payment state ----------------------------------------------------------


def _p(due, status="scheduled", amount="10.00", currency="SGD", paid=None):
    return pay.PaymentLike(
        due_date=due,
        status=status,
        amount=Decimal(amount),
        currency=currency,
        paid_date=paid,
    )


class TestPaymentState:
    def test_due_today_is_not_yet_late(self):
        today = date(2026, 9, 1)
        assert pay.effective_status(date(2026, 9, 1), "scheduled", today) == "scheduled"

    def test_overdue_one_day_later(self):
        assert (
            pay.effective_status(date(2026, 9, 1), "scheduled", date(2026, 9, 2))
            == "overdue"
        )

    def test_a_settled_payment_never_reopens(self):
        for status in ("paid", "skipped", "cancelled"):
            assert (
                pay.effective_status(date(2020, 1, 1), status, date(2026, 9, 2))
                == status
            )

    def test_obligation_kinds(self):
        today = date(2026, 10, 15)
        assert pay.obligation_kind(date(2026, 10, 20), "scheduled", today) == "upcoming"
        assert pay.obligation_kind(date(2026, 10, 1), "scheduled", today) == "overdue"
        assert pay.obligation_kind(date(2026, 10, 1), "paid", today) == "actual"
        assert pay.obligation_kind(date(2026, 10, 1), "skipped", today) == "inactive"

    def test_paid_counts_in_the_month_the_money_moved(self):
        today = date(2026, 10, 20)
        rows = [
            # Due in September, paid in October: October's paid figure.
            _p(date(2026, 9, 30), "paid", "100.00", paid=date(2026, 10, 2)),
            _p(date(2026, 10, 25), "scheduled", "50.00"),
            _p(date(2026, 10, 1), "scheduled", "25.00"),
            _p(date(2026, 10, 5), "skipped", "999.00"),
        ]
        totals = pay.monthly_totals(rows, "2026-10", today)
        assert totals.paid == {"SGD": Decimal("100.00")}
        assert totals.upcoming == {"SGD": Decimal("50.00")}
        assert totals.overdue == {"SGD": Decimal("25.00")}
        assert totals.expected == {"SGD": Decimal("175.00")}
        assert totals.remaining == {"SGD": Decimal("75.00")}

    def test_keeps_currencies_apart(self):
        today = date(2026, 10, 20)
        rows = [
            _p(date(2026, 10, 1), "paid", "100.00", "SGD", paid=date(2026, 10, 1)),
            _p(date(2026, 10, 1), "paid", "1150.00", "MYR", paid=date(2026, 10, 1)),
        ]
        totals = pay.monthly_totals(rows, "2026-10", today)
        assert totals.paid == {"MYR": Decimal("1150.00"), "SGD": Decimal("100.00")}
        assert totals.currencies == ["MYR", "SGD"]

    def test_combines_months(self):
        today = date(2026, 10, 20)
        sep = pay.monthly_totals(
            [_p(date(2026, 9, 1), "paid", "10.00", paid=date(2026, 9, 1))],
            "2026-09",
            today,
        )
        oct_ = pay.monthly_totals(
            [_p(date(2026, 10, 1), "paid", "5.00", paid=date(2026, 10, 1))],
            "2026-10",
            today,
        )
        combined = pay.combine_totals([sep, oct_])
        assert combined.paid == {"SGD": Decimal("15.00")}

    def test_paid_percent(self):
        today = date(2026, 10, 20)
        totals = pay.monthly_totals(
            [
                _p(date(2026, 10, 1), "paid", "75.00", paid=date(2026, 10, 1)),
                _p(date(2026, 10, 25), "scheduled", "25.00"),
            ],
            "2026-10",
            today,
        )
        assert pay.paid_percent(totals, "SGD") == 75
        assert pay.paid_percent(totals, "MYR") == 0


# --- urgency ----------------------------------------------------------------


class TestUrgency:
    def test_due_bands(self):
        today = date(2026, 10, 15)
        assert urg.due_urgency(date(2026, 10, 14), today) == "overdue"
        assert urg.due_urgency(date(2026, 10, 15), today) == "critical"
        assert urg.due_urgency(date(2026, 10, 20), today) == "urgent"
        assert urg.due_urgency(date(2026, 11, 10), today) == "attention"
        assert urg.due_urgency(date(2027, 10, 15), today) == "normal"

    def test_expiry_bands_are_wider_than_due_bands(self):
        today = date(2026, 10, 15)
        # 60 days out: nothing for a bill, worth noticing for a passport.
        sixty = date(2026, 12, 14)
        assert urg.due_urgency(sixty, today) == "normal"
        assert urg.expiry_urgency(sixty, today) == "attention"

    def test_a_closed_item_is_never_urgent(self):
        for status in ("settled", "cancelled"):
            assert (
                urg.item_urgency(
                    status=status,
                    item_type="payment",
                    next_date=date(2020, 1, 1),
                    expiry_date=None,
                    today=date(2026, 10, 15),
                )
                == "settled"
            )

    def test_the_more_pressing_of_two_dates_wins(self):
        # Insurance with a premium far off but a renewal imminent.
        assert (
            urg.item_urgency(
                status="pending",
                item_type="insurance",
                next_date=date(2027, 6, 1),
                expiry_date=date(2026, 10, 18),
                today=date(2026, 10, 15),
            )
            == "critical"
        )

    def test_no_dates_at_all(self):
        assert (
            urg.item_urgency(
                status="pending",
                item_type="task",
                next_date=None,
                expiry_date=None,
                today=date(2026, 10, 15),
            )
            == "normal"
        )

    def test_severity_buckets(self):
        assert urg.severity_of("overdue") == "critical"
        assert urg.severity_of("urgent") == "warning"
        assert urg.severity_of("normal") == "normal"

    def test_describes_timing(self):
        today = date(2026, 10, 15)
        assert urg.describe_timing(date(2026, 10, 15), today) == "Due today"
        assert urg.describe_timing(date(2026, 10, 16), today) == "Due tomorrow"
        assert urg.describe_timing(date(2026, 10, 12), today) == "3 days late"
        assert urg.describe_timing(date(2026, 10, 20), today) == "Due in 5 days"
        assert (
            urg.describe_timing(date(2027, 1, 15), today, expiring=True)
            == "Expires in 3 months"
        )
