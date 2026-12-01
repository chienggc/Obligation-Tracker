"""Deploy to PythonAnywhere over the official API.

A free account has no SSH, and the API cannot run a shell command: a console
created through the API does not actually start until somebody opens it in a
browser. So "deploy" here is the two things the API *can* do - write files,
and reload the web app.

    POST /api/v0/user/{user}/files/path{abs_path}     multipart field "content"
    POST /api/v0/user/{user}/webapps/{domain}/reload/

**The file list comes from `git ls-files`.** That is the safety property worth
stating plainly: it is an allowlist of tracked files, and `db.sqlite3`,
`.env.sh` and `data/export.json` are all gitignored, so this cannot overwrite
the live database or the secret key no matter how it is invoked. The database
on the host is the only copy of the household's financial history.

`staticfiles/` is added on top, because collectstatic runs in CI (the host
cannot be told to run it) and ManifestStaticFilesStorage needs the hashed
files and the manifest to match the templates exactly.

A digest manifest is kept on the host, so each run uploads only what changed.
The API allows 40 requests a minute and a full sync is ~200 files; a normal
deploy is a handful.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]

USERNAME = os.environ.get("PA_USERNAME", "")
TOKEN = os.environ.get("PA_API_TOKEN", "")
HOST = os.environ.get("PA_HOST", "www.pythonanywhere.com")
DOMAIN = os.environ.get("PA_DOMAIN") or f"{USERNAME}.pythonanywhere.com"
REMOTE_ROOT = os.environ.get("PA_PROJECT") or f"/home/{USERNAME}/tracker"

MANIFEST_NAME = ".deploy-manifest.json"

#: Belt and braces. `git ls-files` already excludes these, but this deploy can
#: destroy data if it is ever wrong, so the guard is restated rather than
#: assumed. Matched against the path relative to the project root.
NEVER_UPLOAD = (
    "db.sqlite3",
    "db.sqlite3-wal",
    "db.sqlite3-shm",
    ".env",
    ".env.sh",
    "data/export.json",
)


#: PythonAnywhere usernames are a short alphanumeric handle. The check exists
#: because the website's login box accepts an email as well, so the same
#: secret can look correct to a human and be useless to the API - which would
#: otherwise show up as 212 consecutive 404s rather than as one wrong value.
USERNAME_SHAPE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def looks_like_a_username(value: str) -> bool:
    return bool(USERNAME_SHAPE.match(value or ""))


MIGRATIONS_PREFIX = "tracker/migrations/"


def needs_migration(changed) -> bool:
    """Whether anything being uploaded is a migration.

    Worth its own name because the consequence is the whole reason this
    script does not always reload: new code against an un-migrated database
    is a missing table on every page, and that symptom looks nothing like its
    cause, which was a deploy that reported success.
    """
    return any(str(rel).startswith(MIGRATIONS_PREFIX) for rel in changed)


class RateLimiter:
    """40 requests a minute, per the API docs. Sleeps only when it must."""

    def __init__(self, limit: int = 36, window: float = 60.0) -> None:
        self.limit, self.window, self.calls = limit, window, deque()

    def wait(self) -> None:
        now = time.monotonic()
        while self.calls and now - self.calls[0] > self.window:
            self.calls.popleft()
        if len(self.calls) >= self.limit:
            nap = self.window - (now - self.calls[0]) + 0.5
            if nap > 0:
                print(f"    (rate limit: pausing {nap:.0f}s)")
                time.sleep(nap)
        self.calls.append(time.monotonic())


limiter = RateLimiter()
session = requests.Session()
session.headers["Authorization"] = f"Token {TOKEN}"


def call(method: str, path: str, **kwargs) -> requests.Response:
    url = f"https://{HOST}/api/v0/user/{USERNAME}{path}"
    for attempt in range(4):
        limiter.wait()
        response = session.request(method, url, timeout=60, **kwargs)
        if response.status_code == 429:
            back = 2 ** attempt * 5
            print(f"    (429, retrying in {back}s)")
            time.sleep(back)
            continue
        return response
    return response


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files_to_consider() -> list[str]:
    """Tracked files, plus the built static output."""
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()

    static = [
        str(p.relative_to(ROOT)).replace("\\", "/")
        for p in (ROOT / "staticfiles").rglob("*")
        if p.is_file()
    ]

    chosen = []
    for rel in sorted(set(tracked) | set(static)):
        if rel in NEVER_UPLOAD:
            print(f"  refusing to upload {rel}")
            continue
        if (ROOT / rel).is_file():
            chosen.append(rel)
    return chosen


def remote_manifest() -> dict[str, str]:
    response = call("GET", f"/files/path{REMOTE_ROOT}/{MANIFEST_NAME}")
    if response.status_code == 200:
        try:
            return json.loads(response.content.decode("utf-8"))
        except ValueError:
            print("  manifest on host is unreadable; treating as a full sync")
    elif response.status_code != 404:
        print(f"  manifest fetch returned {response.status_code}; full sync")
    return {}


def upload(rel: str) -> None:
    target = f"{REMOTE_ROOT}/{rel}"
    with open(ROOT / rel, "rb") as handle:
        response = call(
            "POST", f"/files/path{target}", files={"content": (Path(rel).name, handle)}
        )
    if response.status_code not in (200, 201):
        raise SystemExit(
            f"upload of {rel} failed: {response.status_code} {response.text[:300]}"
        )


def reload_web_app() -> int:
    """Make the web app pick up whatever is now on disk.

    An ordinary API call - nothing here needs a browser. The renew workflow
    drives one only because the expiry button has no endpoint; reload does,
    and using it means a revocable token rather than the account password,
    and nothing that breaks when PythonAnywhere changes their HTML.

    Returns a process exit code rather than raising, since it is also the
    whole of `--reload-only`.
    """
    print(f"reloading {DOMAIN} ...")
    response = call("POST", f"/webapps/{DOMAIN}/reload/")
    if response.status_code not in (200, 201):
        print(
            f"reload failed: {response.status_code} {response.text[:300]}",
            file=sys.stderr,
        )
        return 1
    print("reloaded.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="ignore the manifest")
    parser.add_argument("--dry-run", action="store_true", help="say what would go")
    parser.add_argument("--no-reload", action="store_true")
    parser.add_argument(
        "--assume-migrated",
        action="store_true",
        help=(
            "reload even though a migration is among the changed files, "
            "because it has already been applied on the host by hand"
        ),
    )
    parser.add_argument(
        "--reload-only",
        action="store_true",
        help="upload nothing; just reload the web app",
    )
    args = parser.parse_args()

    if not USERNAME or not TOKEN:
        print("Set PA_USERNAME and PA_API_TOKEN.", file=sys.stderr)
        return 2

    if not looks_like_a_username(USERNAME):
        print(
            f"PA_USERNAME is {USERNAME!r}, which is not a PythonAnywhere "
            f"username.\n"
            f"\n"
            f"The website's login box takes 'Username or email address', so an "
            f"email\nworks there - but the API addresses an account by "
            f"username only, and\nevery path here is built from it:\n"
            f"\n"
            f"    /api/v0/user/<username>/files/path/home/<username>/tracker/...\n"
            f"\n"
            f"Use the short name, the one in your dashboard URL.",
            file=sys.stderr,
        )
        return 2

    print(f"target: {USERNAME}@{HOST}  ->  {REMOTE_ROOT}  (reload {DOMAIN})")

    # The step after applying a migration by hand. The files are already on
    # the host - the deploy that carried them refused to reload precisely so
    # the site would keep serving working code - so all that is left is to
    # pick them up. Reloading is an API call, not a button: nothing here needs
    # a browser.
    if args.reload_only:
        return reload_web_app()

    local = {rel: digest(ROOT / rel) for rel in files_to_consider()}
    previous = {} if args.all else remote_manifest()

    changed = [rel for rel, sha in local.items() if previous.get(rel) != sha]
    gone = sorted(set(previous) - set(local))

    print(f"{len(local)} files considered, {len(changed)} to upload")
    if gone:
        print(f"note: {len(gone)} file(s) no longer exist locally; left on the host")
        for rel in gone[:10]:
            print(f"  stale: {rel}")

    if args.dry_run:
        for rel in changed:
            print(f"  would upload {rel}")
        return 0

    if not changed:
        print("nothing changed.")
    for index, rel in enumerate(changed, 1):
        print(f"  [{index}/{len(changed)}] {rel}")
        upload(rel)

    # Written last, so a run that dies half way does not claim files it never
    # sent - the next run simply re-uploads them.
    if changed:
        call(
            "POST",
            f"/files/path{REMOTE_ROOT}/{MANIFEST_NAME}",
            files={"content": (MANIFEST_NAME, json.dumps(local, indent=0).encode())},
        )

    # The one case where finishing the job would break the site. New code
    # against an un-migrated database is a missing table on every page, and
    # the API cannot run `migrate`. PythonAnywhere keeps serving the code it
    # already holds in memory until the app is reloaded - so the files go up,
    # the reload does not happen, and the live site carries on untouched on
    # the old code until the migration is applied by hand.
    if needs_migration(changed) and not args.assume_migrated:
        print(
            "\n*** A MIGRATION CHANGED - NOT RELOADING ***\n\n"
            "The files are uploaded. The site is still serving the previous\n"
            "code and is unaffected, which is deliberate: reloading now would\n"
            "run new code against an old database.\n\n"
            "Apply it in a PythonAnywhere Bash console:\n\n"
            "    cd ~/tracker && source .env.sh && "
            ".venv/bin/python manage.py migrate\n\n"
            "Then press Reload on the Web tab, or re-run this workflow, which\n"
            "will find nothing to upload and simply reload.\n"
        )
        # Non-zero, so the run goes red and GitHub says so. A green
        # "deployed" that quietly left the site on old code is worse than a
        # failure that tells you exactly what to type.
        return 1

    if not args.no_reload:
        return reload_web_app()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
