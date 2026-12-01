# Obligation Tracker — Python edition

A shared household expense and obligation tracker. Django 5.2 on SQLite,
server-rendered, mobile-first, and small enough to run on PythonAnywhere's free
tier.

Rebuilt from a Next.js app that could not be hosted there — PythonAnywhere runs
Python WSGI only, no Node and no Docker. See [PLAN.md](PLAN.md) for what was
kept, what was dropped and why.

## Run it locally

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt   # Windows
# source .venv/bin/activate && pip install -r requirements-dev.txt  # macOS/Linux

.venv/Scripts/python.exe manage.py migrate
.venv/Scripts/python.exe manage.py createsuperuser
.venv/Scripts/python.exe manage.py runserver 8010
```

Then open <http://127.0.0.1:8010/>.

> On a machine with Smart App Control, the `.exe` shims in `.venv/Scripts`
> (`django-admin.exe`, `pytest.exe`) may be blocked. Go through
> `python -m …` instead, as above.

### Tests

```bash
.venv/Scripts/python.exe -m pytest -q
```

200 tests: 52 pure-domain (money, splits, dates, recurrence, urgency), 100
covering views, filtering, paging and the payer rules, 30 guarding template
syntax, 11 on the daily task, and 7 on the deployment's settings file.

## How it is put together

```
tracker/domain/      pure functions - no Django, no database, no I/O
tracker/models.py    Household, User, Category, Item, Payment
tracker/services.py  operations touching more than one row
tracker/views.py     one function per page
templates/           server-rendered, mobile first
static/css/app.css   hand-written; there is no build step
```

`tracker/domain/` is the part worth protecting. It holds the money arithmetic,
the split rules and the recurrence maths, and it is testable without a
settings module or a migration. Anything that can be computed from its inputs
lives there rather than in a column.

Two decisions shape everything else:

**Money is `Decimal`, always.** Amounts are `DecimalField(14, 2)` and
`tracker/domain/money.py` refuses a float outright. Half of an odd amount gives
the spare cent to the first payer, so shares always sum back to the total —
`56.35` splits to `28.18` and `28.17`, never two of `28.175`.

**Overdue is derived, never stored.** A payment's status column only ever holds
`scheduled`; comparing its due date against today is what makes it overdue.
Nothing goes stale overnight, and the app needs no background job — which is
the whole reason it fits a host that offers none.

## Deploying to PythonAnywhere

Two scripted steps and three clicks. Everything that used to be a placeholder
to fill in is now derived from the account itself, because a half-substituted
`<you>` is the single most common way this goes wrong.

1. **In a Bash console**, clone and run the setup script:

   ```bash
   git clone https://github.com/chienggc/Obligation-Tracker.git ~/tracker
   bash ~/tracker/deploy/setup.sh
   ```

   It picks the newest Python the account offers, builds the virtualenv,
   installs `requirements.txt`, generates `~/tracker/.env.sh` with a fresh
   secret key, migrates, collects static files, and runs `check --deploy`.
   It is safe to run again after a `git pull` — an existing `.env.sh` is left
   alone, so redeploying does not sign everyone out.

2. **Web tab → Add a new web app → Manual configuration** — *not* the Django
   option, which scaffolds a project of its own over the top. Pick the Python
   version the script reported.

3. **Web tab → Virtualenv** → `/home/<you>/tracker/.venv`

4. **Web tab → WSGI configuration file** → delete everything in it and paste
   the contents of `~/tracker/deploy/wsgi.py`. There is nothing to edit: it
   resolves its own paths and reads the settings from `.env.sh`.

5. **Web tab → Reload.**

The site is then at `https://<you>.pythonanywhere.com`.

### Updating the live site

`.github/workflows/pythonanywhere-deploy.yml` does it on every push to `main`.

There is no `git pull` on the host, and that is not an oversight: a free
account has no SSH, and the API cannot run a shell command - a console created
through the API does not actually start until somebody opens it in a browser.
What the API *can* do is write files and reload the web app, so CI runs the
tests, builds the static files, writes the changed ones over the API and
reloads.

