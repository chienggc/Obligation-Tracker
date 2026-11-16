# Obligation Tracker — Python edition

A rebuild of the Next.js tracker on a stack PythonAnywhere's **free** tier can
actually host. New project; the original stays untouched at
`D:\CC\obligation-tracker` as the reference and the source of the live data.

## Why a rebuild and not a port

PythonAnywhere runs Python WSGI only — no Node runtime, no Docker. The existing
app is Next.js with server components, server actions and a build step, all of
which need Node. There is no configuration that bridges that, so the 18,671
lines of TypeScript get replaced rather than moved.

Two constraints were accepted up front: **no always-on worker** and **SQLite
instead of Postgres**. Neither costs much here.

The schema already derives overdue-ness from dates at read time rather than
storing it, so "what's due" survives intact with no process maintaining it. And
the free tier does allow **one daily scheduled task**, which turns out to be
all this app needs — everything it would have used a worker for is
date-granular, so a daily run is correct rather than a degraded substitute. The
only thing genuinely lost is email, because the free tier permits no outbound
SMTP.

On storage: at ~178 items and ~175 payment rows SQLite is the right size, and
Django's `DecimalField` converts money in Python rather than trusting the
database, so decimal safety never depended on Postgres `numeric`.

## Stack

| Concern | Choice | Why |
|---|---|---|
| Runtime | Python 3.13, Django 5.2 LTS | PythonAnywhere's native target. Django replaces hand-written auth, sessions, password reset, migrations and an admin. |
| Database | SQLite | Free tier gets no Postgres/MySQL. Tiny dataset. |
| UI | Django templates, server-rendered | No Node, so no client build step. |
| CSS | Tailwind, **prebuilt and committed** | Compiled locally, the output `.css` checked in. PythonAnywhere cannot run the build. |
| Auth | `django.contrib.auth`, email login | Two real accounts, replacing `LOCAL_MODE` which disabled auth entirely. |
| Money | `Decimal` everywhere, `DecimalField(max_digits=14, decimal_places=2)` | Mirrors `numeric(14,2)`. Never a float. |
| Scheduling | None | Due/overdue derived per request. |
| Deploy | Manual WSGI web app + git pull | Free tier: one app, `*.pythonanywhere.com`. |

## What carries over

The parts that earn their keep:

- **Items** — 8 types (payment, subscription, installment, loan, expiration,
  insurance, task, custom), 5 statuses, recurrence (none/weekly/monthly/
  quarterly/yearly/custom interval).
- **Money and currency** — per-item currency, 13 codes offered, `Decimal` only.
- **Paid-by and splits** — the core feature. Choon/Yasmin, even 50/50 or exact
  per-person amounts, with the remainder-cent rule so shares always sum to the
  total.
- **Categories** — the 16 defaults including Travel.
- **Payment occurrences** — generated from the recurrence, with history,
  mark paid / unpaid / skip.
