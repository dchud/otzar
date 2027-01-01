import os
import zoneinfo
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from dotenv import load_dotenv

from otzar import build_info

BASE_DIR = Path(__file__).resolve().parent.parent

# The project's own .env, beside manage.py, and no other. Given no path,
# python-dotenv searches upward from this file and loads the first .env
# it meets, so a checkout inside another one -- a git worktree under
# tmp/ -- would run on the outer checkout's settings and keys. Variables
# already in the environment win over the file.
load_dotenv(BASE_DIR / ".env")

# Resolved here so it is read once per process, at startup. Shelling out
# to git during a render would pay a subprocess on every page for a
# value that cannot change while the process runs.
BUILD_INFO = build_info.resolve(BASE_DIR)

_DEV_SECRET_KEY = "django-insecure-dev-only-change-me"

# An empty SECRET_KEY= line in .env reads as "", which falls back the
# same way an absent one does.
SECRET_KEY = os.environ.get("SECRET_KEY") or _DEV_SECRET_KEY

# False unless set: a .env that has lost the line, or the image run
# without one, serves as production does rather than showing settings
# and paths on its error pages. Local development sets DEBUG=true in
# .env, as .env.example does. entrypoint.sh reads the value the same
# way.
DEBUG = os.environ.get("DEBUG", "false").lower() in ("true", "1", "yes")

# The fallback is published in this file, so a production process
# running on it signs sessions and CSRF tokens with a key anyone can
# read. Refuse to start rather than run that way.
if not DEBUG and SECRET_KEY == _DEV_SECRET_KEY:
    raise ImproperlyConfigured(
        "SECRET_KEY must be set when DEBUG is false. For local "
        "development, copy .env.example to .env, which sets DEBUG=true."
    )

ALLOWED_HOSTS = [
    h.strip()
    for h in (os.environ.get("ALLOWED_HOSTS") or "localhost,127.0.0.1").split(
        ","
    )
    if h.strip()
]

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if o.strip()
]

INSTALLED_APPS = [
    "otzar.apps.OtzarAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django_tailwind_cli",
    "django_extensions",
    "axes",
    "catalog",
    "sources",
    "ingest",
    "otzar",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Near the top so these headers reach every response, including the
    # static files WhiteNoise answers and the site password gate page,
    # which takes its style nonce from the CSP middleware.
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "otzar.middleware.PermissionsPolicyMiddleware",
    "otzar.middleware.RobotsTagMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Below WhiteNoise and above everything that writes a response body.
    #
    # Below WhiteNoise because WhiteNoise answers static requests itself
    # and never calls what follows it, so the files it already
    # compressed once at collect time are not compressed again on every
    # request. Above the rest because compression has to be the last
    # thing that happens to a body on the way out.
    #
    # On BREACH: compressing a response that carries a secret next to
    # attacker-supplied text leaks the secret through the response
    # length -- the attacker submits a guess, and a guess that matches
    # the secret compresses better than one that does not. Django masks
    # the CSRF token with a fresh random pad on every render, so the
    # token never appears twice as the same bytes and a guess has
    # nothing to compress against. Session identifiers travel in
    # cookies, not in bodies, so the same page carries no other secret
    # worth extracting. The pages here that mix user-supplied text with
    # a form -- search results, the catalogue, the ingest workflow --
    # are covered by that masking, so compression is safe.
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Below authentication, which it asks who is signed in.
    "ingest.middleware.QueueCountMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "otzar.middleware.SitePasswordMiddleware",
    # Last, as django-axes requires: it turns a lockout raised during
    # authentication into the lockout response.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "otzar.urls"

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
                # The response's CSP nonce, as csp_nonce. It is made, and
                # named in the header, only if a template renders it.
                "django.template.context_processors.csp",
                "otzar.context_processors.site_chrome",
            ],
        },
    },
]

WSGI_APPLICATION = "otzar.wsgi.application"

# Root for persistent data: the SQLite database, the file-based caches
# and uploaded media all live under it. Point it at storage that
# outlives the process; defaults to the project directory. A relative
# path is taken from the project directory, as .env is, not from
# wherever the command was started.
DATA_DIR = (BASE_DIR / (os.environ.get("DATA_DIR") or BASE_DIR)).resolve()

