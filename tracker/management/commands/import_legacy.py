"""Imports the Next.js app's data into this one.

    python manage.py import_legacy --file data/export.json

The export is produced from the old Postgres database (see data/README.md).
Re-running wipes what a previous run imported and loads it again, so a failed
or half-finished import is never something to untangle by hand.

Verification is built in rather than left to the operator: the command counts
what it wrote and compares it against the export, per currency, and fails loudly
if a single cent differs. A migration that silently drops rows is worse than one
that refuses to finish.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tracker.domain.money import to_money
from tracker.models import Category, Household, Item, Payment, User
from tracker.services import ensure_categories

#: Legacy `notes` values that are really provenance, not a note.
PROVENANCE_PREFIX = "Imported from"


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _datetime(value: str | None):
    if not value:
        return None
    # Postgres renders "2026-10-18 07:53:50.85+00"; make it ISO-parseable.
    text = value.strip().replace(" ", "T")
    if text.endswith("+00"):
        text = text[:-3] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


class Command(BaseCommand):
    help = "Imports items, payments and categories exported from the legacy app."

    def add_arguments(self, parser):
        parser.add_argument("--file", default="data/export.json")
        parser.add_argument(
            "--email",
            default="chienggc9387@gmail.com",
            help="Owner account; created if missing.",
        )
        parser.add_argument(
            "--household", default="Choon & Yasmin", help="Household name."
        )

    @transaction.atomic
    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.exists():
            raise CommandError(f"No export at {path}")

        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload.get("items", [])
        payments = payload.get("payments", [])
        categories = payload.get("categories", [])

        household, _ = Household.objects.get_or_create(name=options["household"])
        ensure_categories(household)

        owner = User.objects.filter(email=options["email"].lower()).first()
        if owner is None:
            owner = User.objects.create_user(
                email=options["email"], password=None, payer_name="Choon"
            )
            owner.set_unusable_password()
            owner.save()
            self.stdout.write(
                self.style.WARNING(
                    f"  created {owner.email} with no password - "
                    "set one with `manage.py changepassword`"
                )
            )
        if owner.household_id != household.id:
            owner.household = household
            owner.save(update_fields=["household"])

        # Categories the export knows about but the defaults do not.
        for row in categories:
            Category.objects.get_or_create(
                household=household,
                slug=row["slug"],
                defaults={
                    "name": row["name"],
                    "icon": row.get("icon") or "tag",
                    "color": row.get("color") or "gray",
                    "sort_order": row.get("sort_order") or 0,
                },
            )
        by_slug = {c.slug: c for c in Category.objects.filter(household=household)}

        # Idempotency: clear what a previous run left behind.
        removed = Item.objects.filter(household=household).delete()[0]
        if removed:
            self.stdout.write(f"  cleared {removed} rows from a previous import")

        id_map: dict[str, Item] = {}
        for row in items:
            notes = row.get("notes") or ""
            source = ""
            if notes.startswith(PROVENANCE_PREFIX):
                source, notes = notes, ""

            item = Item.objects.create(
                household=household,
                created_by=owner,
                name=row["name"],
                description=row.get("description") or "",
                type=row["type"],
                category=by_slug.get(row.get("category_slug") or ""),
                provider=row.get("provider") or "",
                status=row["status"],
                currency=row["currency"] or "SGD",
                amount=to_money(row["amount"]) if row.get("amount") is not None else None,
                paid_by=row.get("paid_by") or "",
                splits=row.get("splits") or None,
                frequency=row.get("frequency") or "none",
                custom_interval_count=row.get("custom_interval_count"),
                custom_interval_unit=row.get("custom_interval_unit") or "",
                auto_pay=bool(row.get("auto_pay")),
                start_date=_date(row.get("start_date")),
                next_date=_date(row.get("next_date")),
                expiry_date=_date(row.get("expiry_date")),
                notes=notes,
                source=source,
                settled_at=_datetime(row.get("settled_at")),
            )
            id_map[row["id"]] = item

        rows = []
        orphans = 0
        for row in payments:
            item = id_map.get(row["item_id"])
            if item is None:
                orphans += 1
                continue
            rows.append(
                Payment(
                    household=household,
                    item=item,
                    sequence_no=row.get("sequence_no"),
                    amount=to_money(row["amount"]),
                    currency=row["currency"] or item.currency,
                    due_date=_date(row["due_date"]),
                    paid_date=_date(row.get("paid_date")),
                    status=row["status"],
                    auto_marked=bool(row.get("auto_marked")),
                )
            )
        Payment.objects.bulk_create(rows, ignore_conflicts=True)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Imported."))
        self.stdout.write(f"  household : {household.name}")
        self.stdout.write(f"  owner     : {owner.email}")
        self.stdout.write(f"  categories: {len(by_slug)}")
        self.stdout.write(f"  items     : {Item.objects.filter(household=household).count()}")
        self.stdout.write(
            f"  payments  : {Payment.objects.filter(household=household).count()}"
        )
        if orphans:
            self.stdout.write(
                self.style.WARNING(f"  skipped {orphans} payments with no matching item")
            )

        self._verify(household, items, payments)

    def _verify(self, household, items, payments):
        """Compares what landed against the export, to the cent."""
        problems: list[str] = []

        if Item.objects.filter(household=household).count() != len(items):
            problems.append(
                f"item count {Item.objects.filter(household=household).count()} != {len(items)}"
            )

        stored = Payment.objects.filter(household=household).count()
        if stored != len(payments):
            problems.append(f"payment count {stored} != {len(payments)}")

        expected: dict[str, Decimal] = {}
        for row in payments:
            currency = row["currency"] or "SGD"
            expected[currency] = expected.get(currency, Decimal("0.00")) + to_money(
                row["amount"]
            )

        actual: dict[str, Decimal] = {}
        for payment in Payment.objects.filter(household=household).only(
            "amount", "currency"
        ):
            actual[payment.currency] = actual.get(
                payment.currency, Decimal("0.00")
            ) + to_money(payment.amount)

        for currency in sorted(set(expected) | set(actual)):
            want = expected.get(currency, Decimal("0.00"))
            got = actual.get(currency, Decimal("0.00"))
            mark = "ok" if want == got else "MISMATCH"
            self.stdout.write(f"  {currency} total: {got:,.2f} ({mark})")
            if want != got:
                problems.append(f"{currency} {got} != {want}")

        split_expected = sum(1 for row in items if row.get("splits"))
        split_actual = Item.objects.filter(household=household).exclude(splits=None).count()
        self.stdout.write(
            f"  split items: {split_actual} "
            f"({'ok' if split_actual == split_expected else 'MISMATCH'})"
        )
        if split_actual != split_expected:
            problems.append(f"splits {split_actual} != {split_expected}")

        if problems:
            raise CommandError("Import verification failed: " + "; ".join(problems))
        self.stdout.write(self.style.SUCCESS("  verification passed"))
