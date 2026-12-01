"""The data model.

Scoped to a **household** rather than a user. The original scoped every row to
its owner and layered sharing on top; here two people share one tracker, so the
household is the unit and both members see everything. That removes a whole
class of "why can't I see Yasmin's expense" problems before they start.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.db import models
from django.urls import reverse

from .domain import urgency as urg
from .domain.item_types import (
    ITEM_STATUS_CHOICES,
    ITEM_TYPE_CHOICES,
    STATUS_PENDING,
    TYPE_PAYMENT,
    carries_money,
)
from .domain.money import ZERO, to_money
from .domain.payers import (
    PAYER_CHOICES,
    Share,
    describe_shares,
    share_for,
    shares_from_json,
)
from .domain.payments import (
    PAYMENT_STATUS_CHOICES,
    STATUS_SCHEDULED,
    effective_status,
)
from .domain.recurrence import (
    FREQUENCY_CHOICES,
    FREQUENCY_NONE,
    INTERVAL_UNIT_CHOICES,
    Recurrence,
    describe_frequency,
)

CURRENCIES = [
    ("SGD", "Singapore Dollar"),
    ("MYR", "Malaysian Ringgit"),
    ("USD", "US Dollar"),
    ("EUR", "Euro"),
    ("GBP", "British Pound"),
    ("JPY", "Japanese Yen"),
    ("AUD", "Australian Dollar"),
    ("NZD", "New Zealand Dollar"),
    ("CNY", "Chinese Yuan"),
    ("HKD", "Hong Kong Dollar"),
    ("THB", "Thai Baht"),
    ("VND", "Vietnamese Dong"),
    ("INR", "Indian Rupee"),
]


class Household(models.Model):
    """One shared tracker. In practice there is exactly one."""

    name = models.CharField(max_length=120, default="Household")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name


class UserManager(BaseUserManager):
    """Email is the identifier; there are no usernames to remember."""

    use_in_migrations = True

    def _create(self, email: str, password: str | None, **extra):
        if not email:
            raise ValueError("An email address is required")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, **extra)

    def create_superuser(self, email: str, password: str | None = None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self._create(email, password, **extra)


class User(AbstractUser):
    email = models.EmailField(unique=True)

    #: An optional short name to sign in with.
    #:
    #: Email stays the canonical identifier - it is what USERNAME_FIELD points
    #: at, so `createsuperuser` and password reset keep working on it. This is
    #: a convenience alias on top, because typing "choon" on a phone keyboard
    #: beats typing an address. Null rather than blank when unset, so several
    #: accounts without one do not collide on the unique index.
    username = models.CharField(
        max_length=40,
        unique=True,
        null=True,
        blank=True,
        validators=[UnicodeUsernameValidator()],
        help_text="Optional. A short name to sign in with instead of your email.",
    )

    household = models.ForeignKey(
        "Household",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="members",
    )
    #: Which payer this account acts as, so "my share" means something.
    payer_name = models.CharField(
        max_length=40, choices=PAYER_CHOICES, blank=True, default=""
    )
    timezone = models.CharField(max_length=64, default="Asia/Singapore")
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="SGD")

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    objects = UserManager()

    def __str__(self) -> str:
        return self.email

    @property
    def display_name(self) -> str:
        return self.get_full_name() or self.payer_name or self.email


class Category(models.Model):
    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="categories"
    )
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80)
    icon = models.CharField(max_length=40, default="tag")
    color = models.CharField(max_length=20, default="gray")
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["household", "slug"], name="unique_category_slug_per_household"
            )
        ]
        verbose_name_plural = "categories"

    def __str__(self) -> str:
        return self.name


class ItemQuerySet(models.QuerySet):
    def live(self):
        """Everything still being tracked."""
        return self.exclude(status__in=["settled", "cancelled"])

    def involving(self, payer: str):
        """Items attributed to one person, solo or through a split.

        The split case is a JSON containment test in Postgres; on SQLite it is
        a substring match on the serialised JSON, which is good enough because
        payer names are a short fixed list that cannot collide with an amount.
        """
        return self.filter(
            models.Q(paid_by=payer) | models.Q(splits__icontains=f'"{payer}"')
        )


class Item(models.Model):
    """An obligation: a bill, a subscription, a loan, a document that expires."""

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="items"
    )
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    type = models.CharField(
        max_length=20, choices=ITEM_TYPE_CHOICES, default=TYPE_PAYMENT
    )
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="items"
    )
    provider = models.CharField(max_length=160, blank=True, default="")
    status = models.CharField(
        max_length=20, choices=ITEM_STATUS_CHOICES, default=STATUS_PENDING
    )

    currency = models.CharField(max_length=3, choices=CURRENCIES, default="SGD")
    #: Null for things that cost nothing, such as a task.
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)

    #: Who paid. Empty when nobody is attributed, or when the cost is split.
    #:
    #: Deliberately not constrained to `PAYER_CHOICES`: the two household
    #: members are the common case and what a split divides between, but a
    #: guest or a parent can pay for something and that is worth recording.
    #: The form offers the pair plus "Someone else", and normalises what is
    #: typed (see domain.payers.clean_payer_name).
    paid_by = models.CharField(max_length=40, blank=True, default="")
    #: A division of `amount`: [{"payer": "Choon", "amount": "5.80"}, ...].
    #: The shares always sum exactly to the total.
    #:
    #: `paid_by` is kept alongside this and says who was actually out of
    #: pocket. It used to be blanked here, on the grounds that a shared cost
    #: belongs to the pair rather than to one person - true for dividing a
    #: bill, and exactly backwards for settling one. The shares are
    #: symmetrical, so who fronted the money is the only thing that makes
    #: "Yasmin owes Choon 50" meaningful. Items created before that changed
    #: have no payer, and simply produce no debt.
    splits = models.JSONField(null=True, blank=True)

    frequency = models.CharField(
        max_length=20, choices=FREQUENCY_CHOICES, default=FREQUENCY_NONE
    )
    custom_interval_count = models.PositiveIntegerField(null=True, blank=True)
    custom_interval_unit = models.CharField(
        max_length=10, choices=INTERVAL_UNIT_CHOICES, blank=True, default=""
    )

    #: The bank pays this on a standing order. Nothing sweeps it automatically
    #: here - there is no always-on worker - but the "settle what's due" action
    #: uses it to know which items it may touch without asking.
    auto_pay = models.BooleanField(default=False)

    #: The anchor occurrences are generated from.
    start_date = models.DateField(null=True, blank=True)
    #: Next time money is due, or the task is due.
    next_date = models.DateField(null=True, blank=True)
    #: For things that expire rather than recur.
    expiry_date = models.DateField(null=True, blank=True)

    #: Where to go to deal with it. A link rather than an upload, because
    #: 512 MB of shared hosting is no place for scanned documents.
    action_url = models.URLField(max_length=500, blank=True, default="")
    document_url = models.URLField(max_length=500, blank=True, default="")

    notes = models.TextField(blank=True, default="")
    #: Import provenance, e.g. "Imported from Oct 2026 card statement".
    source = models.CharField(max_length=120, blank=True, default="")

    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ItemQuerySet.as_manager()

    class Meta:
        ordering = ["-next_date", "-created_at"]
        indexes = [
            models.Index(fields=["household", "next_date"]),
            models.Index(fields=["household", "status"]),
            models.Index(fields=["household", "type"]),
            models.Index(fields=["household", "paid_by"]),
        ]

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self) -> str:
        return reverse("item_detail", args=[self.pk])

    # -- derived -------------------------------------------------------------

    @property
    def recurrence(self) -> Recurrence:
        return Recurrence(
            frequency=self.frequency,
            custom_interval_count=self.custom_interval_count,
            custom_interval_unit=self.custom_interval_unit or None,
        )

    @property
    def is_recurring(self) -> bool:
        return self.frequency != FREQUENCY_NONE

    @property
    def frequency_label(self) -> str:
        return describe_frequency(self.recurrence)

    @property
    def shares(self) -> list[Share]:
        return shares_from_json(self.splits)

    @property
    def is_split(self) -> bool:
        return bool(self.splits)

    @property
    def split_label(self) -> str:
        return describe_shares(self.shares)

    @property
    def attribution(self) -> str:
        """"Paid by Choon", or the split breakdown."""
        if self.is_split:
            return self.split_label
        return f"Paid by {self.paid_by}" if self.paid_by else "Not attributed"

    @property
    def carries_money(self) -> bool:
        return carries_money(self.type)

    def urgency(self, today: date) -> str:
        return urg.item_urgency(
            status=self.status,
            item_type=self.type,
            next_date=self.next_date,
            expiry_date=self.expiry_date,
            today=today,
        )

    def severity(self, today: date) -> str:
        return urg.severity_of(self.urgency(today))

    def headline(self, today: date) -> str:
        """The one line that says where this item stands."""
        if self.status in ("settled", "cancelled"):
            return self.get_status_display()
        if self.expiry_date and self.type in ("expiration", "insurance"):
            return urg.describe_timing(self.expiry_date, today, expiring=True)
        if self.next_date:
            return urg.describe_timing(self.next_date, today)
        return "No date set"

    def share_of(self, payer: str) -> Decimal:
        if self.amount is None:
            return ZERO
        return share_for(payer, self.amount, self.paid_by or None, self.shares)


class PaymentQuerySet(models.QuerySet):
    def outstanding(self):
        return self.filter(status=STATUS_SCHEDULED)

    def in_range(self, start: date, end: date):
        """Anything due or paid inside the window.

        Both dates matter: a payment due in September but paid in October
        belongs to October's figures, and one due in October and still unpaid
        belongs to October's too.
        """
        return self.filter(
            models.Q(due_date__range=(start, end))
            | models.Q(paid_date__range=(start, end))
        )


class Payment(models.Model):
    """One occurrence of an item, past or future."""

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="payments"
    )
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="payments")

    #: 1-based position for installments; null for open-ended recurrences.
    sequence_no = models.PositiveIntegerField(null=True, blank=True)

    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="SGD")

    due_date = models.DateField()
    paid_date = models.DateField(null=True, blank=True)

    #: Never holds "overdue". That is derived from due_date against today, so
    #: it cannot go stale overnight and needs no job to maintain it - which is
    #: what lets this app run with no background worker at all.
    status = models.CharField(
        max_length=20, choices=PAYMENT_STATUS_CHOICES, default=STATUS_SCHEDULED
    )

    #: Recorded because a standing order was assumed to have run, rather than
    #: because a person confirmed it. Kept apart from a confirmed payment so a
    #: mandate that silently stops is still noticeable.
    auto_marked = models.BooleanField(default=False)

    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PaymentQuerySet.as_manager()

    class Meta:
        ordering = ["due_date", "id"]
        constraints = [
            # Generating occurrences twice cannot produce two rows for one due
            # date, which is what makes the generator safe to re-run.
            models.UniqueConstraint(
                fields=["item", "due_date"], name="unique_payment_per_item_due_date"
            )
        ]
        indexes = [
            models.Index(fields=["household", "due_date"]),
            models.Index(fields=["household", "status"]),
            models.Index(fields=["household", "paid_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.item.name} {self.due_date}"

    def effective_status(self, today: date) -> str:
        return effective_status(self.due_date, self.status, today)

    def is_overdue(self, today: date) -> bool:
        return self.effective_status(today) == "overdue"

    @property
    def money(self) -> Decimal:
        return to_money(self.amount)


class Settlement(models.Model):
    """A repayment between the two people who share this household.

    A split item says a cost was divided; `Item.paid_by` says who was out of
    pocket. Those two together make a debt. This records that the debt was
    squared up.

    So "pending" is a debt with no settlement row and "paid" is one with -
    nothing is stored on the item, and the balance stays derived. That is the
    same principle that keeps overdue derived from a due date: a status nobody
    has to maintain cannot go stale, and this app has no background worker to
    maintain one with.
    """

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="settlements"
    )

    #: The debt being settled. Null is reserved for a lump-sum transfer that
    #: belongs to no single item; not offered in the UI yet, but the column
    #: leaves room rather than forcing a migration later.
    item = models.ForeignKey(
        Item,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="settlements",
    )

    #: Who owed, and who was owed. Stored rather than recomputed, so a later
    #: edit to the item cannot silently rewrite the history of a repayment
    #: that really happened.
    debtor = models.CharField(max_length=40)
    creditor = models.CharField(max_length=40)

    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="SGD")

    settled_on = models.DateField()

    #: Who pressed the button. When two people share a ledger, "who said this
    #: was paid" is the question that comes up when they disagree about it.
    settled_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-settled_on", "-id"]
        indexes = [models.Index(fields=["household", "settled_on"])]
        constraints = [
            # One repayment per debt. Without this a double-tap, or two people
            # pressing Settle at once, would halve the outstanding balance
            # twice over.
            models.UniqueConstraint(
                fields=["item"],
                condition=models.Q(item__isnull=False),
                name="one_settlement_per_item",
            )
        ]

    def __str__(self) -> str:
        return f"{self.debtor} paid {self.creditor} {self.currency} {self.amount}"