# Both caches are file caches, so that the worker processes share them.
# A FileBasedCache keeps one file per entry. A write that finds
# MAX_ENTRIES files deletes a third of them at random, expired or not,
# and an expired entry is deleted only when it is read, so every entry
# written counts towards the limit until a cull takes it. To decide
# whether to cull, every write lists the directory, which takes time in
# proportion to the files in it: about 12 ms for 10,000 on a
# development machine, and ten times that for ten times the limit.
#
# "default" holds everything else: the catalogs' and VIAF's answers (30
# days with records, one day without) and search progress (ten
# minutes). A book stores up to about 25 entries: up to nine NLI
# answers and four LC ones for a title page, or three to six for an
# ISBN, a progress record, and up to four VIAF answers for each author.
# 10,000 entries hold a month at ten books a day. An answer is stored
# compressed: one with no records fits in one disk block, and one with
# 50 records, the most a query asks for, takes about 50 KB by the saved
# answers in tests/fixtures. A full cache is under 500 MB if no entry
# is larger than that. A catalog's title search stops at the first
# query that finds records, so most entries are one block, and a full
# cache is nearer 100 MB.
#
# "gate" holds only the site password gate's count of wrong passwords
# for each address (otzar/middleware.py), so that no other entry can
# push a count out before its hour is up: a count goes early only once
# 10,000 addresses have one on file. It is written only when a wrong
# password is entered, and 10,000 counts of one block each are 40 MB.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": DATA_DIR / "cache",
        "OPTIONS": {"MAX_ENTRIES": 10_000},
    },
    "gate": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": DATA_DIR / "gate",
        "OPTIONS": {"MAX_ENTRIES": 10_000},
    },
}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "db.sqlite3",
        "OPTIONS": {
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;",
            # Take the write lock when a transaction starts, where it
            # waits its turn for up to busy_timeout. SQLite's default is
            # to take it at the first write, and a transaction that has
            # read by then fails at once, without waiting, if another
            # connection has written since.
            "transaction_mode": "IMMEDIATE",
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"
    },
]

LANGUAGE_CODE = "en-us"

# The site's local zone: where a day begins and ends (the daily OCR
# cap resets at its midnight) and how times are shown. USE_TZ keeps
# every stored datetime in UTC whatever this says, so changing it moves
# no data. An empty TIME_ZONE= line falls back to UTC, like an absent
# one. A misspelled name is refused here, at startup, rather than left
# to fail on the first request that needs the zone.
TIME_ZONE = os.environ.get("TIME_ZONE") or "UTC"
try:
    zoneinfo.ZoneInfo(TIME_ZONE)
except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
    raise ImproperlyConfigured(
        f"TIME_ZONE {TIME_ZONE!r} is not a known IANA time zone name, "
        "such as America/New_York or UTC."
    ) from exc
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

# Compress static files when they are collected, not when they are
# served. WhiteNoise writes a .gz (and a .br where brotli is available)
# beside each collected file and serves whichever the browser accepts,
# so the compiled stylesheet and the vendored HTMX and Alpine bundles --
# roughly 130 KB of text between them -- reach a phone at about a
# quarter of that, and the work is done once per build rather than once
# per request.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = DATA_DIR / "media"

# Media goes to S3 when a bucket is named, and to MEDIA_ROOT otherwise,
# so local development, CI and both test suites keep the filesystem.
# The code reaches media only through the storage API (.open, .delete,
# .url, default_storage), which is what makes the switch a setting.
#
# The bucket is private. .url returns a presigned URL, so an image is
# reachable only through a link the app has just handed out. Six hours
# covers a review page left open through a working session; a link
# copied out of a page stops working after that. No ACL is sent:
# buckets created with the default object ownership setting reject
# ACLs, and privacy comes from the bucket's public access block.
#
# boto3 finds the credentials itself: AWS_ACCESS_KEY_ID and
# AWS_SECRET_ACCESS_KEY where they are set, as in the local rehearsal,
# and otherwise the instance role on EC2. A URL signed with the role's
# temporary credentials stops working when they expire, which can be
# before its six hours are up. AWS_S3_ENDPOINT_URL points the backend
# at another S3-compatible service.
AWS_S3_MEDIA_BUCKET = os.environ.get("AWS_S3_MEDIA_BUCKET", "").strip()
AWS_S3_REGION = os.environ.get("AWS_S3_REGION", "").strip() or "us-east-1"
# The name django-storages itself reads, so it has to be None, not an
# empty string, when unset: boto3 rejects "" as an endpoint.
AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL", "").strip() or None

if AWS_S3_MEDIA_BUCKET:
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": AWS_S3_MEDIA_BUCKET,
            "region_name": AWS_S3_REGION,
            "endpoint_url": AWS_S3_ENDPOINT_URL,
            "signature_version": "s3v4",
            # Upload names carry a random component already; a clash
            # gets a suffix rather than replacing someone's photograph.
            "file_overwrite": False,
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 6 * 60 * 60,
        },
    }


