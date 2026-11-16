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

86 tests: 52 pure-domain (money, splits, dates, recurrence, urgency) and 34
covering views, scoping and the settlement services.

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

1. **Upload the code.** A Bash console on PythonAnywhere:

   ```bash
   git clone <your repo> ~/tracker
   cd ~/tracker
   python3.13 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

2. **Create the web app.** Web tab → Add a new web app → **Manual
   configuration** (not "Django" — that scaffolds its own project) → pick the
   Python version matching your virtualenv.

3. **Point it at the virtualenv.** Web tab → Virtualenv → `/home/<you>/tracker/.venv`

4. **Edit the WSGI file** (Web tab → WSGI configuration file). Replace the
   contents with:

   ```python
   import os, sys

   path = "/home/<you>/tracker"
   if path not in sys.path:
       sys.path.insert(0, path)

   os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
   os.environ["DJANGO_DEBUG"] = "0"
   os.environ["DJANGO_SECRET_KEY"] = "<a long random string>"
   os.environ["DJANGO_ALLOWED_HOSTS"] = "<you>.pythonanywhere.com"
   os.environ["DJANGO_DB_PATH"] = "/home/<you>/tracker/db.sqlite3"
   os.environ["DJANGO_TIME_ZONE"] = "Asia/Singapore"
   os.environ["DJANGO_MANIFEST_STATIC"] = "1"
   # PythonAnywhere terminates TLS in front of the app, so letting Django
   # redirect to https as well just makes a loop.
   os.environ["DJANGO_SSL_REDIRECT"] = "0"

   from django.core.wsgi import get_wsgi_application
   application = get_wsgi_application()
   ```

   Generate the secret key with:
   `python -c "import secrets; print(secrets.token_urlsafe(64))"`

5. **Migrate and collect static**, in the console, with the same env vars set:

   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py collectstatic --noinput
   ```

6. **Create the two accounts.** Sign-in accepts either the email address or a
   short username, so `choon` works as well as the full address.

   ```bash
   cd ~/tracker && source .env.sh
   .venv/bin/python manage.py createsuperuser     # asks for email and password
   ```

   Then set the username and household — easiest in `/admin/` once you can
   sign in, or in a shell:

   ```python
   from tracker.models import User, Household
   household = Household.objects.first()          # or create one
   me = User.objects.get(email="you@example.com")
   me.username, me.payer_name, me.household = "choon", "Choon", household
   me.save()
   ```

   Add the second person the same way, with the **same household** so you both
   see the same items.

   Never put a password in a file, a commit or a task's command line. Use
   `manage.py createsuperuser`, which prompts, or
   `manage.py changepassword <email>` to change one later.

7. **Reload** from the Web tab.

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

**`data/export.json` is gitignored**, because it is real financial history and
does not belong in a repository. So pushing to GitHub and pulling on the host
gives you the code and an *empty* database. The data goes over separately:

1. Produce `data/export.json` locally (see [data/README.md](data/README.md)).
   It is about 134 KB.
2. PythonAnywhere → **Files** tab → navigate to `/home/<you>/tracker/data/`
   → **Upload a file**.
3. In a console:

   ```bash
   cd ~/tracker && source .env.sh
   .venv/bin/python manage.py import_legacy --file data/export.json
   ```

The importer verifies itself — it compares item count, payment count,
per-currency totals and the number of split items against the export, prints
each, and refuses to finish if a single cent differs.

4. Delete the upload afterwards; it has done its job and there is no reason to
   leave a copy of the household's finances sitting in the web root:

   ```bash
   rm ~/tracker/data/export.json
   ```

## What the free tier costs you

| | |
|---|---|
| No always-on process | No minute-by-minute worker — but the free tier does give a **daily scheduled task**, which is all this app needs, since everything it does is date-granular. See above. |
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
