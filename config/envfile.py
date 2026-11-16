"""Reading `.env.sh` from Python.

The deployment keeps its settings in one shell file. The scheduled task
sources it, because a task runs in a plain bash shell and inherits nothing
from the web app. The web app cannot source a shell script, so it parses the
same file with this.

One file, one copy of the secret key. The alternative - settings pasted into
the WSGI file and exports duplicated in the task's command line - is how a
working web app ends up with a task that dies on SECRET_KEY, months later,
because somebody rotated the key in one place.

This is not a shell parser. It reads `export NAME=value`, with the value
optionally quoted, and skips anything else rather than guessing. That is the
whole format `deploy/setup.sh` writes.
"""

from __future__ import annotations

import os
import re
from typing import Dict

EXPORT = re.compile(r"^\s*export\s+([A-Za-z_][A-Za-z0-9_]*)=(.*?)\s*$")


def parse(text: str) -> Dict[str, str]:
    """`export` assignments in `text`, as a dict. Later wins over earlier."""
    found: Dict[str, str] = {}
    for line in text.splitlines():
        match = EXPORT.match(line)
        if not match:
            continue
        name, raw = match.group(1), match.group(2)
        if len(raw) >= 2 and raw[0] in "'\"" and raw[-1] == raw[0]:
            raw = raw[1:-1]
        found[name] = raw
    return found


def load(path: str | os.PathLike[str]) -> Dict[str, str]:
    """Parse `path` into `os.environ`, and return what it set.

    Uses `setdefault`, so a variable genuinely present in the environment is
    never clobbered by the file - which is what makes it safe to run a command
    with an override in front of it.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            values = parse(handle.read())
    except FileNotFoundError:
        raise RuntimeError(
            f"{path} is missing. Run `bash ~/tracker/deploy/setup.sh` in a "
            f"Bash console first - it generates the file and the secret key."
        ) from None

    for name, value in values.items():
        os.environ.setdefault(name, value)
    return values
