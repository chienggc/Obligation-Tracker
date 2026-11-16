"""PythonAnywhere WSGI entry point.

Paste the whole of this file into the Web tab's "WSGI configuration file",
replacing everything already there. There is nothing to fill in: the path
comes from the account's own home directory, and every setting comes from
`~/tracker/.env.sh`, which `deploy/setup.sh` generates.

The parsing lives in `config/envfile.py` so that it is covered by the test
suite. A file that only ever runs after being pasted into a web form is the
last place to put logic nothing can test.
"""

import os
import sys

PROJECT = os.path.join(os.path.expanduser("~"), "tracker")

if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from config.envfile import load  # noqa: E402

load(os.path.join(PROJECT, ".env.sh"))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from django.core.wsgi import get_wsgi_application  # noqa: E402

application = get_wsgi_application()