Set two repository secrets (Settings -> Secrets and variables -> Actions):

| Secret | Where it comes from |
|---|---|
| `PA_USERNAME` | your PythonAnywhere username |
| `PA_API_TOKEN` | Account page -> **API token** tab -> *Create a new API token* |

`PA_API_TOKEN` is not your password. It can be revoked on its own, and it
cannot be used to sign in to the website - worth preferring wherever a token
will do, since a secret in CI is a secret in more places than your head.

To run it by hand, or to force a full upload after something has drifted:
**Actions -> Deploy to PythonAnywhere -> Run workflow**, ticking *full*.

Locally, the same script works:

```bash
PA_USERNAME=<you> PA_API_TOKEN=<token> python scripts/deploy_pythonanywhere.py --dry-run
```

**What it will not touch.** The upload list is `git ls-files` plus
`staticfiles/`. `db.sqlite3`, `.env.sh` and `data/export.json` are gitignored,
so the deploy cannot overwrite the live database or the secret key - and a
test asserts it. That matters more than it looks: the database on the host is
the only copy of the household's history.

**Migrations are the exception, and the deploy stops rather than guessing.**
Nothing in CI can run `migrate` on the host. New code against an un-migrated
database is a missing table on every page, so when a migration is among the
changed files the deploy uploads everything and then **deliberately does not
reload**, failing the run instead. PythonAnywhere keeps serving the code it
already holds in memory, so the live site carries on untouched on the old code
until you apply the migration:

```bash
cd ~/tracker && source .env.sh && .venv/bin/python manage.py migrate
```

Then press Reload on the Web tab, or re-run the workflow, which will find
nothing to upload and simply reload. This is rare - schema changes, not
content.

### Keeping the free app alive

`.github/workflows/pythonanywhere-renew.yml` clicks "Run until 1 month from
today" on a schedule, because a free web app expires monthly and there is no
API for the expiry button - it is the one thing that genuinely needs the
browser automation, and hence `PA_PASSWORD`. If PythonAnywhere ever adds 2FA
to that account, this is what will break.

### Why the settings live in a shell file

A scheduled task runs in a plain bash shell and inherits **nothing** from the
WSGI file. Settings pasted into the WSGI file and exports repeated in the
task's command line is how a working web app ends up with a task that dies on
`SECRET_KEY` months later, when one of the two copies is rotated.

So there is one file. The task sources it; the web app parses it with
`config/envfile.py`, which is covered by the test suite, and a test asserts
that every `DJANGO_*` variable `settings.py` reads is one `deploy/setup.sh`
actually writes.

### The daily scheduled task

A scheduled task runs in a plain bash shell and **does not inherit the WSGI
file's environment**, which is the usual reason a working web app has a task
that fails on `SECRET_KEY`. So keep the settings in one file both can use.

Create `~/tracker/.env.sh` (it is gitignored):

```bash
export DJANGO_DEBUG=0
export DJANGO_SECRET_KEY='<the same long random string>'
export DJANGO_ALLOWED_HOSTS='<you>.pythonanywhere.com'
export DJANGO_DB_PATH='/home/<you>/tracker/db.sqlite3'
export DJANGO_TIME_ZONE='Asia/Singapore'
export DJANGO_MANIFEST_STATIC=1
export DJANGO_SSL_REDIRECT=0
```

**Check the Tasks tab first.** Free accounts created before 2026-01-15
(2026-01-08 on the EU system) get one daily task; newer free ones get none.
Nothing breaks without it — see below — but it is worth knowing which you have.

Then Tasks tab → add a **daily** task. Pick a UTC time that is a quiet hour
where you are — `18:00` UTC is 02:00 in Singapore:

```
cd /home/<you>/tracker && source .env.sh && .venv/bin/python manage.py daily_tick
```

Check it with a dry run in a console first:

```bash
cd ~/tracker && source .env.sh && .venv/bin/python manage.py daily_tick --dry-run
```