def media_sources(bucket, region, endpoint_url):
    """Where the media bucket's presigned image links point, as CSP
    sources: the addresses botocore writes for *bucket*.

    Through another S3-compatible service, the bucket is a path on the
    endpoint. On AWS, a bucket whose name has a dot is a path on the
    region's endpoint, since its name would break the certificate as a
    hostname; any other is a hostname of its own on the global
    endpoint. tests/test_content_security_policy.py checks these
    against the links django-storages hands out, so a botocore that
    writes them another way fails there rather than on the site.
    """
    if not bucket:
        return []
    if endpoint_url:
        parts = urlsplit(endpoint_url)
        return [f"{parts.scheme}://{parts.netloc}/{bucket}/"]
    if "." in bucket:
        host = (
            "s3.amazonaws.com"
            if region == "us-east-1"
            else f"s3.{region}.amazonaws.com"
        )
        return [f"https://{host}/{bucket}/"]
    return [f"https://{bucket}.s3.amazonaws.com"]


# The Content-Security-Policy every page is sent with, by Django's
# ContentSecurityPolicyMiddleware. It names what the pages load and
# nothing more, so that markup which reaches a page unescaped can load
# or run nothing from elsewhere.
#
# Scripts come from this site's static files; no page carries an inline
# script or an on* attribute, which the policy would refuse.
# 'unsafe-eval' is there for Alpine: its standard build compiles each
# of its attributes (x-data, x-init, @click and the rest) with the
# Function constructor, and the templates write those attributes as
# JavaScript -- object literals, arrow functions, calls with arguments
# -- which Alpine's CSP build cannot read. The cost: an Alpine
# attribute in markup that slipped past escaping would run.
# 'wasm-unsafe-eval' is there for the barcode reader, ZXing compiled to
# WebAssembly. 'unsafe-eval' allows that as well; it is named so that
# the reader keeps working if 'unsafe-eval' goes.
#
# Styles come from the stylesheets. An inline <style> element needs the
# response's nonce, which the site password gate page and Django's
# CSRF failure page take; NONCE adds it to the header only on a
# response that used it. A style="" attribute is refused, nonce or not,
# so the templates carry none. htmx would add a <style> of its own for
# .htmx-indicator; base.html turns that off.
#
# Images come from this site, which in development serves the media
# directory too, and from the media bucket's presigned links.
# 'none' for <object> and <base>, form posts only to this site, and no
# framing by any page, as X-Frame-Options: DENY says to older browsers.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.UNSAFE_EVAL, CSP.WASM_UNSAFE_EVAL],
    "style-src": [CSP.SELF, CSP.NONCE],
    "img-src": [
        CSP.SELF,
        *media_sources(
            AWS_S3_MEDIA_BUCKET, AWS_S3_REGION, AWS_S3_ENDPOINT_URL
        ),
    ],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

# Database backups, in a second bucket that the app never serves from.
# Litestream, started by entrypoint.sh, replicates the database to
# LITESTREAM_REPLICA_PATH in it; snapshot_db uploads a dated copy under
# snapshots/ and test-restores the replica. Both read the region,
# endpoint and credentials the media bucket uses.
AWS_S3_BACKUP_BUCKET = os.environ.get("AWS_S3_BACKUP_BUCKET", "").strip()
LITESTREAM_REPLICA_PATH = (
    os.environ.get("LITESTREAM_REPLICA_PATH", "").strip().strip("/")
    or "litestream/db"
)
# What entrypoint.sh does with Litestream, read the same way here.
# "replicate" restores a missing database and replicates every change;
# "restore-only" restores a missing database and serves without
# replicating, for an instance that must not write into the production
# replica, such as a restore drill; "off" does neither.
LITESTREAM_MODES = ("replicate", "restore-only", "off")
LITESTREAM_MODE = (
    os.environ.get("LITESTREAM_MODE", "").strip().lower() or "replicate"
)
if LITESTREAM_MODE not in LITESTREAM_MODES:
    raise ImproperlyConfigured(
        f"LITESTREAM_MODE is {LITESTREAM_MODE!r}; expected one of "
        + ", ".join(LITESTREAM_MODES)
    )
