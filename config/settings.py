"""Django settings.

One file switched by environment variables, because the deployment target is a
single PythonAnywhere web app and a settings package would be more ceremony
than it earns. Anything secret or host-specific comes from the environment; the
defaults here are the ones that make `manage.py runserver` work locally.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    return [part.strip() for part in os.environ.get(name, "").split(",") if part.strip()]


# --- core -------------------------------------------------------------------

# Dev default only. On PythonAnywhere set DJANGO_SECRET_KEY in the WSGI file;
# leaving this one in place in production would let anyone forge a session.
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY", "dev-only-insecure-key-change-before-deploying"
)

DEBUG = _env_bool("DJANGO_DEBUG", True)

# PythonAnywhere serves on <username>.pythonanywhere.com; supply it through the
# environment rather than hard-coding a username here.
ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS") or (
    ["localhost", "127.0.0.1", "[::1]", "testserver"] if DEBUG else []
)

CSRF_TRUSTED_ORIGINS = [
    f"https://{host}"
    for host in ALLOWED_HOSTS
    if not host.startswith(("localhost", "127.", "[", "testserver"))
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "tracker",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "tracker.context.nav",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# --- database ---------------------------------------------------------------

# SQLite on purpose: the free tier offers nothing else, and at a few hundred
# rows it is the right size. Money safety does not depend on the engine -
# Django's DecimalField converts in Python, so no float reaches an amount.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DJANGO_DB_PATH", str(BASE_DIR / "db.sqlite3")),
        "OPTIONS": {
            # WAL keeps a reader from blocking the writer, which matters when
            # two people hit one small worker at the same time.
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --- auth -------------------------------------------------------------------

AUTH_USER_MODEL = "tracker.User"

# Email stays the canonical identifier; the backend also accepts the short
# username, because typing "choon" on a phone beats typing an address.
AUTHENTICATION_BACKENDS = ["tracker.auth_backends.EmailOrUsernameBackend"]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Two people on their own phones: staying signed in is the point.
SESSION_COOKIE_AGE = 60 * 60 * 24 * 60
SESSION_SAVE_EVERY_REQUEST = True


# --- i18n / time ------------------------------------------------------------

LANGUAGE_CODE = "en-gb"
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Singapore")
USE_I18N = True
USE_TZ = True


# --- static -----------------------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# WhiteNoise serves static files from the app process, so there is one less
# thing to configure in PythonAnywhere's web UI and it behaves identically in
# development.
#
# The hashed-manifest backend is opt-in rather than the default because it
# raises "Missing staticfiles manifest entry" for every page until
# `collectstatic` has run - which is never, in tests. Set
# DJANGO_MANIFEST_STATIC=1 on the deployed app, after collectstatic, to get
# far-future caching; leave it unset everywhere else.
_static_backend = (
    "whitenoise.storage.CompressedManifestStaticFilesStorage"
    if _env_bool("DJANGO_MANIFEST_STATIC", False)
    else "django.contrib.staticfiles.storage.StaticFilesStorage"
)

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": _static_backend},
}


# --- security (only meaningful once DEBUG is off) ---------------------------

if not DEBUG:
    SECURE_SSL_REDIRECT = _env_bool("DJANGO_SSL_REDIRECT", True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    # Never preload or include subdomains on a shared domain: that would be
    # asserting HSTS for everybody else on pythonanywhere.com.
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    X_FRAME_OPTIONS = "DENY"
    SECURE_CONTENT_TYPE_NOSNIFF = True

MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