**What it does**, both date-granular, which is why once a day is enough rather
than a compromise:

1. Records the standing orders that have come due — every `auto_pay` item whose
   occurrence is now in the past, marked `auto_marked` so an assumed payment
   never reads the same as one somebody checked against a statement, and dated
   the day it was *due* rather than the day the task ran.
2. Tops up each recurring item's occurrence window, so a monthly item created a
   year ago does not quietly run out of future rows and empty the calendar.

It is **idempotent** — a task that fires twice, or a hand run after the
scheduler already went, changes nothing the second time. And the dashboard
keeps its "record them as paid" button, going through the same code, so a task
that fails or was never set up is not a dead end.

Timezones matter here: the task runs on PythonAnywhere's UTC clock, and for the
first eight hours of a Singapore day that is still yesterday. The command takes
"today" from the household member's own timezone rather than the server's, so
an item due today is swept today.

### Bringing the data across

The database is gitignored, so pushing to GitHub and running the setup script
gives you the code and an **empty** database. The data goes over separately,
and there are two ways.

**Copy the file (simplest).** The database is one SQLite file, ~300 KB, and
the format is identical on Windows and Linux. It carries the accounts and
their password hashes with it, so you sign in exactly as you do locally —
no `createsuperuser`, no resetting anything.

1. Locally, make sure nothing is mid-write, so the copy is self-contained:

   ```bash
   .venv/Scripts/python.exe manage.py shell -c "from django.db import connection; connection.cursor().execute('PRAGMA wal_checkpoint(TRUNCATE)')"
   ```

   If `db.sqlite3-wal` and `db.sqlite3-shm` are gone afterwards, `db.sqlite3`
   holds everything.

2. PythonAnywhere → **Files** tab → `/home/<you>/tracker/` → **Upload a file**
   → pick `db.sqlite3`. It replaces the empty one the setup script made.

3. Console, to confirm it travelled and to apply any migration it predates:

   ```bash
   cd ~/tracker && source .env.sh
   .venv/bin/python manage.py migrate --noinput
   .venv/bin/python manage.py shell -c "from tracker.models import Item, Payment; print(Item.objects.count(), 'items;', Payment.objects.count(), 'payments')"
   ```

4. **Web tab → Reload.**

**Or re-import from the export**, which is the path to use if the database
is ever in doubt, because the importer checks itself:

1. Produce `data/export.json` locally (see [data/README.md](data/README.md)).
2. Files tab → upload it to `/home/<you>/tracker/data/`.
3. ```bash
   cd ~/tracker && source .env.sh
   .venv/bin/python manage.py import_legacy --file data/export.json
   ```

   It compares item count, payment count, per-currency totals and the number
   of split items against the export, prints each, and refuses to finish if a
   single cent differs.
4. Delete the upload — there is no reason to leave a copy of the household's
   finances in the web root: `rm ~/tracker/data/export.json`

Whichever route, the database is now the only copy that matters. See
**Backups** below.

## What the free tier costs you

| | |
|---|---|
| No always-on process | No minute-by-minute worker. A free account created before 2026-01-15 also gets one **daily scheduled task**, which is all this app needs since everything it does is date-granular; newer free accounts get none. Either way the app is correct without it: overdue is derived at read time, and the dashboard's "record them as paid" button runs the same sweep by hand. |
| No outbound SMTP | No reminder email at all. The dashboard derives "overdue" and "due soon" instead, which is where most of that value was. |
| 100 CPU-seconds/day | The real limit. Two people browsing should fit; heavy report pages are what would burn it. |
| 512 MB storage | Plenty for the database. Documents are linked, not uploaded. |
| One app, `*.pythonanywhere.com` | No custom domain. |

## Backups

There are none built in. The database is one file — copy it somewhere off the
host on a schedule you will actually keep:

```bash
.venv/bin/python manage.py dumpdata tracker --indent 2 > backup-$(date +%F).json
```

A backup nobody has restored is not a backup; restore one into a scratch
database occasionally and compare the counts.
