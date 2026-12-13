"""
Django settings for PaySplit.
Secrets and environment-specific values come from environment variables:
the .env file locally, Render's environment settings in production.
"""
import os
import sys
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() in ("1", "true", "yes")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# Render sets RENDER_EXTERNAL_HOSTNAME (e.g. paysplit.onrender.com); trust it automatically
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "accounts",
    "ledger",
    "destinations",
    "payments",
    "kyc",
    "splits",
    "notifications",
    "transactions",
    "dashboard",
    "audit",
    "profiles",
    "health",
    "reconciliation",
    "staff",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves static files in production
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "config.logging.RequestContextMiddleware",  # request id and user id on every log line
    "staff.access.KeepStaffOnStaffPages",  # staff accounts stay on the staff pages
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
                "notifications.context_processors.unread_notifications",
                "staff.context_processors.open_alert_count",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# In production, WhiteNoise serves compressed static files with cache-busting names
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

# Authentication
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "dashboard:home"
LOGOUT_REDIRECT_URL = "landing"
PASSWORD_RESET_TIMEOUT = 60 * 60  # reset links expire after 1 hour

# Cookies: HttpOnly always; Secure (HTTPS only) whenever DEBUG is off
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG

# HTTPS in production: Render terminates TLS and forwards the original scheme in this header
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24  # one day; raise once the domain is final
    SECURE_CONTENT_TYPE_NOSNIFF = True

# Email: printed to the console locally. In production, Brevo's SMTP relay: set EMAIL_BACKEND to
# django.core.mail.backends.smtp.EmailBackend and the Brevo SMTP login below (from Brevo > SMTP & API).
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp-relay.brevo.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "PaySplit <no-reply@paysplit.local>")
# The web address emails link to, e.g. https://paysplit.onrender.com
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000")
# A long random secret the scheduler sends to run the scheduled jobs (see notifications/views.py)
JOBS_SECRET = os.environ.get("JOBS_SECRET", "")

# Profile photos (Cloudinary). The cloudinary library reads CLOUDINARY_URL itself
# (cloudinary://<api key>:<api secret>@<cloud name>, in .env and Render; never in code).
# Without it, photo uploads are switched off and everyone keeps their initials.
PROFILE_PHOTOS_ENABLED = bool(os.environ.get("CLOUDINARY_URL"))

# Identity verification (KYC): Dojah sandbox. Base URL is https://api.dojah.io in production.
DOJAH_APP_ID = os.environ.get("DOJAH_APP_ID", "")
DOJAH_SECRET_KEY = os.environ.get("DOJAH_SECRET_KEY", "")
DOJAH_BASE_URL = os.environ.get("DOJAH_BASE_URL", "https://sandbox.dojah.io")

# Payments: HePaid (the gateway provided for PaySplit), test mode
HEPAID_SECRET_KEY = os.environ.get("HEPAID_SECRET_KEY", "")
HEPAID_BASE_URL = os.environ.get("HEPAID_BASE_URL", "https://hepaid-be-dev-14573850302.europe-west1.run.app/v1")
# The whsec_ secret HePaid shows when a webhook endpoint is added in its console
HEPAID_WEBHOOK_SECRET = os.environ.get("HEPAID_WEBHOOK_SECRET", "")
# Test keys mean sandbox mode, where staff may simulate a salary payment (no real money exists to pay in)
PAYMENTS_SANDBOX = HEPAID_SECRET_KEY.startswith("hp_test_")


# Cache: kept in the database (table made by "createcachetable" in build.sh), so rate-limit counts
# are shared by every server process and survive restarts (scope §6 rate limiting).
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "paysplit_cache"}}

# Structured logging (scope §6): one JSON line per event, with secrets and personal data masked
# (config/logging.py). LOG_LEVEL can be raised to WARNING to make the logs quieter.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
if "test" in sys.argv:
    LOG_LEVEL = "CRITICAL"  # keep test output readable; the logging tests attach their own handler
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_context": {"()": "config.logging.RequestContextFilter"}},
    "formatters": {"json": {"()": "config.logging.JsonFormatter"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["request_context"]},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Django's own messages: errors and slow-request warnings only
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

# Error tracking (scope §6): on only when SENTRY_DSN is set (in .env and Render; never in code).
# SENTRY_ENVIRONMENT tells errors from the laptop and from the live site apart.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN and "test" not in sys.argv:
    from config.sentry import init_sentry

    init_sentry(
        SENTRY_DSN,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "development" if DEBUG else "production"),
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0")),
    )
