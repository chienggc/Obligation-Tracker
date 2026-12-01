"""Forms.

The interesting one is :class:`ItemForm`, which has to turn three different
ways of saying "who pays" into one consistent pair of fields.
"""

from __future__ import annotations

from decimal import Decimal

from django import forms
from django.contrib.auth.forms import AuthenticationForm

from .domain.money import MoneyError, to_money
from .domain.payers import (
    DEFAULT_PAYER,
    MAX_PAYER_NAME,
    OTHER_PAYER,
    PAYERS,
    Share,
    clean_payer_name,
    is_household_payer,
    shares_to_json,
    split_evenly,
    validate_splits,
)
from .domain.recurrence import FREQUENCY_CUSTOM, FREQUENCY_NONE
from .models import Category, Item

#: Asked on every item now, split or not. A split item IS paid by somebody -
#: that is the entire basis of "Yasmin owes Choon 50" - and the old code
#: blanked it on the grounds that a shared cost belongs to the pair. True for
#: dividing a bill, exactly backwards for settling one.
SPLIT_NEEDS_PAYER = "Who paid? A split needs this to work out who owes whom."
SPLIT_PAYER_MUST_BE_HOUSEHOLD = (
    "A split is between Choon and Yasmin, so one of them must have paid."
)


def check_split_payer(form, payer: str) -> bool:
    """Records an error and returns False when `payer` cannot own a split."""
    if not payer:
        form.add_error("paid_by", SPLIT_NEEDS_PAYER)
        return False
    if not is_household_payer(payer):
        form.add_error("paid_by", SPLIT_PAYER_MUST_BE_HOUSEHOLD)
        return False
    return True



def date_widget() -> forms.DateInput:
    """A native date picker that actually shows the value it was given.

    `<input type="date">` takes YYYY-MM-DD and nothing else, whatever the
    locale - the browser then displays it in the reader's own format. Django
    localises on the way out instead, and with LANGUAGE_CODE "en-gb" that
    emits `value="01/12/2026"`, which the browser cannot parse and renders as
    an empty box.

    The nasty part is how it looks: the value is right there in the HTML, so
    the server looks correct and only the screen is wrong. It made the quick
    expense form appear to have no default date, and made every item edit
    start with its due date blank.
    """
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


SPLIT_SOLO = "solo"
SPLIT_EVEN = "even"
SPLIT_CUSTOM = "custom"

SPLIT_CHOICES = [
    (SPLIT_SOLO, "One person paid"),
    (SPLIT_EVEN, "Split 50/50"),
    (SPLIT_CUSTOM, "Split by amount"),
]

#: The payer dropdown: the two household members, then anybody else.
PAID_BY_CHOICES = [(p, p) for p in PAYERS] + [
    (OTHER_PAYER, "Someone else…"),
    ("", "Not set"),
]


def resolve_paid_by(cleaned: dict, known: list[str] | None = None) -> str:
    """Turns the dropdown plus the free-text box into one stored name.

    Shared by both forms so they cannot drift. Returns "" for "Not set",
    and raises ValueError when "Someone else" was picked without a name -
    silently storing nothing there would look like the choice was ignored.
    """
    known = known or []
    choice = cleaned.get("paid_by") or ""
    if choice != OTHER_PAYER:
        return clean_payer_name(choice, known)

    name = clean_payer_name(cleaned.get("paid_by_other"), known)
    if not name:
        raise ValueError("Who paid? Enter a name, or pick someone from the list.")
    return name


