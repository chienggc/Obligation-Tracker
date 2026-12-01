"""Views.

Every page is scoped through :func:`household_for`, so a request can only ever
reach its own household's rows. Nothing here stores state the domain layer can
derive: overdue-ness in particular is computed per request rather than written
down, which is what lets this app run with no background job at all.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .domain.dates import (
    add_months,
    days_between,
    describe_months,
    month_bounds,
    month_key,
    parse_month_key,
    today_in,
)
from .domain.item_types import ITEM_TYPE_LABELS
from .domain.money import ZERO, sum_by_currency, to_money
from .domain.payers import PAYERS
from .domain.settlements import Debt, counterpart, debt_from, summarise
from .domain.payments import PaymentLike, combine_totals, monthly_totals, paid_percent
from .forms import ItemForm, QuickExpenseForm
from .models import Category, Item, Payment, Settlement
from .services import (
    household_for,
    known_payers,
    settle_due_auto_pay,
    settle_payment,
    skip_payment,
    sync_occurrences,
    unsettle_payment,
)

#: How many upcoming payments the dashboard shows before it stops being a
#: summary and starts being a list.
UPCOMING_LIMIT = 8

#: Rows per page. Long lists are slow to render and slower to read, and on
#: the free tier rendering is the scarce resource.
PAGE_SIZE = 20

#: What the size control offers. Bounded, so a crafted ?per_page=100000
#: cannot be used to make the server render everything at once.
PAGE_SIZES = [20, 50, 100]


def _today(request: HttpRequest) -> date:
    return today_in(getattr(request.user, "timezone", None) or "Asia/Singapore")


def _safe_next(request: HttpRequest, fallback: str) -> str:
    """Where to go after an action.

    Validated, because it arrives in a form field: taking it on trust would
    turn every "mark paid" button into an open redirect.
    """
    candidate = request.POST.get("next") or request.GET.get("next")
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return fallback


def _resolve_payer(requested: str, known: list[str]) -> str:
    """The canonical spelling of a requested payer, or "" for no filter.

    Matched case-insensitively on purpose. A filter that quietly does nothing
    because the link said "Mum" and the row says "mum" shows every item and
    reads as though the filtered ones were lost - which is worse than showing
    none.
    """
    requested = (requested or "").strip()
    if not requested:
        return ""
    for name in known:
        if requested.casefold() == name.casefold():
            return name
    return ""


def _per_page(request: HttpRequest, scope: str) -> int:
    """How many rows this reader wants, remembered between visits.

    Kept in the session rather than only the URL: somebody who chooses 100 per
    page means it for the rest of the sitting, not just for the link they
    happened to click. Stored per list, because the right page size for the
    item list is not the right one for the finance table.
    """
    key = f"per_page_{scope}"
    raw = request.GET.get("per_page")
    if raw is not None:
        try:
            value = int(raw)
        except ValueError:
            value = PAGE_SIZE
        if value in PAGE_SIZES:
            request.session[key] = value
            return value
    stored = request.session.get(key)
    return stored if stored in PAGE_SIZES else PAGE_SIZE


def _paginate(rows, request: HttpRequest, scope: str = "list") -> dict:
    """One page of `rows`, plus everything the controls need.

    Django's Paginator rather than a hand-rolled offset: it already handles the
    out-of-range and not-a-number cases, and `get_elided_page_range` keeps the
    control to a readable width instead of printing nine pages of numbers.

    A bounded page matters here beyond tidiness. The free tier allows 100 CPU
    seconds a day, so rendering every row each time somebody opens a list is
    the one cost worth keeping predictable.
    """
    per_page = _per_page(request, scope)
    paginator = Paginator(rows, per_page)

    try:
        number = int(request.GET.get("page") or 1)
    except ValueError:
        number = 1
    # Below 1 is nonsense, and Paginator.get_page answers it with the *last*
    # page, which is a strange place to land. Clamp to the first.
    number = max(number, 1)
    # Past the end is different: a filter can narrow the list under somebody
    # who had already paged forward, and the last page beats an error there.
    page = paginator.get_page(number)

    return {
        "page": page,
        "paginator": paginator,
        "rows": list(page.object_list),
        "total": paginator.count,
        "per_page": per_page,
        "size_options": PAGE_SIZES,
        "scope": scope,
        "page_range": list(
            paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
        ),
        "ellipsis": Paginator.ELLIPSIS,
        "base": _page_query(request),
        # For the size form, which is a GET of its own and would otherwise drop
        # every filter the moment somebody changed how many rows to show.
        "carry": _carry_params(request),
    }


def _carry_params(request: HttpRequest) -> list[tuple[str, str]]:
    """Current filters as hidden-input pairs, minus paging."""
    pairs = []
    for key in request.GET:
        if key in {"page", "per_page"}:
            continue
        for value in request.GET.getlist(key):
            pairs.append((key, value))
    return pairs


def _page_query(request: HttpRequest) -> str:
    """The query string without `page`, so the controls keep every filter.

    Without this, turning to page 2 would quietly drop the payer and month a
    reader had chosen and show them a different list entirely.
    """
    params = request.GET.copy()
    params.pop("page", None)
    encoded = params.urlencode()
    return f"{encoded}&" if encoded else ""


def _currency_order(currencies: list[str], main: str) -> list[str]:
    """The viewer's own currency first, then the rest alphabetically.

    Alphabetical alone put MYR above SGD, so a month containing one Malaysian
    trip led with MYR and read as though that were the month's main story.
    """
    present = list(currencies) or [main]
    rest = sorted(c for c in present if c != main)
    return ([main] if main in present else []) + rest


def _likes(payments, amount_of=None) -> list[PaymentLike]:
    return [
        PaymentLike(
            due_date=p.due_date,
            status=p.status,
            amount=amount_of(p) if amount_of else to_money(p.amount),
            currency=p.currency,
            paid_date=p.paid_date,
        )
        for p in payments
    ]


# --- dashboard --------------------------------------------------------------


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)

    start, end = month_bounds(today.year, today.month)
    this_month = list(
        Payment.objects.filter(household=household).in_range(start, end).select_related("item")
    )
    totals = monthly_totals(_likes(this_month), month_key(today), today)

    upcoming = list(
        Payment.objects.filter(household=household, status="scheduled")
        .exclude(item__status__in=["settled", "cancelled"])
        .select_related("item", "item__category")
        .order_by("due_date")[:UPCOMING_LIMIT]
    )

    # Things that expire rather than recur - passports, permits, insurance.
    expiring = list(
        Item.objects.filter(household=household, expiry_date__isnull=False)
        .live()
        .filter(expiry_date__lte=add_months(today, 3))
        .order_by("expiry_date")[:5]
    )

    auto_pay_due = (
        Payment.objects.filter(
            household=household,
            status="scheduled",
            due_date__lte=today,
            item__auto_pay=True,
        )
        .exclude(item__status__in=["settled", "cancelled"])
        .count()
    )

    currencies = _currency_order(totals.currencies, request.user.currency)
    panels = [
        {
            "currency": c,
            "expected": totals.expected.get(c, ZERO),
            "paid": totals.paid.get(c, ZERO),
            "remaining": totals.remaining.get(c, ZERO),
            "overdue": totals.overdue.get(c, ZERO),
            "percent": paid_percent(totals, c),
        }
        for c in currencies
    ]

    return render(
        request,
        "tracker/dashboard.html",
        {
            "month_label": describe_months([month_key(today)]),
            "panels": panels,
            "upcoming": [
                {
                    "payment": p,
                    "days": days_between(today, p.due_date),
                    "overdue": p.is_overdue(today),
                }
                for p in upcoming
            ],
            # headline is computed here rather than in the template: it needs
            # `today`, and a Django template cannot pass an argument to a method.
            "expiring": [
                {"item": i, "urgency": i.urgency(today), "headline": i.headline(today)}
                for i in expiring
            ],
            "auto_pay_due": auto_pay_due,
        },
    )


# --- items ------------------------------------------------------------------


@login_required
def item_list(request: HttpRequest) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)

    query = (request.GET.get("q") or "").strip()
    payer = request.GET.get("payer") or ""
    # Everything by default, not just what is outstanding. This tracker is
    # mostly a log of expenses that have already been paid, so defaulting to
    # "active" hid all 178 of them behind a filter nobody had touched.
    status = request.GET.get("status") or "all"
    # Several categories, like Finance. Repeated ?cat= params rather than one
    # delimited value, so a name containing a comma cannot split itself in two.
    selected_cats = [c for c in request.GET.getlist("cat") if c]

    items = Item.objects.filter(household=household).select_related("category")

    if status == "live":
        items = items.live()
    elif status in ("settled", "cancelled", "pending", "snoozed", "in_progress"):
        items = items.filter(status=status)

    if query:
        items = items.filter(
            Q(name__icontains=query)
            | Q(provider__icontains=query)
            | Q(notes__icontains=query)
            | Q(category__name__icontains=query)
        )
    payers = known_payers(household)
    payer = _resolve_payer(payer, payers)
    if payer:
        items = items.involving(payer)
    categories = list(Category.objects.filter(household=household))
    known_slugs = {c.slug for c in categories}
    selected_cats = [c for c in selected_cats if c in known_slugs]
    if selected_cats:
        items = items.filter(category__slug__in=selected_cats)

    # Two different questions need two different orders, so the list answers
    # both: anything still outstanding comes first, soonest due at the top -
    # that is the "what do I deal with next" list. Everything already settled
    # follows, most recent first, because that is a log and the newest entry is
    # the one being checked.
    def order(item: Item):
        closed = item.status in ("settled", "cancelled")
        when = item.next_date or date.min if closed else item.next_date or date.max
        key = -when.toordinal() if closed else when.toordinal()
        return (closed, key, item.name.lower())

    ordered = sorted(items, key=order)

    page = _paginate(ordered, request, scope="items")

    return render(
        request,
        "tracker/item_list.html",
        {
            "rows": [
                {
                    "item": i,
                    "urgency": i.urgency(today),
                    "severity": i.severity(today),
                    "headline": i.headline(today),
                }
                for i in page["rows"]
            ],
            "pager": page,
            "count": page["total"],
            "q": query,
            "payer": payer,
            "status": status,
            "selected_cats": selected_cats,
            "payers": payers,
            "category_options": [
                {
                    "value": c.slug,
                    "label": c.name,
                    "checked": c.slug in selected_cats,
                }
                for c in categories
            ],
        },
    )


@login_required
def item_detail(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)
    item = get_object_or_404(Item, pk=pk, household=household)

    payments = list(item.payments.order_by("-due_date"))
    paid_total = sum_by_currency(
        [{"amount": p.amount, "currency": p.currency} for p in payments if p.status == "paid"]
    )

    return render(
        request,
        "tracker/item_detail.html",
        {
            "item": item,
            "urgency": item.urgency(today),
            "severity": item.severity(today),
            "headline": item.headline(today),
            "history": [
                {"payment": p, "status": p.effective_status(today), "overdue": p.is_overdue(today)}
                for p in payments
            ],
            "paid_total": paid_total,
            "shares": item.shares,
            "next_payment": item.payments.filter(status="scheduled").order_by("due_date").first(),
        },
    )


@login_required
def item_create(request: HttpRequest) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)

    if request.method == "POST":
        form = ItemForm(request.POST, household=household)
        if form.is_valid():
            item = form.save(commit=False)
            item.household = household
            item.created_by = request.user
            item.save()
            sync_occurrences(item, today)
            messages.success(request, f"Added {item.name}.")
            return redirect(item.get_absolute_url())
    else:
        form = ItemForm(household=household, initial={"next_date": today})

    return render(request, "tracker/item_form.html", {"form": form, "heading": "Add an item"})


@login_required
def item_edit(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)
    item = get_object_or_404(Item, pk=pk, household=household)

    if request.method == "POST":
        form = ItemForm(request.POST, instance=item, household=household)
        if form.is_valid():
            item = form.save()
            sync_occurrences(item, today)
            messages.success(request, f"Saved {item.name}.")
            return redirect(item.get_absolute_url())
    else:
        form = ItemForm(instance=item, household=household)

    return render(
        request,
        "tracker/item_form.html",
        {"form": form, "item": item, "heading": f"Edit {item.name}"},
    )


@login_required
@require_POST
def item_delete(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    item = get_object_or_404(Item, pk=pk, household=household)
    name = item.name
    item.delete()
    messages.success(request, f"Deleted {name} and its payment history.")
    return HttpResponseRedirect(_safe_next(request, reverse("item_list")))


@login_required
def quick_add(request: HttpRequest) -> HttpResponse:
    """An expense that already happened, in four fields.

    Most entries are this - a meal, a fare, a grocery run - so it earns a form
    that asks four things instead of twenty.
    """
    household = household_for(request.user)
    today = _today(request)

    if request.method == "POST":
        form = QuickExpenseForm(request.POST, household=household)
        if form.is_valid():
            data = form.cleaned_data
            spent_on = data["spent_on"]
            item = Item.objects.create(
                household=household,
                created_by=request.user,
                name=data["name"],
                type="payment",
                status="settled",
                category=data.get("category"),
                currency=data["currency"],
                amount=to_money(data["amount"]),
                paid_by=data.get("paid_by") or "",
                splits=data.get("_splits"),
                frequency="none",
                start_date=spent_on,
                next_date=spent_on,
            )
            Payment.objects.create(
                household=household,
                item=item,
                amount=item.amount,
                currency=item.currency,
                due_date=spent_on,
                paid_date=spent_on,
                status="paid",
            )
            messages.success(request, f"Recorded {item.name}.")
            return redirect("quick_add")
    else:
        form = QuickExpenseForm(household=household, initial={"spent_on": today})

    recent = (
        Item.objects.filter(household=household, frequency="none")
        .select_related("category")
        .order_by("-created_at")[:8]
    )
    return render(request, "tracker/quick_add.html", {"form": form, "recent": recent})


# --- payment actions --------------------------------------------------------


@login_required
@require_POST
def payment_settle(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    payment = get_object_or_404(Payment, pk=pk, household=household)
    if settle_payment(payment, today=_today(request)):
        messages.success(request, f"Marked {payment.item.name} paid.")
    return HttpResponseRedirect(_safe_next(request, reverse("dashboard")))


@login_required
@require_POST
def payment_unsettle(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    payment = get_object_or_404(Payment, pk=pk, household=household)
    if unsettle_payment(payment):
        messages.success(request, f"{payment.item.name} is outstanding again.")
    return HttpResponseRedirect(_safe_next(request, reverse("dashboard")))


@login_required
@require_POST
def payment_skip(request: HttpRequest, pk: int) -> HttpResponse:
    household = household_for(request.user)
    payment = get_object_or_404(Payment, pk=pk, household=household)
    if skip_payment(payment):
        messages.success(request, f"Skipped this {payment.item.name}.")
    return HttpResponseRedirect(_safe_next(request, reverse("dashboard")))


@login_required
@require_POST
def settle_auto_pay(request: HttpRequest) -> HttpResponse:
    """Records the standing orders that have come due.

    The hand-operated stand-in for the worker the original had. There is no
    always-on process here, so rather than the app deciding by itself that
    money moved, a person presses this and it records exactly the occurrences a
    standing order would have covered - each flagged, so an assumed payment
    never reads the same as one somebody checked against a statement.
    """
    household = household_for(request.user)
    settled = settle_due_auto_pay(household, _today(request))
    if settled:
        plural = "" if len(settled) == 1 else "s"
        messages.success(request, f"Recorded {len(settled)} automatic payment{plural}.")
    else:
        messages.info(request, "Nothing on a standing order is due yet.")
    return HttpResponseRedirect(_safe_next(request, reverse("dashboard")))


# --- finance ----------------------------------------------------------------


@login_required
def finance(request: HttpRequest) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)

    try:
        year = int(request.GET.get("year") or today.year)
    except ValueError:
        year = today.year

    months = [m for m in request.GET.getlist("m") if m.isdigit() and 1 <= int(m) <= 12]
    if not months:
        # This month, not the whole year. Opening Finance should answer "what
        # does this month cost"; a year-to-date total is a different question
        # that gets less useful the longer the year runs.
        months = [f"{today.month:02d}"]
    month_keys = sorted(f"{year}-{m}" for m in months)

    payers = known_payers(household)
    payer = _resolve_payer(request.GET.get("payer") or "", payers)
    selected_cats = [c for c in request.GET.getlist("cat") if c]

    first_y, first_m = parse_month_key(month_keys[0])
    last_y, last_m = parse_month_key(month_keys[-1])
    start = month_bounds(first_y, first_m)[0]
    end = month_bounds(last_y, last_m)[1]

    rows = list(
        Payment.objects.filter(household=household)
        .in_range(start, end)
        .select_related("item", "item__category")
    )

    def amount_for(payment: Payment) -> Decimal:
        """One person's share of a row, or the whole thing when unfiltered.

        This is what makes the payer filter add up: a split row contributes
        only that person's half, so the two payers' totals sum to the
        unfiltered total instead of double-counting every shared cost.
        """
        if not payer:
            return to_money(payment.amount)
        return payment.item.share_of(payer)

    if payer:
        rows = [r for r in rows if amount_for(r) != ZERO]

    available = sorted(
        {r.item.category.name if r.item.category else "Uncategorised" for r in rows}
    )
    if selected_cats:
        rows = [
            r
            for r in rows
            if (r.item.category.name if r.item.category else "Uncategorised") in selected_cats
        ]

    totals = combine_totals(
        [monthly_totals(_likes(rows, amount_for), key, today) for key in month_keys]
    )

    selected = set(month_keys)
    table = []
    by_category: dict[str, list[dict]] = defaultdict(list)
    by_type: dict[str, list[dict]] = defaultdict(list)

    for row in rows:
        if row.status in ("skipped", "cancelled"):
            continue
        counted = (
            bool(row.paid_date) and month_key(row.paid_date) in selected
            if row.status == "paid"
            else month_key(row.due_date) in selected
        )
        if not counted:
            continue

        share = amount_for(row)
        name = row.item.category.name if row.item.category else "Uncategorised"
        entry = {"amount": share, "currency": row.currency}
        by_category[name].append(entry)
        by_type[ITEM_TYPE_LABELS.get(row.item.type, row.item.type)].append(entry)
        table.append(
            {
                "payment": row,
                "share": share,
                "full": to_money(row.amount),
                "status": row.effective_status(today),
                "is_split": row.item.is_split,
                "split_label": row.item.split_label,
                "category": name,
            }
        )

    table.sort(key=lambda r: (r["payment"].due_date, r["payment"].item.name), reverse=True)

    # The total is of everything in the selected months, not of the visible
    # page - a footer that changed when you pressed "show more" would be
    # describing the screen rather than the month.
    table_total = sum_by_currency(
        [{"amount": r["share"], "currency": r["payment"].currency} for r in table]
    )

    table_page = _paginate(table, request, scope="finance")

    currency = request.user.currency

    def _breakdown(groups: dict[str, list[dict]]) -> list[dict]:
        out = [
            {"label": name, "total": sum_by_currency(entries).get(currency, ZERO)}
            for name, entries in groups.items()
        ]
        out = [row for row in out if row["total"] != ZERO]
        out.sort(key=lambda r: r["total"], reverse=True)
        biggest = out[0]["total"] if out else ZERO
        for row in out:
            row["percent"] = int(row["total"] / biggest * 100) if biggest else 0
        return out

    years = sorted(
        {d.year for d in Payment.objects.filter(household=household).values_list("due_date", flat=True)}
        | {today.year},
        reverse=True,
    )

    month_options = [
        {
            "value": f"{m:02d}",
            "mm": f"{m:02d}",
            "label": calendar.month_abbr[m],
            "checked": f"{m:02d}" in months,
        }
        for m in range(1, 13)
    ]
    category_options = [
        {"value": name, "label": name, "checked": name in selected_cats}
        for name in available
    ]

    return render(
        request,
        "tracker/finance.html",
        {
            "year": year,
            "years": years,
            "months": month_options,
            "category_options": category_options,
            "range_label": describe_months(month_keys),
            "payer": payer,
            "payers": payers,
            "selected_cats": selected_cats,
            "available_cats": available,
            "panels": [
                {
                    "currency": c,
                    "expected": totals.expected.get(c, ZERO),
                    "paid": totals.paid.get(c, ZERO),
                    "remaining": totals.remaining.get(c, ZERO),
                    "percent": paid_percent(totals, c),
                }
                for c in _currency_order(totals.currencies, currency)
            ],
            "table": table_page["rows"],
            "table_page": table_page,
            "table_total": table_total,
            "breakdown": _breakdown(by_category),
            "type_breakdown": _breakdown(by_type),
            "currency": currency,
        },
    )


# --- calendar ---------------------------------------------------------------


@login_required
def calendar_view(request: HttpRequest) -> HttpResponse:
    household = household_for(request.user)
    today = _today(request)

    try:
        year = int(request.GET.get("year") or today.year)
        month = int(request.GET.get("month") or today.month)
        if not 1 <= month <= 12:
            raise ValueError
    except ValueError:
        year, month = today.year, today.month

    start, end = month_bounds(year, month)
    payments = (
        Payment.objects.filter(household=household, due_date__range=(start, end))
        .exclude(status__in=["skipped", "cancelled"])
        .select_related("item")
        .order_by("due_date")
    )

    by_day: dict[date, list[dict]] = defaultdict(list)
    for payment in payments:
        by_day[payment.due_date].append(
            {
                "label": payment.item.name,
                "amount": payment.amount,
                "currency": payment.currency,
                "url": payment.item.get_absolute_url(),
                "overdue": payment.is_overdue(today),
                "paid": payment.status == "paid",
                "kind": "payment",
            }
        )
    for item in Item.objects.filter(household=household, expiry_date__range=(start, end)).live():
        by_day[item.expiry_date].append(
            {
                "label": item.name,
                "amount": None,
                "currency": "",
                "url": item.get_absolute_url(),
                "overdue": item.expiry_date < today,
                "paid": False,
                "kind": "expiry",
            }
        )

    weeks = [
        [
            {
                "date": day,
                "in_month": day.month == month,
                "is_today": day == today,
                "entries": by_day.get(day, []),
            }
            for day in week
        ]
        for week in calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
    ]

    previous, following = add_months(start, -1), add_months(start, 1)
    return render(
        request,
        "tracker/calendar.html",
        {
            "weeks": weeks,
            "month_label": f"{calendar.month_name[month]} {year}",
            "weekday_names": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "prev": {"year": previous.year, "month": previous.month},
            "next": {"year": following.year, "month": following.month},
        },
    )


# --- settings ---------------------------------------------------------------


@login_required
def settings_view(request: HttpRequest) -> HttpResponse:
    from .models import CURRENCIES

    household = household_for(request.user)

    if request.method == "POST":
        user = request.user
        user.payer_name = request.POST.get("payer_name") or ""
        user.currency = request.POST.get("currency") or user.currency
        user.timezone = request.POST.get("timezone") or user.timezone
        user.save(update_fields=["payer_name", "currency", "timezone"])
        messages.success(request, "Settings saved.")
        return redirect("settings")

    return render(
        request,
        "tracker/settings.html",
        {
            "household": household,
            "members": household.members.all(),
            "counts": {
                "items": Item.objects.filter(household=household).count(),
                "live": Item.objects.filter(household=household).live().count(),
                "payments": Payment.objects.filter(household=household).count(),
                "categories": Category.objects.filter(household=household).count(),
            },
            "currencies": CURRENCIES,
            "payers": known_payers(household),
            "timezones": [
                "Asia/Singapore",
                "Asia/Kuala_Lumpur",
                "Asia/Bangkok",
                "Asia/Ho_Chi_Minh",
                "Asia/Hong_Kong",
                "Australia/Sydney",
                "Europe/London",
                "UTC",
            ],
        },
    )


# --- settling up ------------------------------------------------------------
#
# Deliberately a separate ledger from Finance. Finance shows what each person
# SPENT - their share of the household's costs. This shows what each person
# OWES the other, which is a different question with a different answer, and
# adding repayments into the spending totals would count the same money twice.


def _debt_rows(household) -> list[dict]:
    """Every debt the household has, settled or not, newest first.

    An item produces a debt only when it is split AND records who paid; see
    `domain.settlements.debt_from` for why the rest produce nothing. Older
    items, from before the payer was kept, are simply absent.
    """
    settled = {
        s.item_id: s
        for s in Settlement.objects.filter(
            household=household, item__isnull=False
        ).select_related("settled_by")
    }

    rows = []
    for item in (
        Item.objects.filter(household=household)
        .exclude(paid_by="")
        .select_related("category")
        .order_by("-next_date", "-id")
    ):
        debt = debt_from(item.amount, item.currency, item.paid_by, item.shares)
        if debt is None:
            continue
        rows.append({"item": item, "debt": debt, "settlement": settled.get(item.pk)})
    return rows


@login_required
def settle(request: HttpRequest) -> HttpResponse:
    """What the two of them owe each other, and what has been paid back."""
    household = household_for(request.user)

    who = _resolve_payer(request.GET.get("who") or "", PAYERS)
    state = request.GET.get("state") or "pending"
    if state not in {"pending", "settled", "all"}:
        state = "pending"

    everything = _debt_rows(household)

    # The headline totals are always the OUTSTANDING ones, whatever the list
    # below is filtered to. A balance that moved when you clicked "settled"
    # would be describing the filter rather than the money.
    outstanding = [r["debt"] for r in everything if r["settlement"] is None]
    summary = summarise(outstanding)

    rows = everything
    if who:
        rows = [r for r in rows if r["debt"].debtor == who]
    if state == "pending":
        rows = [r for r in rows if r["settlement"] is None]
    elif state == "settled":
        rows = [r for r in rows if r["settlement"] is not None]

    # What "Settle all" would cover, per direction and currency, from the
    # current filter's point of view.
    bulk: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for row in everything:
        if row["settlement"] is not None:
            continue
        if who and row["debt"].debtor != who:
            continue
        bulk[(row["debt"].debtor, row["debt"].currency)] += row["debt"].amount

    page = _paginate(rows, request, scope="settle")

    return render(
        request,
        "tracker/settle.html",
        {
            "rows": page["rows"],
            "pager": page,
            "summary": summary,
            "who": who,
            "state": state,
            "payers": list(PAYERS),
            "pending_count": sum(1 for r in everything if r["settlement"] is None),
            "total_count": len(everything),
            "bulk": [
                {"debtor": debtor, "currency": currency, "amount": to_money(amount)}
                for (debtor, currency), amount in sorted(bulk.items())
                if amount > ZERO
            ],
        },
    )


def _settlement_from(row: dict, user) -> Settlement:
    debt = row["debt"]
    item = row["item"]
    return Settlement(
        household=item.household,
        item=item,
        debtor=debt.debtor,
        creditor=debt.creditor,
        amount=debt.amount,
        currency=debt.currency,
        settled_on=item.next_date,
        settled_by=user,
    )


@require_POST
@login_required
def settle_mark(request: HttpRequest, pk: int) -> HttpResponse:
    """Record that one debt was paid back."""
    household = household_for(request.user)
    item = get_object_or_404(Item, pk=pk, household=household)

    debt = debt_from(item.amount, item.currency, item.paid_by, item.shares)
    if debt is None:
        messages.error(request, f"{item.name} is not a debt between the two of you.")
        return HttpResponseRedirect(_safe_next(request, reverse("settle")))

    settlement = _settlement_from({"item": item, "debt": debt}, request.user)
    settlement.settled_on = _today(request)
    # get_or_create against the unique constraint: two taps, or both people
    # pressing at once, must not record the repayment twice.
    _, made = Settlement.objects.get_or_create(
        item=item,
        defaults={
            "household": household,
            "debtor": settlement.debtor,
            "creditor": settlement.creditor,
            "amount": settlement.amount,
            "currency": settlement.currency,
            "settled_on": settlement.settled_on,
            "settled_by": request.user,
        },
    )
    if made:
        messages.success(
            request,
            f"{debt.debtor} paid {debt.creditor} {debt.currency} {debt.amount} for {item.name}.",
        )
    return HttpResponseRedirect(_safe_next(request, reverse("settle")))


@require_POST
@login_required
def settle_unmark(request: HttpRequest, pk: int) -> HttpResponse:
    """Undo. A mis-tap nobody can reverse is how a shared ledger loses trust."""
    household = household_for(request.user)
    item = get_object_or_404(Item, pk=pk, household=household)
    deleted, _ = Settlement.objects.filter(household=household, item=item).delete()
    if deleted:
        messages.success(request, f"{item.name} is outstanding again.")
    return HttpResponseRedirect(_safe_next(request, reverse("settle")))


@require_POST
@login_required
def settle_all(request: HttpRequest) -> HttpResponse:
    """Square up one direction, in one currency, in one go.

    One Settlement per debt rather than a single lump row, so the list still
    shows which costs the payment covered. That is the part people check.
    """
    household = household_for(request.user)
    debtor = _resolve_payer(request.POST.get("debtor") or "", PAYERS)
    currency = (request.POST.get("currency") or "").upper()
    if not debtor or not currency:
        return HttpResponseRedirect(_safe_next(request, reverse("settle")))

    today = _today(request)
    made = 0
    for row in _debt_rows(household):
        if row["settlement"] is not None:
            continue
        if row["debt"].debtor != debtor or row["debt"].currency != currency:
            continue
        settlement = _settlement_from(row, request.user)
        settlement.settled_on = today
        _, created = Settlement.objects.get_or_create(
            item=row["item"],
            defaults={
                "household": household,
                "debtor": settlement.debtor,
                "creditor": settlement.creditor,
                "amount": settlement.amount,
                "currency": settlement.currency,
                "settled_on": today,
                "settled_by": request.user,
            },
        )
        made += int(created)

    if made:
        messages.success(request, f"Settled {made} {currency} item(s) for {debtor}.")
    return HttpResponseRedirect(_safe_next(request, reverse("settle")))