# A dead-man's switch: snapshot_db requests this URL after a good run
# and the URL with /fail appended after a bad one. Anyone holding it
# can send the success ping, so it is kept with the secrets.
BACKUP_PING_URL = os.environ.get("BACKUP_PING_URL", "").strip()
# snapshot_db fails, and so pings /fail, when the disk holding DATA_DIR
# has less free space than this, in megabytes. The database, the
# staged photographs and the snapshot's scratch copy all live there.
_disk_free_min = os.environ.get("DISK_FREE_MIN_MB", "").strip() or "1024"
DISK_FREE_MIN_MB = int(_disk_free_min) if _disk_free_min.isdecimal() else -1
if DISK_FREE_MIN_MB < 0:
    raise ImproperlyConfigured(
        f"DISK_FREE_MIN_MB is {_disk_free_min!r}; expected a whole "
        "number of megabytes, 0 or more"
    )

# How long a discarded scan, and a staged image nothing references,
# are kept before cleanup_staging deletes them. The scheduled sweep and
# the review queue's note beside Discard both read this, so what a
# cataloger is told is what the sweep does.
_staging_retention = (
    os.environ.get("STAGING_RETENTION_DAYS", "").strip() or "30"
)
STAGING_RETENTION_DAYS = (
    int(_staging_retention) if _staging_retention.isdecimal() else 0
)
if STAGING_RETENTION_DAYS < 1:
    raise ImproperlyConfigured(
        f"STAGING_RETENTION_DAYS is {_staging_retention!r}; expected a "
        "whole number of days, 1 or more"
    )
# The title pages that can be read in a day, across all users. The
# account has one Anthropic API key and one bill, so the cap is a single
# number shared by every user rather than a per-user allowance. The
# default is high enough that a normal cataloging session never comes
# near it, and low enough that a retry loop left running overnight
# cannot spend without bound.
_ocr_daily_call_cap = os.environ.get("OCR_DAILY_CALL_CAP", "").strip() or "500"
OCR_DAILY_CALL_CAP = (
    int(_ocr_daily_call_cap) if _ocr_daily_call_cap.isdecimal() else 0
)
if OCR_DAILY_CALL_CAP < 1:
    raise ImproperlyConfigured(
        f"OCR_DAILY_CALL_CAP is {_ocr_daily_call_cap!r}; expected a "
        "whole number of readings, 1 or more"
    )
# The staging sweep's dead-man's switch, as BACKUP_PING_URL is the
# snapshot's. cleanup_staging requests it only after a run with
# --apply: a report changes nothing, so it says nothing about whether
# the schedule is working.
STAGING_SWEEP_PING_URL = os.environ.get("STAGING_SWEEP_PING_URL", "").strip()

# The effort the model reads a title page with: how much it thinks
# before it answers. Medium by default, which read photographs of title
# pages as well as high did, in less time. "none" sends no effort, for
# a model in CLAUDE_MODEL that takes none.
OCR_EFFORTS = ("low", "medium", "high", "xhigh", "max", "none")
OCR_EFFORT = os.environ.get("OCR_EFFORT", "").strip().lower() or "medium"
if OCR_EFFORT not in OCR_EFFORTS:
    raise ImproperlyConfigured(
        f"OCR_EFFORT is {OCR_EFFORT!r}; expected one of "
        + ", ".join(OCR_EFFORTS)
    )

TAILWIND_CLI_SRC_CSS = "assets/input.css"
TAILWIND_CLI_DIST_CSS = "css/tailwind.css"
# Pinned so every build compiles the stylesheet with the same Tailwind
# release. Left unset, django-tailwind-cli looks up the newest release
# on GitHub at build time and, when that lookup fails, falls back to an
# older default of its own, so the stylesheet could change with nothing
# changed here. Dependabot cannot raise it, since the CLI is not a
# Python dependency: raise it by hand after reading the release notes,
# and compare the stylesheet built before and after. CI caches the CLI
# under a key taken from this file.
TAILWIND_CLI_VERSION = "4.3.5"
# The server `manage.py tailwind runserver` starts beside the watcher.
# Left unset, it picks runserver_plus whenever django_extensions is
# installed, and says so in a system check on every command. runserver
# is what `just dev` starts; `just lan` runs runserver_plus itself,
# for its certificate.
TAILWIND_CLI_SERVER_COMMAND = "runserver"

AUTHENTICATION_BACKENDS = [
    # First, so a locked-out username and address are refused before
    # any password is checked.
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# Login throttling, on both the site login and the admin login. A
# lockout is keyed on the username and the client address together, so
# one person mistyping locks out that username from that address only,
# not everyone behind the same address and not the same account
# elsewhere. A successful login clears the count. `manage.py
# axes_reset` clears a lockout by hand.
AXES_FAILURE_LIMIT = 5
# templates/registration/lockout.html states this period; change both.
AXES_COOLOFF_TIME = 1  # hours
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "registration/lockout.html"
AXES_CLIENT_IP_CALLABLE = "otzar.client_ip.client_ip"
# Axes otherwise writes an AccessLog row, with address and user agent,
# for every login and never removes it, and those rows would travel
# into every backup. The lockout needs only AccessAttempt, which axes
# clears after the cool-off period.
AXES_DISABLE_ACCESS_LOG = True

# The site password gate, otzar.middleware.SitePasswordMiddleware. When
# set, every page except the health check, robots.txt and the phone
# handoff URL asks for it, the login pages included. Empty turns the
# gate off; with DEBUG false, the otzar.W001 system check says so.
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "").strip()