class EmailLoginForm(AuthenticationForm):
    """Login by email address or short username.

    A plain CharField rather than an EmailField: validating the shape here
    would reject "choon" before the backend ever got to look it up.
    """

    username = forms.CharField(
        label="Email or username",
        widget=forms.TextInput(
            attrs={"autocomplete": "username", "autofocus": True}
        ),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class KnownPayersMixin:
    """Supplies the names a typed payer should be snapped against."""

    household = None

    def _known_payers(self) -> list[str]:
        if self.household is None:
            return []
        from .services import known_payers

        return known_payers(self.household)


class ItemForm(KnownPayersMixin, forms.ModelForm):
    """Create and edit an obligation.

    Splitting is presented as a mode plus two optional amounts rather than as
    raw JSON, because "split 50/50" is the common case and making somebody type
    two halves that must add up exactly is a trap.
    """

    split_mode = forms.ChoiceField(
        choices=SPLIT_CHOICES, initial=SPLIT_SOLO, widget=forms.RadioSelect
    )
    share_choon = forms.DecimalField(
        required=False, max_digits=14, decimal_places=2, label="Choon's share"
    )
    share_yasmin = forms.DecimalField(
        required=False, max_digits=14, decimal_places=2, label="Yasmin's share"
    )

    paid_by = forms.ChoiceField(
        choices=PAID_BY_CHOICES,
        required=False,
        initial=DEFAULT_PAYER,
        label="Paid by",
    )
    paid_by_other = forms.CharField(
        required=False,
        max_length=MAX_PAYER_NAME,
        label="Their name",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Mum, Brandon, Joey"}),
    )

    # Declared rather than inherited from the model so `assume_scheme` can be
    # set: Django 5.2's default of "http" is deprecated, and somebody pasting
    # "bank.example.com" means https.
    action_url = forms.URLField(
        required=False, assume_scheme="https", label="Pay / manage link"
    )
    document_url = forms.URLField(
        required=False, assume_scheme="https", label="Document link"
    )

    class Meta:
        model = Item
        fields = [
            "name",
            "type",
            "category",
            "status",
            "amount",
            "currency",
            "paid_by",
            "frequency",
            "custom_interval_count",
            "custom_interval_unit",
            "auto_pay",
            "next_date",
            "expiry_date",
            "provider",
            "action_url",
            "document_url",
            "description",
            "notes",
        ]
        widgets = {
            "next_date": date_widget(),
            "expiry_date": date_widget(),
            "description": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 3}),
            "amount": forms.NumberInput(attrs={"step": "0.01", "inputmode": "decimal"}),
        }
        labels = {
            "next_date": "Due date",
            "auto_pay": "Paid automatically by the bank",
        }
        help_texts = {
            "auto_pay": "Included when you settle what's due from the dashboard.",
            "document_url": "A link to the document, rather than an upload.",
        }

    def __init__(self, *args, household=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.household = household

        if household is not None:
            self.fields["category"].queryset = Category.objects.filter(
                household=household
            )
        self.fields["category"].empty_label = "No category"
        # An existing item paid by somebody outside the household opens on
        # "Someone else" with the name filled in, rather than silently losing
        # it because it is not one of the listed options.
        instance_payer = getattr(self.instance, "paid_by", "") or ""
        if instance_payer and instance_payer not in PAYERS:
            # Assigned, not setdefault: a ModelForm has already filled
            # `initial` from the instance, so "Mum" is sitting in there and a
            # setdefault would leave it — selecting an option the dropdown does
            # not have, which renders as nothing chosen and drops the name on
            # the next save. Only touches `initial`, so a bound form
            # re-rendered with errors still shows what was submitted.
            self.initial["paid_by"] = OTHER_PAYER
            self.initial["paid_by_other"] = instance_payer

        # Reflect however the instance is currently attributed, so opening an
        # existing split item shows it as a split rather than resetting it.
        instance: Item | None = kwargs.get("instance") or self.instance
        if instance and instance.pk and instance.is_split:
            shares = {s.payer: s.amount for s in instance.shares}
            even = split_evenly(instance.amount or Decimal("0.00"))
            is_even = {s.payer: s.amount for s in even} == shares
            self.fields["split_mode"].initial = SPLIT_EVEN if is_even else SPLIT_CUSTOM
            self.fields["share_choon"].initial = shares.get("Choon")
            self.fields["share_yasmin"].initial = shares.get("Yasmin")

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("split_mode") or SPLIT_SOLO
        amount = cleaned.get("amount")
        frequency = cleaned.get("frequency")

        if frequency == FREQUENCY_CUSTOM:
            if not cleaned.get("custom_interval_count"):
                self.add_error("custom_interval_count", "How many?")
            if not cleaned.get("custom_interval_unit"):
                self.add_error("custom_interval_unit", "Days, weeks, months or years?")

        if mode == SPLIT_SOLO:
            cleaned["_splits"] = None
            try:
                cleaned["paid_by"] = resolve_paid_by(cleaned, self._known_payers())
            except ValueError as exc:
                self.add_error("paid_by_other", str(exc))
            return cleaned

        if amount is None:
            self.add_error("amount", "A split needs an amount to divide.")
            return cleaned

        try:
            total = to_money(amount)
        except MoneyError as exc:
            self.add_error("amount", str(exc))
            return cleaned

        if mode == SPLIT_EVEN:
            shares = split_evenly(total)
        else:
            shares = [
                Share("Choon", to_money(cleaned.get("share_choon") or 0)),
                Share("Yasmin", to_money(cleaned.get("share_yasmin") or 0)),
            ]
            reason = validate_splits(total, shares)
            if reason:
                # Shown against the shares, not the total: the amount is
                # usually right and the shares are what need adjusting.
                self.add_error("share_choon", reason)
                return cleaned

        cleaned["_splits"] = shares_to_json(shares)

        # Who fronted the money, kept rather than blanked. Without it the
        # shares are symmetrical and no debt can be derived from them.
        try:
            payer = resolve_paid_by(cleaned, self._known_payers())
        except ValueError as exc:
            self.add_error("paid_by_other", str(exc))
            return cleaned
        if not check_split_payer(self, payer):
            return cleaned
        cleaned["paid_by"] = payer
        return cleaned

    def save(self, commit=True):
        item = super().save(commit=False)
        item.splits = self.cleaned_data.get("_splits")
        if item.frequency != FREQUENCY_CUSTOM:
            item.custom_interval_count = None
            item.custom_interval_unit = ""
        # The anchor occurrences are generated from. Set once, on creation, so
        # later edits to the due date move the series without losing the
        # original cadence.
        if item.start_date is None:
            item.start_date = item.next_date
        if self.household is not None:
            item.household = self.household
        if commit:
            item.save()
        return item


class QuickExpenseForm(KnownPayersMixin, forms.Form):
    """The fast path: an expense that already happened.

    Most entries are this - a meal, a fare, a grocery run - so it is worth a
    form that asks four things instead of twenty.
    """

    name = forms.CharField(max_length=200, label="What")
    amount = forms.DecimalField(max_digits=14, decimal_places=2, label="How much")
    currency = forms.ChoiceField(initial="SGD")
    spent_on = forms.DateField(widget=date_widget(), label="When")
    category = forms.ModelChoiceField(queryset=Category.objects.none(), required=False)
    split_mode = forms.ChoiceField(
        choices=SPLIT_CHOICES, initial=SPLIT_SOLO, widget=forms.RadioSelect
    )
    paid_by = forms.ChoiceField(
        choices=PAID_BY_CHOICES, required=False, initial=DEFAULT_PAYER, label="Paid by"
    )
    paid_by_other = forms.CharField(
        required=False,
        max_length=MAX_PAYER_NAME,
        label="Their name",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Mum, Brandon, Joey"}),
    )

    def __init__(self, *args, household=None, **kwargs):
        from .models import CURRENCIES

        super().__init__(*args, **kwargs)
        self.household = household
        self.fields["currency"].choices = CURRENCIES
        if household is not None:
            self.fields["category"].queryset = Category.objects.filter(
                household=household
            )
            # Opens on the category most entries use, so the common case is
            # one less tap. Only here, not on the full item form: defaulting
            # an insurance policy or a loan to Food & Dining would be wrong.
            if not self.is_bound and not self.initial.get("category"):
                from .services import DEFAULT_CATEGORY_SLUG

                default = Category.objects.filter(
                    household=household, slug=DEFAULT_CATEGORY_SLUG
                ).first()
                if default is not None:
                    self.fields["category"].initial = default.pk

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("split_mode") or SPLIT_SOLO
        amount = cleaned.get("amount")
        try:
            payer = resolve_paid_by(cleaned, self._known_payers())
        except ValueError as exc:
            self.add_error("paid_by_other", str(exc))
            return cleaned
        cleaned["paid_by"] = payer

        if mode == SPLIT_EVEN and amount is not None:
            cleaned["_splits"] = shares_to_json(split_evenly(to_money(amount)))
            # Kept, not blanked - see SPLIT_NEEDS_PAYER above.
            check_split_payer(self, payer)
        else:
            cleaned["_splits"] = None
        return cleaned
