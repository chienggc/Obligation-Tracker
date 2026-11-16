"""The once-a-day job.

    python manage.py daily_tick            # do it
    python manage.py daily_tick --dry-run  # say what it would do
    python manage.py daily_tick --date 2026-12-01   # pretend it is that day

Set up as a PythonAnywhere scheduled task (see README). Two jobs:

1. Record the standing orders that have come due.
2. Top up each recurring item's occurrence window, so the calendar and the
   forecast do not run dry as time passes.

Both are date-granular, which is why once a day is enough rather than a
compromise: nothing here changes between 09:00 and 17:00. And both are
idempotent, so a task that fires twice, or that is run by hand after the
scheduler already ran, changes nothing the second time.

The dashboard keeps its "record them as paid" button. This command does not
replace it - if the task fails, or is not set up at all, pressing the button is
still how it gets done, and both go through the same `settle_due_auto_pay`.
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone as dj_timezone

from tracker.domain.dates import today_in
from tracker.models import Household, Item, Payment
from tracker.services import settle_due_auto_pay, sync_occurrences


def household_today(household: Household, override: date | None = None) -> date:
    """What "today" means for this household.

    A due date is a calendar day, so the answer depends on where the people
    are, not where the server is. Taken from the first member who has set a
    timezone; the task runs on PythonAnywhere's clock, which is UTC, and in
    Singapore that is yesterday for the first eight hours of every day.
    """
    if override:
        return override
    member = household.members.exclude(timezone="").order_by("pk").first()
    zone = member.timezone if member else dj_timezone.get_current_timezone_name()
    return today_in(zone)


class Command(BaseCommand):
    help = "Records due standing orders and tops up occurrence windows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would happen and change nothing.",
        )
        parser.add_argument(
            "--date",
            help="Treat this ISO date as today. For testing a future sweep.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        override: date | None = None
        if options.get("date"):
            try:
                override = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError(f"Not a date: {options['date']!r}") from exc

        stamp = dj_timezone.now().strftime("%Y-%m-%d %H:%M:%S")
        mode = " (dry run)" if dry_run else ""
        self.stdout.write(f"[{stamp}] daily tick{mode}")

        total_settled = 0
        total_generated = 0

        for household in Household.objects.all().order_by("pk"):
            today = household_today(household, override)
            self.stdout.write(f"  {household.name} — today is {today}")

            # 1. Standing orders that have come due.
            due = (
                Payment.objects.filter(
                    household=household,
                    status="scheduled",
                    due_date__lte=today,
                    item__auto_pay=True,
                )
                .exclude(item__status__in=["settled", "cancelled"])
                .select_related("item")
                .order_by("due_date")
            )

            if dry_run:
                for payment in due:
                    self.stdout.write(
                        f"    would record {payment.item.name} "
                        f"{payment.currency} {payment.amount} due {payment.due_date}"
                    )
                settled_count = due.count()
            else:
                settled = settle_due_auto_pay(household, today)
                for payment in settled:
                    self.stdout.write(
                        f"    recorded {payment.item.name} "
                        f"{payment.currency} {payment.amount} due {payment.due_date}"
                    )
                settled_count = len(settled)
            total_settled += settled_count

            # 2. Keep the occurrence window full. Without this a monthly item
            #    created a year ago eventually has no future rows left, and the
            #    calendar quietly empties out.
            generated = 0
            recurring = (
                Item.objects.filter(household=household)
                .live()
                .exclude(frequency="none")
                .exclude(amount=None)
            )
            for item in recurring:
                if dry_run:
                    continue
                generated += sync_occurrences(item, today)
            total_generated += generated

            self.stdout.write(
                f"    settled {settled_count}, generated {generated} new occurrence(s)"
            )

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"Dry run: would settle {total_settled}. Nothing was changed."
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. Settled {total_settled}, generated {total_generated}."
            )
        )