# The contact, usually an email address, that requests to Open Library
# give in their User-Agent, as it asks an application to. Empty leaves
# it out. See sources.openlibrary.
OPEN_LIBRARY_CONTACT = os.environ.get("OPEN_LIBRARY_CONTACT", "").strip()

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

# Django merges DEFAULT_LOGGING (django/utils/log.py) with this dict
# rather than replacing it: it runs dictConfig(DEFAULT_LOGGING), then
# dictConfig(LOGGING). DEFAULT_LOGGING defines a "django" logger with
# its own console handler (active only while DEBUG is true) and a
# mail_admins handler; both are left alone here. The application
# loggers below attach their own console handler directly instead of
# going through a shared root handler, because a root handler would
# also catch everything that already propagates there from "django",
# printing Django's own log lines a second time.
#
# disable_existing_loggers is set here (not just left at DEFAULT_LOGGING's
# False) because dictConfig defaults it to True on every call, including
# this one -- without an explicit False, any logger already created
# before this dict is applied and not named in "loggers" below,
# including "django" and "django.server", would be disabled.
_APP_LOG_LEVEL = "DEBUG" if DEBUG else "INFO"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "console": {
            "format": "{asctime} {levelname} {name} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "console",
        },
    },
    "loggers": {
        # catalog, ingest and sources cover every application module by
        # prefix -- a logger named "sources.marc" is a child of
        # "sources" and inherits this level and handler unless it sets
        # its own. propagate is False so a record reaching this
        # handler does not also climb to root and print twice.
        "catalog": {
            "handlers": ["console"],
            "level": _APP_LOG_LEVEL,
            "propagate": False,
        },
        "ingest": {
            "handlers": ["console"],
            "level": _APP_LOG_LEVEL,
            "propagate": False,
        },
        "sources": {
            "handlers": ["console"],
            "level": _APP_LOG_LEVEL,
            "propagate": False,
        },
        # Django's own "django" logger has a console handler in
        # DEFAULT_LOGGING, but it carries require_debug_true, so with
        # DEBUG false a request traceback goes only to mail_admins,
        # which is not configured. Naming "django" here replaces that
        # configuration, so tracebacks reach stdout in production.
        # "django.request" is where unhandled exceptions are logged;
        # it propagates to "django" and needs no handler of its own.
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        # httpx logs one line per request at INFO and its own request
        # internals at DEBUG; the SRU cascade makes several calls per
        # lookup, so this stays at WARNING regardless of DEBUG.
        # httpcore is the transport httpx logs through underneath it.
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
    },
}

# `just lan` restarts when a Python file changes anywhere under the
# project. tmp/ can hold whole copies of the repository, and a change to
# one of those would cut off whatever the server is answering. A * in
# these patterns stops at a slash, so there is one for each depth.
RUNSERVER_PLUS_EXCLUDE_PATTERNS = [
    str(BASE_DIR / "tmp") + "/*" * depth for depth in range(1, 16)
]

# Production sits behind a reverse proxy that terminates TLS, so Django
# sees plain HTTP. These apply whenever DEBUG is false; local
# development keeps plain-http cookies and no HSTS.
if not DEBUG:
    # Trust the proxy's X-Forwarded-Proto. This is safe only because
    # gunicorn is reachable from nothing but the proxy: the container
    # publishes its port on the host's loopback interface. On a host
    # where gunicorn answers directly, a client could send this header
    # itself and be treated as having arrived over https.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # A year, the period expected of a site that serves only https. A
    # browser that has seen the header uses only https for this host
    # for that long: a certificate that stops working makes the site
    # unreachable there until it is fixed, with no plain-http fallback.
    # Caddy sends the header with this value on every response, its own
    # error and maintenance pages included, in place of Django's: see
    # deploy/Caddyfile.
    SECURE_HSTS_SECONDS = 365 * 24 * 60 * 60
    # Caddy redirects http to https before a request reaches Django,
    # so SECURE_SSL_REDIRECT stays off and check --deploy's W008 is
    # expected. So are W005 and W021: HSTS covers this host only, not
    # its subdomains, and the site is not submitted for preloading.