- **Finance view** — multi-month selection, per-payer share (a split row shows
  only that person's half when filtered), multi-category filter, category and
  type breakdowns, month totals.
- **Calendar** — month grid of what falls due.
- **Dashboard** — this month's expected/paid/remaining, upcoming payments,
  derived urgency.
- **The live data** — every item and its payment history, migrated in.
- **Auto-pay**, via a daily scheduled task. The free tier allows one, and
  everything this app does is date-granular rather than minute-granular, so
  once a day is the right cadence rather than a compromise. The task records
  standing orders that have come due and tops up the occurrence window; the
  dashboard button remains as the manual path, through the same code.

## What is dropped, deliberately

- **Google Sheets sync** — no longer wanted; entries go in the web form.
  The sheet stays as a historical record.
- **Email reminders and the escalation ladder** — the free tier allows no
  outbound SMTP, so this cannot work there at all. Replaced by derived
  "overdue / due soon" badges, which is where most of the value was.
- **The minute-by-minute background worker.** There is no always-on process —
  but see below: the free tier *does* give a daily scheduled task, and that is
  enough, so auto-pay survives after all.
- **Attachments** — 512 MB of storage is not the place for scanned documents.
  The model keeps a URL field instead, so a document can live in Drive.
- **Multi-household sharing** — one shared household, two users.
- **Docker** — PythonAnywhere has none.

## Module map

The TypeScript domain layer (1,962 lines, already pure functions with no I/O)
ports almost one-for-one, and its 242 tests port with it.

| From | To |
|---|---|
| `src/domain/money.ts` | `tracker/domain/money.py` |
| `src/domain/payers.ts` | `tracker/domain/payers.py` |
| `src/domain/recurrence.ts` | `tracker/domain/recurrence.py` |
| `src/domain/calendar_date.ts` | `tracker/domain/dates.py` |
| `src/domain/payments.ts` | `tracker/domain/payments.py` |
| `src/domain/item_types.ts` | `tracker/domain/item_types.py` |
| `src/domain/expiry.ts`, `item-view.ts` | `tracker/domain/urgency.py` |
| `src/db/schema.ts` | `tracker/models.py` |
| `src/app/(app)/**/page.tsx` | `tracker/views/*.py` + `templates/` |
| `src/server/actions/**` | Django form handling in the same views |
| `tests/*.test.ts` | `tracker/tests/test_*.py` |

## Build order

1. **Scaffold** — `config/` project, `tracker/` app, settings split for local vs
   PythonAnywhere, `requirements.txt`.
2. **Domain layer first, with tests** — money, payers/splits, dates, recurrence,
   occurrence planning, urgency. Pure Python, no Django imports, so it is
   testable before any model exists. This is where correctness lives.
3. **Models and migrations** — User (Django), Household, Membership, Category,
   Item, Payment. Plus the Django admin, which gives a usable data-entry and
   repair surface for free.
4. **Data migration** — a JSON export from the live Postgres, and a management
   command that loads it. Verified by comparing counts and totals.
5. **Views and templates** — auth, dashboard, items list with filters, item
   detail, item create/edit, finance, calendar, settings. Mobile-first: bottom
   tab bar, stacked rows rather than wide tables, no clipped text.
6. **Deploy notes** — a runbook for the PythonAnywhere web app.

## Verification — done

- **86 tests pass**: 52 pure-domain (money, splits, dates, recurrence, urgency)
  and 34 covering views, household scoping and the settlement services.
- **Data migrated and self-verified** against the export, to the cent:
  178 items, 175 payments, 23 categories, 24 split items,
  SGD **6,827.56**, MYR **1,285.45**. The importer refuses to finish if any of
  those differ.
- **The split rule holds on real data**, across two currencies:

  | Finance filter | SGD | MYR |
  |---|---|---|
  | Both | 5,997.68 | 1,285.45 |
  | Choon | 2,727.99 | 1,109.83 |
  | Yasmin | 3,269.69 | 175.62 |

  Each pair sums exactly to the unfiltered total, so filtering by person never
  double-counts a shared cost. Real example carried across: "Moonchild" at
  SGD 56.35 splits to 28.18 / 28.17.
- **Mobile at 375px**: dashboard, items and finance all show no horizontal
  scroll and **zero clipped text**, with the Finance table swapped for stacked
  rows so the amount is never pushed off screen.
- Every page renders against the live data; the calendar shows 13 events in
  November 2026.

### One thing the data revealed

The source has **no recurring items left at all** — all 178 are one-off and all
175 payments are `paid`. The tracker is being used purely as a log of past
expenses, which is why dropping the reminder ladder costs nothing, and why the
Items page now defaults to showing everything rather than only what is
outstanding (that default hid all 178 behind a filter nobody had touched).

## Known risks

- **100 CPU-seconds/day** on the free tier is the real constraint, not storage.
  Django is heavier per request than a static page; two people browsing should
  fit, but it is the thing most likely to bite. Mitigations: keep queries few
  and indexed, avoid per-request recomputation of whole months, cache the
  dashboard aggregate.
- **Python version** must match what PythonAnywhere offers when the app is
  created; Django 5.2 supports 3.10–3.13.
- Free tier gives **one web app on a `pythonanywhere.com` subdomain**, no custom
  domain, and HTTPS on that subdomain only.
