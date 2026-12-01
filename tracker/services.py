"""Operations that touch more than one row.

Kept out of the views so that "settle a payment" means the same thing however
it was triggered - a button, the bulk action, the admin or a test. The original
app learned this the hard way: the settle logic lived inline in one handler,
and a second caller drifted from it.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .domain.dates import add_months
from .domain.item_types import CLOSED_STATUSES, STATUS_SETTLED
from .domain.money import to_money
from .domain.payments import STATUS_PAID, STATUS_SCHEDULED
from .domain.recurrence import FREQUENCY_NONE, advance_to, generate_occurrences
from .models import Category, Household, Item, Payment

#: How far ahead occurrences are materialised. A year is enough for a calendar
#: and a forecast without filling the database with rows nobody will look at.
OCCURRENCE_WINDOW_MONTHS = 12

DEFAULT_CATEGORIES = [
    ("housing", "Housing", "house", "amber"),
    ("transportation", "Transportation", "car", "sky"),
    ("food", "Food & Dining", "utensils", "orange"),
    ("groceries", "Groceries", "cart", "lime"),
    ("utilities", "Utilities", "zap", "yellow"),
    ("subscriptions", "Subscriptions", "repeat", "violet"),
    ("insurance", "Insurance", "shield", "emerald"),
    ("loans", "Loans", "landmark", "rose"),
    ("installments", "Installments", "card", "orange"),
    ("government", "Government", "building", "slate"),
    ("documents", "Documents", "file", "blue"),
    ("healthcare", "Healthcare", "heart", "red"),
    ("education", "Education", "cap", "indigo"),
    ("shopping", "Shopping", "bag", "pink"),
    ("entertainment", "Entertainment", "party", "violet"),
    ("giving", "Giving", "hand", "rose"),
    ("memberships", "Memberships", "users", "teal"),
    ("personal", "Personal", "user", "lime"),
    ("travel", "Travel", "plane", "cyan"),
    ("other", "Other", "tag", "gray"),
]

#: What the quick expense form opens on. Most entries are meals - the same
#: reasoning as DEFAULT_PAYER, and the same small saving repeated daily.
DEFAULT_CATEGORY_SLUG = "food"


def ensure_categories(household: Household) -> int:
    """Seeds the starter categories. Safe to re-run."""
    created = 0
    for index, (slug, name, icon, color) in enumerate(DEFAULT_CATEGORIES):
        _, made = Category.objects.get_or_create(
            household=household,
            slug=slug,
            defaults={"name": name, "icon": icon, "color": color, "sort_order": index},
        )
        created += int(made)
    return created


def sync_occurrences(item: Item, today: date) -> int:
    """Brings an item's scheduled payments in line with its current schedule.

    Deliberately conservative about removal: anything already settled - paid,
    skipped, cancelled - is history and is never touched. Only *future*
    scheduled rows that the schedule no longer produces are cleared, so editing
    a due date cannot quietly erase a record of money that moved.

    Idempotent: the unique index on (item, due_date) means a second run inserts
    nothing.
    """
    if item.amount is None or not item.carries_money:
        return 0

    anchor = item.start_date or item.next_date
    if anchor is None:
        return 0

    # A closed item stops generating. Its history stays exactly as it is.
    if item.status in CLOSED_STATUSES:
        Payment.objects.filter(
            item=item, status=STATUS_SCHEDULED, due_date__gte=today
        ).delete()
        return 0

    window_end = add_months(today, OCCURRENCE_WINDOW_MONTHS)
    start_from = item.next_date or today

    wanted = generate_occurrences(
        anchor, item.recurrence, after=start_from, until=window_end
    )
    wanted_set = set(wanted)

    # Drop future scheduled rows the current schedule no longer produces.
    Payment.objects.filter(
        item=item, status=STATUS_SCHEDULED, due_date__gte=today
    ).exclude(due_date__in=wanted_set).delete()

    existing = set(
        Payment.objects.filter(item=item, due_date__in=wanted_set).values_list(
            "due_date", flat=True
        )
    )

    amount = to_money(item.amount)
    new_rows = [
        Payment(
            household=item.household,
            item=item,
            amount=amount,
            currency=item.currency,
            due_date=due,
            status=STATUS_SCHEDULED,
            sequence_no=index + 1 if item.is_recurring else None,
        )
        for index, due in enumerate(wanted)
        if due not in existing
    ]
    if new_rows:
        Payment.objects.bulk_create(new_rows, ignore_conflicts=True)
    return len(new_rows)


@transaction.atomic
def settle_payment(
    payment: Payment,
    *,
    paid_date: date | None = None,
    auto_marked: bool = False,
    today: date | None = None,
) -> bool:
    """Marks one occurrence paid and moves the item on.

    Returns False when there was nothing to do - already paid, which makes a
    double submit harmless rather than an error.
    """
    if payment.status == STATUS_PAID:
        return False

    today = today or timezone.localdate()
    payment.status = STATUS_PAID
    payment.paid_date = paid_date or payment.due_date
    payment.auto_marked = auto_marked
    payment.save(update_fields=["status", "paid_date", "auto_marked", "updated_at"])

    item = payment.item

    if item.frequency == FREQUENCY_NONE:
        # A one-off is finished the moment its single occurrence is paid.
        item.status = STATUS_SETTLED
        item.settled_at = timezone.now()
        item.save(update_fields=["status", "settled_at", "updated_at"])
        return True

    anchor = item.start_date or payment.due_date
    following = advance_to(anchor, item.recurrence, payment.due_date + timedelta(days=1))
    if following:
        item.next_date = following
        item.save(update_fields=["next_date", "updated_at"])
        sync_occurrences(item, today)
    return True


@transaction.atomic
def unsettle_payment(payment: Payment) -> bool:
    """Undoes a settlement, for the inevitable mis-click."""
    if payment.status != STATUS_PAID:
        return False

    payment.status = STATUS_SCHEDULED
    payment.paid_date = None
    payment.auto_marked = False
    payment.save(update_fields=["status", "paid_date", "auto_marked", "updated_at"])

    item = payment.item
    changed = []
    if item.status == STATUS_SETTLED:
        item.status = "pending"
        item.settled_at = None
        changed += ["status", "settled_at"]
    # The item's next date should not be past a payment that is outstanding
    # again, or the dashboard would keep quiet about money that is still owed.
    if item.next_date is None or item.next_date > payment.due_date:
        item.next_date = payment.due_date
        changed.append("next_date")
    if changed:
        item.save(update_fields=changed + ["updated_at"])
    return True


@transaction.atomic
def skip_payment(payment: Payment) -> bool:
    """Marks an occurrence as deliberately not paid, and moves on."""
    if payment.status != STATUS_SCHEDULED:
        return False
    payment.status = "skipped"
    payment.save(update_fields=["status", "updated_at"])

    item = payment.item
    if item.is_recurring:
        anchor = item.start_date or payment.due_date
        following = advance_to(
            anchor, item.recurrence, payment.due_date + timedelta(days=1)
        )
        if following:
            item.next_date = following
            item.save(update_fields=["next_date", "updated_at"])
    return True


def settle_due_auto_pay(household: Household, today: date) -> list[Payment]:
    """Records the standing orders that should have gone out by now.

    This is the hand-operated stand-in for the background sweep the original
    had. There is no always-on worker here, so instead of the app deciding on
    its own that money moved, a person presses a button and this records
    exactly the occurrences a standing order would have covered.

    Each one is flagged ``auto_marked`` so an assumed payment never reads the
    same as one somebody actually checked against a statement.
    """
    due = (
        Payment.objects.filter(
            household=household,
            status=STATUS_SCHEDULED,
            due_date__lte=today,
            item__auto_pay=True,
        )
        .exclude(item__status__in=CLOSED_STATUSES)
        .select_related("item")
        .order_by("due_date")
    )

    settled: list[Payment] = []
    for payment in list(due):
        # paid_date is the due date, not today: the standing order ran when it
        # was due, not when somebody got round to pressing the button.
        if settle_payment(payment, paid_date=payment.due_date, auto_marked=True, today=today):
            settled.append(payment)
    return settled


def household_for(user) -> Household:
    """The viewer's household, created on first use.

    Everything is scoped through here, so a user who somehow has none gets a
    working private one rather than a crash.
    """
    if user.household_id:
        return user.household
    household = Household.objects.create(name="Household")
    ensure_categories(household)
    user.household = household
    user.save(update_fields=["household"])
    return household


def known_payers(household: Household) -> list[str]:
    """Everyone this household has actually attributed something to.

    The two members always appear, even before either has paid for anything,
    so the filters are not empty on a fresh install. Anybody else who has been
    recorded as paying follows, alphabetically - otherwise a guest could be
    stored on an item and then be unfilterable, which looks like the entry was
    lost.
    """
    from .domain.payers import PAYERS

    recorded = (
        Item.objects.filter(household=household)
        .exclude(paid_by="")
        .values_list("paid_by", flat=True)
        .distinct()
    )
    extras = sorted({name for name in recorded if name not in PAYERS})
    return list(PAYERS) + extras


def payer_totals(items, payers: list[str]) -> dict[str, Decimal]:
    """What each person's share of a set of items comes to."""
    return {
        payer: to_money(sum((item.share_of(payer) for item in items), Decimal("0.00")))
        for payer in payers
    }
