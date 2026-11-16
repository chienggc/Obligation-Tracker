"""The kinds of obligation this app tracks, and their vocabulary."""

from __future__ import annotations

TYPE_PAYMENT = "payment"
TYPE_SUBSCRIPTION = "subscription"
TYPE_INSTALLMENT = "installment"
TYPE_LOAN = "loan"
TYPE_EXPIRATION = "expiration"
TYPE_INSURANCE = "insurance"
TYPE_TASK = "task"
TYPE_CUSTOM = "custom"

ITEM_TYPES = [
    TYPE_PAYMENT,
    TYPE_SUBSCRIPTION,
    TYPE_INSTALLMENT,
    TYPE_LOAN,
    TYPE_EXPIRATION,
    TYPE_INSURANCE,
    TYPE_TASK,
    TYPE_CUSTOM,
]

ITEM_TYPE_LABELS = {
    TYPE_PAYMENT: "Payment",
    TYPE_SUBSCRIPTION: "Subscription",
    TYPE_INSTALLMENT: "Installment",
    TYPE_LOAN: "Loan",
    TYPE_EXPIRATION: "Expiration",
    TYPE_INSURANCE: "Insurance",
    TYPE_TASK: "Task",
    TYPE_CUSTOM: "Custom",
}

ITEM_TYPE_CHOICES = [(t, ITEM_TYPE_LABELS[t]) for t in ITEM_TYPES]

#: Types whose pressing date is an expiry rather than a payment due date.
EXPIRY_DRIVEN_TYPES = {TYPE_EXPIRATION, TYPE_INSURANCE}

#: Types where a bank standing order is a plausible way to pay, so the
#: "paid automatically" flag is worth offering.
AUTO_PAY_TYPES = {
    TYPE_PAYMENT,
    TYPE_SUBSCRIPTION,
    TYPE_INSTALLMENT,
    TYPE_LOAN,
    TYPE_INSURANCE,
}

#: Types that carry money at all. A task does not.
MONEY_TYPES = {
    TYPE_PAYMENT,
    TYPE_SUBSCRIPTION,
    TYPE_INSTALLMENT,
    TYPE_LOAN,
    TYPE_INSURANCE,
    TYPE_CUSTOM,
}

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_SETTLED = "settled"
STATUS_SNOOZED = "snoozed"
STATUS_CANCELLED = "cancelled"

ITEM_STATUSES = [
    STATUS_PENDING,
    STATUS_IN_PROGRESS,
    STATUS_SETTLED,
    STATUS_SNOOZED,
    STATUS_CANCELLED,
]

ITEM_STATUS_LABELS = {
    STATUS_PENDING: "Pending",
    STATUS_IN_PROGRESS: "In progress",
    STATUS_SETTLED: "Settled",
    STATUS_SNOOZED: "Snoozed",
    STATUS_CANCELLED: "Cancelled",
}

ITEM_STATUS_CHOICES = [(s, ITEM_STATUS_LABELS[s]) for s in ITEM_STATUSES]

#: Statuses that stop an item generating or expecting anything further.
CLOSED_STATUSES = {STATUS_SETTLED, STATUS_CANCELLED}


def is_expiry_driven(item_type: str) -> bool:
    return item_type in EXPIRY_DRIVEN_TYPES


def carries_money(item_type: str) -> bool:
    return item_type in MONEY_TYPES
