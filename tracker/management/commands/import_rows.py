"""A one-off backfill of expenses recorded somewhere other than the app.

    python manage.py import_rows --file rows.json --dry-run
    python manage.py import_rows --file rows.json

Reads a plain JSON file - no Google credentials, no network, nothing for the
host to depend on afterwards. The file is produced once, from wherever the
expenses were written down, and then thrown away.

**Idempotent.** A row already in the database, matched on date + name +
currency + amount, is skipped rather than duplicated. So it is safe to run
twice, and safe to re-run with a longer file after someone adds a few more
rows at the source.

Each row becomes exactly what the app's own "+ Expense" form produces: a
settled one-off item plus a paid payment dated the day it was spent.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tracker.domain.money import to_money
from tracker.domain.payers import (
    PAYERS,
    Share,
    shares_to_json,
    split_evenly,
    validate_splits,
)
from tracker.models import Category, Household, Item, Payment, User

CHOON, YASMIN = PAYERS


def parse_date(raw: str):
    """`8-Nov-2026`, and the handful of other shapes a person might type."""
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    raise CommandError(f"Cannot read the date {raw!r}")


def parse_amount(raw: str) -> Decimal:
    cleaned = str(raw).replace(",", "").replace("$", "").strip()
    try:
        return to_money(Decimal(cleaned))
    except (InvalidOperation, ArithmeticError, ValueError) as exc:
        raise CommandError(f"Cannot read the amount {raw!r}") from exc


def ticked(raw: object) -> bool:
    return str(raw).strip().lower() in {"true", "yes", "y", "x", "1", "✓"}


def shares_for(row: dict, amount: Decimal) -> list[Share] | None:
    """How the cost is divided, or None when one person carries it.

    Two rules, in this order:

    1. The 50/50 flag wins, and is applied with `split_evenly` rather than by
       trusting the written-down halves. A sheet dividing 38.95 writes 19.475
       twice; money has two decimal places, so that has to become 19.48 and
       19.47 or the shares do not add back to the total.
    2. Otherwise an explicitly written share is *the other person's* - the one
       who did not pay. The payer takes the remainder. That is the convention
       throughout the source data: 111.18 paid by Choon with "71.18" against
       Yasmin means Choon 40.00, Yasmin 71.18.
    """
    paid_by = (row.get("paidBy") or "").strip()
    choon_raw = str(row.get("splitChoon") or "").strip()
    yasmin_raw = str(row.get("splitYasmin") or "").strip()

    if ticked(row.get("split5050")):
        return split_evenly(amount, [CHOON, YASMIN])

    if not choon_raw and not yasmin_raw:
        return None

    if choon_raw and yasmin_raw:
        shares = [
            Share(CHOON, parse_amount(choon_raw)),
            Share(YASMIN, parse_amount(yasmin_raw)),
        ]
    elif yasmin_raw:
        other = parse_amount(yasmin_raw)
        shares = [Share(CHOON, to_money(amount - other)), Share(YASMIN, other)]
    else:
        other = parse_amount(choon_raw)
        shares = [Share(CHOON, other), Share(YASMIN, to_money(amount - other))]

    problem = validate_splits(amount, shares)
    if problem:
        raise CommandError(
            f"{row.get('expense')!r} on {row.get('date')}: {problem} "
            f"(paid by {paid_by or 'nobody'})"
        )
    return shares


class Command(BaseCommand):
    help = "Backfill expenses from a JSON file. Idempotent."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.exists():
            raise CommandError(f"{path} does not exist")

        rows = json.loads(path.read_text(encoding="utf-8"))
        household = Household.objects.first()
        if household is None:
            raise CommandError("No household yet - set the app up first.")
        creator = User.objects.filter(household=household).order_by("id").first()

        categories = {c.name.casefold(): c for c in Category.objects.filter(household=household)}

        # One query, not one per row.
        existing = {
            (i.next_date, (i.name or "").strip().casefold(), i.currency, i.amount)
            for i in Item.objects.filter(household=household).only(
                "next_date", "name", "currency", "amount"
            )
        }

        created, skipped, problems = [], [], []

        for row in rows:
            name = (row.get("expense") or "").strip()
            if not name:
                continue
            when = parse_date(row["date"])
            amount = parse_amount(row["amount"])
            currency = (row.get("currency") or "SGD").strip().upper()

            key = (when, name.casefold(), currency, amount)
            if key in existing:
                skipped.append(f"{when} {name} {currency} {amount}")
                continue

            category_name = (row.get("category") or "").strip()
            category = categories.get(category_name.casefold())
            if category_name and category is None:
                problems.append(f"{name}: no category called {category_name!r}")

            shares = shares_for(row, amount)
            # Kept even when the cost is split: who fronted the money is what
            # makes the split settle-able later. Blanking it here would import
            # rows that can never appear on the settle page.
            paid_by = (row.get("paidBy") or "").strip()

            created.append(
                {
                    "row": row.get("row"),
                    "name": name,
                    "when": when,
                    "currency": currency,
                    "amount": amount,
                    "category": category,
                    "paid_by": paid_by,
                    "shares": shares,
                    "notes": (row.get("notes") or "").strip(),
                }
            )
            existing.add(key)

        if problems:
            for line in problems:
                self.stderr.write(self.style.ERROR(f"  {line}"))
            raise CommandError("Fix the above before importing.")

        self.stdout.write(f"{len(rows)} rows read")
        self.stdout.write(f"  {len(skipped)} already present")
        self.stdout.write(f"  {len(created)} to create")
        for entry in created:
            split = (
                " + ".join(f"{s.payer} {s.amount}" for s in entry["shares"])
                if entry["shares"]
                else f"paid by {entry['paid_by'] or '?'}"
            )
            self.stdout.write(
                f"    row {entry['row']}: {entry['when']} {entry['name'][:34]:<34} "
                f"{entry['currency']} {entry['amount']:>9} | {split}"
            )

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\nDry run - nothing written."))
            return

        with transaction.atomic():
            for entry in created:
                item = Item.objects.create(
                    household=household,
                    created_by=creator,
                    name=entry["name"],
                    type="payment",
                    status="settled",
                    category=entry["category"],
                    currency=entry["currency"],
                    amount=entry["amount"],
                    paid_by=entry["paid_by"],
                    splits=shares_to_json(entry["shares"]) if entry["shares"] else None,
                    frequency="none",
                    start_date=entry["when"],
                    next_date=entry["when"],
                    notes=entry["notes"],
                )
                Payment.objects.create(
                    household=household,
                    item=item,
                    amount=item.amount,
                    currency=item.currency,
                    due_date=entry["when"],
                    paid_date=entry["when"],
                    status="paid",
                )

        self.stdout.write(self.style.SUCCESS(f"\nCreated {len(created)} items."))
