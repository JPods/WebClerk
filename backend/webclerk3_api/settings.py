import os
import sys
from pathlib import Path
from decouple import config
import sentry_sdk
from sentry_sdk.integrations.django import DjangoIntegration

import common.decimals  # noqa: F401  sets the one rounding rule (half-up) for the process — readme 111
from common import portal_address, signing_key
from common.this_database import connection_age, redis_name, refuse_borrowed_folders

BASE_DIR = Path(__file__).resolve().parent.parent

# Detected by pytest being loaded: PYTEST_CURRENT_TEST is set per test, after this file is read,
# so it cannot tell here.
TESTING = 'pytest' in sys.modules
DATABASE_NAME = config('LOCAL_DATABASE_NAME', default='commerce_expert')
# A copy run with the original's .env names its own folders or does not start. A test run has its
# own database and work folder already (below).
if not TESTING:
    refuse_borrowed_folders(BASE_DIR / '.env', DATABASE_NAME, os.environ)

# User data lives outside the repo — uploads, media, backups (logs, bundles: WORK_DIR).
# Code is code, data is data. A git clean never touches user files.
# Override with DATA_DIR in .env for server deployments.
DATA_DIR = Path(config('DATA_DIR', default=str(BASE_DIR.parent.parent / 'data')))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Work folders (Bill, 2026-09-27): one owner-only sibling of the data folder for everything that is
# not the company's irreplaceable data — bundles, logs, digests, cache, scripts, certs. Code asks
# common.work_folders.work_folder(name); the folders and their keep/backup rules are its manifest.
WORK_DIR = Path(config('WORK_DIR', default=str(DATA_DIR.parent / 'work')))

# A test run never writes the server's work folder (lead, 2026-11-26): pytest wrote the shared
# logs/webclerk3.log, balance-events.jsonl, logs/hooks/ and bundles/, so a test run read as live
# errors to anyone watching the server. It gets its own folder beside the server's, named for its
# private test database.
TEST_DB_NAME = os.environ.get('WC_TEST_DB_NAME', 'test_commerce_expert_new')
if TESTING:
    WORK_DIR = WORK_DIR.parent / 'work-test' / TEST_DB_NAME
# Every log path is built from this one folder.
LOG_DIR = WORK_DIR / 'logs'

# The two folders outside the backend that code reads. Every reader uses these names;
# nothing else may spell a path to them (tests/test_locations.py holds that).
# FRONTEND_DIR: the React app, beside the backend in the same repository.
# DOCS_DIR: the published readmes (the webclerk-site repository's docs/). An instance
# without them sets DOCS_DIR= and the document index holds code only.
FRONTEND_DIR = Path(config('FRONTEND_DIR', default=str(BASE_DIR.parent / 'frontend')))
_docs_dir = config('DOCS_DIR', default=str(BASE_DIR.parent.parent.parent / 'sites' / 'webclerk-site' / 'docs'))
DOCS_DIR = Path(_docs_dir) if _docs_dir else None

# The virus scanner's socket (ClamAV's clamd). Uploads other than images wait in
# quarantine until a scan can run (apps/docs/services/document_sanitizer.py).
CLAMD_SOCKET = config('CLAMD_SOCKET', default='/tmp/clamd.sock')
LOG_DIR.mkdir(parents=True, exist_ok=True)
os.chmod(WORK_DIR, 0o700)

# No default, in any mode: whoever knows this key can sign in as anyone (common/signing_key.py;
# K1-01, 2026-12-25). A test run in a checkout with no .env makes a random one for itself.
SECRET_KEY = config('SECRET_KEY', default='')
if TESTING and not SECRET_KEY:
    SECRET_KEY = signing_key.new_key()
signing_key.checked(SECRET_KEY)
# What encrypts the keys kept on Connections (apps/sync/services/connection_keys.py). Not SECRET_KEY: that one
# may be changed, and changing this one without the earlier key loses every key a company entered.
# CONNECTION_KEYS_PREVIOUS: earlier ones, comma-separated, until manage.py connection_keys rotate has run.
CONNECTION_KEYS_KEY = config('CONNECTION_KEYS_KEY', default='')
CONNECTION_KEYS_PREVIOUS = config('CONNECTION_KEYS_PREVIOUS', default='')
if TESTING and not CONNECTION_KEYS_KEY:       # a test run makes one for itself, as above
    from cryptography.fernet import Fernet
    CONNECTION_KEYS_KEY = Fernet.generate_key().decode()
DEBUG = config('DEBUG', default=False, cast=bool)

# DEBUG guard by setting, not hostname (security audit M2, Bill 2026-11-29): DEBUG=True starts
# only where DATA_SET_KIND says the data is not live (dev, demo, training). A hostname list missed
# any production machine not named like one. DATA_SET_KIND defaults to live, so a server that
# names nothing never runs DEBUG (security policy §3: "make the backdoor impossible, not just
# unlikely").
DEBUG_DATA_SET_KINDS = ('dev', 'demo', 'training')
if DEBUG and config('DATA_SET_KIND', default='live').strip().lower() not in DEBUG_DATA_SET_KINDS:
    raise RuntimeError(
        'DEBUG=True with DATA_SET_KIND=live (or unset) — refusing to start. DEBUG is for dev, demo '
        'and training data only: set DEBUG=False, or DATA_SET_KIND to what this data really is.'
    )

# How many proxies of ours stand between a visitor and gunicorn (S1-002). 1: the shipped nginx
# file, which reports the address it saw in X-Forwarded-For. 0: gunicorn or runserver is reached
# directly; the header is ignored. Every rate limit, ban and log line reads the visitor's address
# by this (common/client_address.py). Required: there is no default that would trust a header
# nobody of ours set, and the server does not start without it (common/trusted_proxy.py). A test
# run is no server; it uses 1 unless the environment says otherwise.
from common.trusted_proxy import hops_from as _hops_from  # noqa: E402
TRUSTED_PROXY_HOPS = _hops_from(config('TRUSTED_PROXY_HOPS', default='1' if TESTING else ''))

# The address people open this WebClerk at, said once (common/portal_address.py): the host answered here,
# the origin a browser may write from, and where an invitation or a private link points. Outside DEBUG it is
# required and https. Behind a proxy it is required under DEBUG too: people reach that server by a public
# name, and one that took itself for localhost answered 400 to each of them (review of fix/install-outsider,
# B1). No name is built in and there is no wildcard. SESSION_COOKIE_DOMAIN and CSRF_COOKIE_DOMAIN stay unset: a cookie goes back to this host only.
PORTAL_URL = portal_address.origin_of(
    config('PORTAL_URL', default='') or (
        portal_address.ON_THIS_COMPUTER if TESTING or (DEBUG and TRUSTED_PROXY_HOPS == 0) else ''),
    https_only=not (DEBUG or TESTING))

# This machine's own names stay: a health check, and Django admin through an SSH tunnel.
ALLOWED_HOSTS = ['localhost', '127.0.0.1', portal_address.host_of(PORTAL_URL)]

# The development server's ports (npm run dev), another origin than runserver's. Only under DEBUG.
_DEV_ORIGINS = [
    'http://localhost:5173',
    'http://localhost:5174',
    'http://localhost:5175',
    'http://localhost:5176',
    'http://localhost:5177',
    'http://127.0.0.1:5173',
    'http://127.0.0.1:5177',
] if DEBUG else []
CORS_ALLOWED_ORIGINS = [PORTAL_URL, *_DEV_ORIGINS]
CORS_ALLOW_CREDENTIALS = True
CORS_EXPOSE_HEADERS = ('X-WC-Email-Not-Sent',)      # common/middleware/actor.py
CSRF_TRUSTED_ORIGINS = [PORTAL_URL, *_DEV_ORIGINS]

INSTALLED_APPS = [
    'apps.accounts',
    'apps.ai_assistant',
    'apps.communications',
    'apps.conversion',
    'apps.core',
    'apps.docs',
    'apps.orgs',
    'apps.products',
    # 'apps.scheduler',  # TODO: Create scheduler app
    'apps.support',
    'apps.sync',
    'apps.transactions',
    'apps.webserving',
    'common.CommonConfig',
    'corsheaders',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
    'django_celery_beat',
    'django_json_widget',
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',   # logout revokes refresh tokens (audit M11)
    # 'rest_framework_simplejwt.token_blacklist',  # Removed — we don't blacklist tokens (see cookie_token_refresh.py)
    'django_filters',
    # 'explorer',  # TODO: install in lib/python3.13 env
]

# NOTE: do not set MIGRATION_MODULES to None for auth/contenttypes/admin/sessions.
# It was done here under test to skip contrib migrations for speed, and it made
# the test suite unrunnable: `MIGRATION_MODULES = {'auth': None}` tells Django
# the auth app has no migrations at all, while core/0002_initial depends on
# ('auth', '0012_alter_user_first_name_max_length') because Contact carries the
# M2M to auth.group. Building the graph then failed with
#   NodeNotFoundError: core.0002_initial dependencies reference nonexistent
#   parent node ('auth', '0012_alter_user_first_name_max_length')
# before a single test ran. Those dependencies are real; the contrib migrations
# have to run. A slower test database beats a suite nobody can execute.

MIDDLEWARE = [
    'common.middleware.DoorListMiddleware',                     # a path that is not a named door gets an empty 404
    'common.middleware.ContentPolicyMiddleware',                # Content-Security-Policy on every answer
    "apps.core.utils.middleware.JSONOnlyMiddleware",
    'corsheaders.middleware.CorsMiddleware',
    'common.middleware.EnsureRenderedMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',  # keep this before any auth-dependent logic
    'common.middleware.ActorMiddleware',                         # request.actor, lazy: built after DRF auth
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',   # sends X_FRAME_OPTIONS (audit M6)
    'common.middleware.WriteGateMiddleware',
    'common.middleware.SecretGuardMiddleware',                  # refuse passwords typed into shared records
    'common.middleware.AthenaValidationMiddleware',
    'common.middleware.RequestLogMiddleware',
    'common.middleware.SecurityAlertMiddleware',                  # auth failures, empty results, unsigned saves
    'common.middleware.ExceptionAsJsonMiddleware',
    'common.middleware.AutoEnvelopeMiddleware',
    # Add after DRF/Django exception handling so it can see 404 responses
]


ROOT_URLCONF = 'webclerk3_api.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]


WSGI_APPLICATION = 'webclerk3_api.wsgi.application'

# Database selection
# Previous logic defaulted to in-memory SQLite which caused missing tables in dev.
# New logic: default to Postgres; only use in-memory SQLite during pytest (PYTEST_CURRENT_TEST) or when USE_SQLITE_TEST=1 explicitly.
_force_pg = os.environ.get('PYTEST_FORCE_DB') == '1'
_explicit_sqlite = os.environ.get('USE_SQLITE_TEST') == '1'
_running_pytest = bool(os.environ.get('PYTEST_CURRENT_TEST'))

# One database, local. The remote, write-through and local-sync modes were deleted 2026-11-02
# (Bill: "junk from when we cared nothing about data integrity" — they overwrote records
# silently, matched by id across databases). A second copy exchanges records by Bundle and
# resolves disputes by hand (readme 103).
_local_db_cfg = {
    'ENGINE': 'django.db.backends.postgresql',
    'NAME': DATABASE_NAME,
    'USER': config('LOCAL_DATABASE_USER', default='williamjames'),
    'PASSWORD': config('LOCAL_DATABASE_PASS', default=''),
    'HOST': config('LOCAL_DATABASE_HOST', default='localhost'),
    'PORT': config('LOCAL_DATABASE_PORT', default='5432'),
    'ATOMIC_REQUESTS': False,
    'CONN_MAX_AGE': connection_age(sys.argv),
    'CONN_HEALTH_CHECKS': True,
}


if _force_pg or (not _explicit_sqlite and not _running_pytest and not _force_pg):
    DATABASES = {
        'default': _local_db_cfg,
    }
    print(f'\n[webClerk3] Data Set: {config("DATA_SET_KIND", default="live")} - {config("DATA_SET_NAME", default="Unknown")}', file=sys.stderr)
    print(f'[webClerk3] Database: LOCAL @ {DATABASES["default"]["HOST"]}:{DATABASES["default"]["PORT"]}/{DATABASES["default"]["NAME"]}\n', file=sys.stderr)
else:
    # Fast in-memory database for tests
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': ':memory:',
            'ATOMIC_REQUESTS': False,
        }
    }

# Warn if running development server with in-memory DB (data will vanish per process)
if DATABASES['default']['ENGINE'].endswith('sqlite3') and DATABASES['default']['NAME'] == ':memory:' and 'runserver' in ' '.join(sys.argv):
    print('[WARNING] runserver using in-memory SQLite (:memory:). Data will not persist. Set USE_SQLITE_TEST=0 or PYTEST_FORCE_DB=1 for Postgres.')

# ── WebServing database (separate from commerce_expert) ──────────────
# Business directory + inventory router. Own database, own models.
# No BaseModel, no pending records, no WC3 dependencies.
if DATABASES['default']['ENGINE'].endswith('postgresql'):
    DATABASES['webserving'] = {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': config('WEBSERVING_DATABASE_NAME', default='commerce_webserving'),
        'USER': DATABASES['default'].get('USER', 'williamjames'),
        'PASSWORD': DATABASES['default'].get('PASSWORD', ''),
        'HOST': DATABASES['default'].get('HOST', 'localhost'),
        'PORT': DATABASES['default'].get('PORT', '5432'),
        'ATOMIC_REQUESTS': False,
        'CONN_MAX_AGE': connection_age(sys.argv),
    }

# ── Alice's conversion database (separate from commerce_expert) ─────
# All data conversion noise stays here. WC3 only sees clean bundles.
if DATABASES['default']['ENGINE'].endswith('postgresql'):
    DATABASES['alice_conversion'] = {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'alice_conversion',
        'USER': DATABASES['default'].get('USER', 'williamjames'),
        'PASSWORD': DATABASES['default'].get('PASSWORD', ''),
        'HOST': DATABASES['default'].get('HOST', 'localhost'),
        'PORT': DATABASES['default'].get('PORT', '5432'),
        'ATOMIC_REQUESTS': False,
    }

DATABASE_ROUTERS = [
    'apps.webserving.db_router.WebServingRouter',
    'apps.conversion.db_router.ConversionRouter',
]


# ── Identity: DATA_SET_KIND & IDA_PREFIX ────────────────────────────
# DATA_SET_KIND says what this data is: live | demo | training | dev. Default live — the safe
# case: only demo/training/dev data may have its journal repaired (cash_door) or run dev
# tools (Bill, 2026-09-26: one setting; it replaced DATA_SET_ID, which install.sh set to DEV
# on every install). Which instance this is: WC_INSTANCE_UUID.
# IDA_PREFIX is the born-on prefix stamped into every record's ida field (common/ida.py).
DATA_SET_KIND = config('DATA_SET_KIND', default='live').strip().lower()
IDA_PREFIX = config('IDA_PREFIX', default='')
WC_INSTANCE_UUID = config('WC_INSTANCE_UUID', default='')
if TESTING and not WC_INSTANCE_UUID:      # a checkout with no .env: a test database has an identity too
    WC_INSTANCE_UUID = '00000000-0000-4000-8000-000000000000'
# What the server needs before it can trust its own database (common/instance_env.py).
# WC_HQ support link — works when the database is damaged.
WCHQ_URL = config('WCHQ_URL', default='https://webclerk.com')
WCHQ_API_KEY = config('WCHQ_API_KEY', default='')
# The WC_HQ security advisory (apps/core/services/security_advisory.py). An instance checks HQ's
# advisory once WCHQ_ADVISORY_PUBLIC_KEY is set. Only WC_HQ sets WCHQ_ADVISORY_FILE: the signed
# envelope it serves at /wcapi/get/bundle_security_advisory.json. Both empty: nothing is asked, nothing is served.
WCHQ_ADVISORY_PUBLIC_KEY = config('WCHQ_ADVISORY_PUBLIC_KEY', default='')
WCHQ_ADVISORY_FILE = config('WCHQ_ADVISORY_FILE', default='')
# Every instance has three agent logins (role 'agent'); manage.py sync_agent_logins applies them.
# Athena (security) is mute toward WC_HQ unless there is an attack or an active
# wchq-conn-upstream Connection (apps/sync/services/connections.wchq_speak).
ALICE_WC_EMAIL = config('ALICE_WC_EMAIL', default='')
ALICE_WC_PASSWORD = config('ALICE_WC_PASSWORD', default='')
ANDI_WC_EMAIL = config('ANDI_WC_EMAIL', default='')
ANDI_WC_PASSWORD = config('ANDI_WC_PASSWORD', default='')
ATHENA_WC_EMAIL = config('ATHENA_WC_EMAIL', default='')
ATHENA_WC_PASSWORD = config('ATHENA_WC_PASSWORD', default='')


AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

REST_FRAMEWORK = {
    "NUM_PROXIES": TRUSTED_PROXY_HOPS,
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "DEFAULT_PARSER_CLASSES": ("rest_framework.parsers.JSONParser",),
    # One way to sign in to the API: the sign-in token (Bill, 2026-12-25, Q563; S1-001). A Django
    # session never authenticates an API route; the Django admin, when switched on
    # (ADMIN_ENABLED), keeps its own session for /admin/ only.
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "apps.core.auth.RoleValidatingJWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.AnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "user": "1000/minute",
        "anon": "60/minute",
        "token_refresh": "30/minute",  # sign-in renewal, per address: an office shares one (Bill, 2026-12-18, Q360)
        "auth": "10/minute",         # auth endpoints — tighter limit for brute force prevention
        "cash": "10/minute",
        "webhook": "30/minute",
        "tx_line": "60/minute",
        "preview": "600/minute",    # commands that write nothing: totals, journal_preview
        "reveal_key": "10/minute",   # a Connection's key shown to a superuser, per login
        "shared_link": "30/minute",  # private document links: page and opening, per IP
        "inquiry": "5/hour",         # public inquiry: emails sent, per IP
        "inquiry_form": "30/hour",   # public inquiry: link check + submit, per IP
        "registration": "10/hour",   # WCHQ: installation registration + subscribe, per IP
        # Plain views (common/rate_limit.py), per IP: an office shares one address.
        "public_file": "300/minute",   # a logo, a tool's page
        "public_status": "60/minute",  # _settings_health
        "public_bundle": "20/minute",  # init-bundle and the named ones: megabytes, packed at each request on WCHQ
        "instance": "60/minute",       # another installation's submissions, before its credential is looked at
    },
}
# webClerk3/readmes/topics/architecture/django-improvements.md
from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    # 24 hours, not 7 days (Bill, 2026-11-29). Each refresh mints a new one, so a device in use
    # stays signed in; a device left alone for a day is signed out. Logout cancels every device.
    'REFRESH_TOKEN_LIFETIME': timedelta(hours=24),
    # Rotation stays manual (CookieTokenRefreshView mints a new refresh each time) and the old one
    # is NOT blacklisted on refresh: two tabs share one cookie and refresh at once, and the
    # second would be refused (the race that removed the blacklist before). Revocation is at
    # logout, and when another changes the login's address or password (core/services/sessions.py):
    # the user's outstanding refresh tokens are blacklisted, every refresh checks the blacklist,
    # and an access token made before that is refused (security audit M11, 2026-11-29).
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    'AUTH_HEADER_TYPES': ('Bearer',),
}


# Email configuration. Every email goes through common/outbound_mail.py, which on demo data sends
# only to the tester's own address. This backend refuses any other message, so .env cannot name
# another one. Under pytest, pytest-django puts Django's in-memory backend in its place.
EMAIL_BACKEND = 'common.mail_backend.ConnectionEmailBackend'

# Host, port and login: the active Connection with channel 'smtp' (common/mail_backend.py).
EMAIL_USE_TLS = True
EMAIL_USE_SSL = False
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default='noreply@example.com')
EMAIL_TIMEOUT = 15  # seconds — a stalled SMTP server must not hang a request

# Public inquiry (apps/core/views/inquiry_view.py). The only places an emailed inquiry link
# may point, and the only other origins allowed to call /wcapi/_inquiry/*. A relative
# form_url is on this server (webclerk.com). These stay in code: they are the security
# boundary. Who answers and what the form asks are data — each site's Report
# (category='form', config.inquiry.site=<key>), edited in WebClerk.
INQUIRY_SITES = {
    'market-hub': {'name': 'WebClerk', 'form_url': '/tfm/inquiry.html', 'origins': []},
    # jpods.com serves a fixed file list (.htaccess); the form page lives on the library site.
    'jpods': {'name': 'JPods', 'form_url': 'https://library.jpods.com/register.html',
              'origins': ['https://jpods.com', 'https://www.jpods.com', 'https://library.jpods.com']},
}

# Email Notification Settings
COMPANY_NAME = config('COMPANY_NAME', default='WebClerk3')

# Whether documents email by themselves is the company's own setting, not .env:
# transactions/services/notify_email.py automatic_email_on.

# Additional recipient emails for notifications (comma-separated)
EMAIL_ADDITIONAL_RECIPIENTS = config('EMAIL_ADDITIONAL_RECIPIENTS', default='')

# BCC all transaction emails to admin
EMAIL_BCC_ADMIN = config('EMAIL_BCC_ADMIN', default=False, cast=bool)
EMAIL_ADMIN_RECIPIENT = config('EMAIL_ADMIN_RECIPIENT', default='')


LANGUAGE_CODE = 'en-us'
TIME_ZONE = config('TIME_ZONE', default='UTC')
USE_I18N = True
USE_TZ = config('USE_TZ', default=True, cast=bool)

STATIC_URL = 'static/'

STATIC_ROOT = BASE_DIR / 'staticfiles'

# Additional directories for static files (beyond app static folders)
STATICFILES_DIRS = [
    BASE_DIR / 'static',  # Includes /static/images/ for uploaded content
]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTH_USER_MODEL = 'core.Contact'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            '()': 'common.known_secrets.Formatter',      # no key this server has opened is written
            'fmt': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': str(LOG_DIR / 'webclerk3.log'),
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console', 'file'],
        'level': 'DEBUG',
    },
    'loggers': {
        # These write the address of every call, and an address can hold a key.
        'urllib3': {'level': 'WARNING'},
        'httpx': {'level': 'WARNING'},
        'httpcore': {'level': 'WARNING'},
        'core.views': {
            'handlers': ['console', 'file'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'request': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'console': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'security': {
            'handlers': ['console', 'file'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
}

# JSON-by-default configuration: treat all paths as API (JSON) unless explicitly allowed as HTML.
# You can extend these in environment-specific settings or override in local settings.
API_JSON_DEFAULT = True
HTML_EXEMPT_PATH_PREFIXES = (
    '/admin/', '/static/', '/media/',
)
# Read-only demo mode — blocks ALL writes, disables admin
READ_ONLY_MODE = config('READ_ONLY_MODE', default=False, cast=bool)
# Django admin is a door set of its own (455 of 621 routes on 2026-12-02). Its routes exist only
# when the owner switches them on in .env (Bill, 2026-12-02: off unless switched on).
ADMIN_ENABLED = config('ADMIN_ENABLED', default=False, cast=bool) and not READ_ONLY_MODE

# Check balance after every cash and inventory Pending and append the result to
# logs/balance-events.jsonl (apps/core/services/balance_checker.py). On while testing.
BALANCE_EVENT_LOG = config('BALANCE_EVENT_LOG', default=DEBUG, cast=bool)
BALANCE_EVENT_LOG_PATH = LOG_DIR / 'balance-events.jsonl'

WRITE_GATE_ENABLED = True
WRITE_GATE_EXACT_PATHS = (
    '/wcapi/save', '/wcapi/save/',
    '/wcapi/query', '/wcapi/query/',
    '/wcapi/delete', '/wcapi/delete/',
)
WRITE_GATE_PREFIXES = (
    '/wcapi/',
    '/api/auth/', '/api/token/', '/wcapi/login/', '/wcapi/signup/',
    '/admin/', '/admin-django/',
)
WRITE_GATE_ALLOWED_REGEX = (
    r'^/[a-z0-9_]+/\d+/?$',    # /<model>/<id>  (POST update, DELETE single)
    r'^/[a-z0-9_]+/?$',        # /<model>       (DELETE batch by body)
)

# WCAPI blessed models (present in your project)
WCAPI_BLESSED_MODELS = {
    # Core models
    "contact": "core.Contact",
    "action": "core.Action",
    "lesson": "core.Lesson",
    "log": "core.Log",
    "pending": "core.Pending",
    "report": "core.Report",
    "setting": "core.Setting",
    "template": "core.Template",

    # Accounts models
    "audit": "accounts.Audit",
    "currency": "accounts.Currency",
    "exchange_rate": "accounts.ExchangeRate",
    "exchange_transaction": "accounts.ExchangeTransaction",
    "gl_account": "accounts.GlAccount",
    "gl_journal": "accounts.GlJournal",
    "ledger": "accounts.Ledger",
    "tax_jurisdiction": "accounts.TaxJurisdiction",
    "term": "accounts.Term",

    # Communications models
    "domain": "communications.Domain",
    "email": "communications.Email",
    "address": "communications.Address",
    "phone": "communications.Phone",
    "touch": "communications.Touch",

    # Docs models
    "document": "docs.Document",
    "linkage": "docs.Linkage",
    "linkage_index": "docs.LinkageIndex",
    "question_answer": "docs.QuestionAnswer",
    "tag": "docs.Tag",

    # Products models
    "bill_of_material": "products.BillOfMaterial",
    "catalog": "products.Catalog",
    "inventory_layer": "products.InventoryLayer",
    "item": "products.Item",
    "item_xref": "products.ItemXRef",
    "metrics": "products.InventoryMetricsSnapshot",
    "processor_runs": "products.InventoryAdjustmentProcessorRun",
    "serial": "products.Serial",
    "specification": "products.Specification",
    "usage": "products.ItemUsage",
    "variant": "products.Variant",
    "warehouse": "products.Warehouse",

    # Support models
    "campaign": "support.Campaign",

    # Sync models
    "bundle": "sync.Bundle",
    "connection": "sync.Connection",

    # Orgs models
    "org": "orgs.OrgBase",
    "customer": "orgs.Customer",
    "vendor": "orgs.Vendor",
    "rep": "orgs.Rep",
    "employee": "orgs.Employee",
    "manufacturer": "orgs.Manufacturer",
    "other_org": "orgs.Other",

    # Transaction models
    "cash": "transactions.Cash",
    "cash_entry": "transactions.Cash",    # alias
    "transaction": "transactions.Order",
    "order": "transactions.Order",
    "order_line": "transactions.OrderLine",
    "invoice": "transactions.Invoice",
    "invoice_line": "transactions.InvoiceLine",
    "purchase": "transactions.Purchase",
    "purchase_line": "transactions.PurchaseLine",
    "purchase_receipt": "transactions.PurchaseReceipt",
    "work_order": "transactions.WorkOrder",
    "work_order_line": "transactions.WorkOrderLine",
    "quote": "transactions.Quote",
    "quote_line": "transactions.QuoteLine",
    "requisition": "transactions.Requisition",
    "requisition_line": "transactions.RequisitionLine",
    "project": "transactions.Project",
    "time_entry": "transactions.TimeEntry",
    "time_sheet": "transactions.TimeSheet",
    "package": "transactions.Package",
    "project_links": "transactions.ProjectLinks",
}

# Helper to enable policies only during tests or per-env

# Add this at the bottom
INTERNAL_IPS = [
    '127.0.0.1',
    'localhost',
]

SENTRY_DSN = config('SENTRY_DSN', default='')

if isinstance(SENTRY_DSN, str) and SENTRY_DSN:
    from common import error_reports
    sentry_sdk.init(dsn=SENTRY_DSN, integrations=[DjangoIntegration()], **error_reports.options())

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(DATA_DIR, 'media')

SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_SSL_REDIRECT = not DEBUG
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
# Asked over plain HTTP by programs on this machine (Andi's readings, a health probe). From outside,
# the shipped nginx file answers every plain request with a redirect before it reaches here.
SECURE_REDIRECT_EXEMPT = [r'^wcapi/ai/device-status/$', r'^wcapi/health/$', r'^wcapi/_settings_health/$']
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# SAMEORIGIN, not DENY (security audit M6, 2026-11-29): the app frames its own pages — the admin
# dashboard frames admin changelists, the report parade frames a preview page it fetched itself, and the
# parade form and list tools frame the app's routes. Other sites still may not frame it. The
# setting sent nothing until XFrameOptionsMiddleware was added to MIDDLEWARE.
X_FRAME_OPTIONS = 'SAMEORIGIN'

LANGUAGES = [
    ('en', 'English'),
    # ('es', 'Spanish'),
    # Add more as needed
]

# --- WCAPI config ---
WCAPI_OPEN_READ = os.getenv('WCAPI_OPEN_READ', '0') == '1'
WCAPI_OPT_IN_ONLY = True           # prod: only models explicitly enabled

def _env_list(name: str):
    raw = os.getenv(name, '')
    items = [s.strip() for s in raw.split(',') if s.strip()]
    return tuple(items) if items else None

#QQQ whitelist apps in production; 
# None means all apps allowed (if opt-in disabled)
WCAPI_WHITELIST_APPS = _env_list('WCAPI_WHITELIST_APPS')  # e.g., "transactions,accounts"
WCAPI_ENFORCE_WRITES = True        # all writes via wcapi/save in views/tests/clients

# --- Test Environment Overrides ---
# ── SQL Explorer (QueryEditor for power users) ──────────────────────────────
# TODO: install django-sql-explorer in lib/python3.13 env, then uncomment
# EXPLORER_CONNECTIONS = {'default': 'default'}
# EXPLORER_DEFAULT_CONNECTION = 'default'
# EXPLORER_PERMISSION_VIEW = lambda r: r.user.is_staff
# EXPLORER_PERMISSION_CHANGE = lambda r: r.user.is_superuser
# EXPLORER_SCHEMA_EXCLUDE_TABLE_PREFIXES = ['django_', 'auth_', 'pg_']
# EXPLORER_RECENT_QUERY_COUNT = 20
# EXPLORER_SQL_BLACKLIST = ['DROP', 'ALTER', 'TRUNCATE', 'CREATE', 'GRANT', 'REVOKE']

import os as _os  # local alias to avoid shadowing
if _os.environ.get('PYTEST_CURRENT_TEST'):
    # Relax wcapi gating in tests so any model can be fetched via /<model>/ routes
    WCAPI_OPT_IN_ONLY = False
    # Leave WCAPI_WHITELIST_APPS as-is (from env) instead of redundantly setting None
    # WCAPI_WHITELIST_APPS = None

# Disable test DB serialization to avoid querying unmanaged/legacy tables
try:
    DATABASES["default"].setdefault("TEST", {})
    DATABASES["default"]["TEST"]["SERIALIZE"] = False
    # WC_TEST_DB_NAME lets parallel worktrees run tests without sharing one test DB.
    DATABASES["default"]["TEST"]["NAME"] = TEST_DB_NAME
    # Every other alias (webserving, conversion) gets its own name from the same var,
    # otherwise parallel runs still collide on e.g. test_commerce_webserving.
    if _os.environ.get('WC_TEST_DB_NAME'):
        for _alias, _db in DATABASES.items():
            if _alias != 'default':
                _db.setdefault("TEST", {})["NAME"] = f"{_os.environ['WC_TEST_DB_NAME']}_{_alias}"
except Exception:
    pass

# Cash Processing Settings
CASH_CURRENCY = config('CASH_CURRENCY', default='USD')
CASH_SUCCESS_URL = config('CASH_SUCCESS_URL', default='http://localhost:5173/cash/success')
CASH_CANCEL_URL = config('CASH_CANCEL_URL', default='http://localhost:5173/cash/cancel')
CASH_WEBHOOK_URL = config('CASH_WEBHOOK_URL', default='http://localhost:8000/api/cash/webhook/')

# =============================================================================
# Celery Configuration  (Redis broker)
# =============================================================================
# One Redis may serve several databases and other programs, so every key in it carries this
# database's name (common/this_database.py): the queue, a worker's control channel, results, the
# cache and the request counter (core/services/load.py). A copy's tasks are never run by the live
# worker, nor the live ones by a copy's. A test run uses no Redis at all.
REDIS_NAME = redis_name(WC_INSTANCE_UUID, DATABASE_NAME)
CELERY_BROKER_URL = 'memory://' if TESTING else config('CELERY_BROKER_URL', default='redis://localhost:6379/0')
CELERY_TASK_DEFAULT_QUEUE = REDIS_NAME
CELERY_BROKER_TRANSPORT_OPTIONS = {'global_keyprefix': f'{REDIS_NAME}:'}
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {'global_keyprefix': f'{REDIS_NAME}:'}

# Shared cache — counters that must hold across gunicorn workers and restarts (e.g. the
# public inquiry limits). CACHE_URL=redis://127.0.0.1:6379/2 in .env; unset = per-process memory.
_CACHE_URL = '' if TESTING else config('CACHE_URL', default='')
CACHES = {'default': ({'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': _CACHE_URL,
                       'KEY_PREFIX': REDIS_NAME}
                      if _CACHE_URL.startswith('redis') else
                      {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'})}
CELERY_RESULT_BACKEND = ('cache+memory://' if TESTING
                         else config('CELERY_RESULT_BACKEND', default='redis://localhost:6379/0'))

CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TIMEZONE = 'UTC'
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60          # 30 minutes hard limit
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60     # 25 minutes soft limit

# Beat schedule — periodic background tasks
from celery.schedules import crontab  # noqa: E402

CELERY_BEAT_SCHEDULE = {
    # ── Pendings with a handler (apps.sync pending_processor): log entries whose first write
    #    failed, bundles out. Hourly.
    'process-pending': {
        'task': 'apps.sync.tasks.process_pending',
        'schedule': 3600,
    },
    # ── Inventory pending drain (adaptive, self-re-scheduling) ──────
    # Runs every 30 s; the task adjusts its own delay based on workload.
    'inventory-pending-drain': {
        'task': 'apps.products.tasks.process_pending_inventory_adaptive_task',
        'schedule': 30.0,                       # seconds between kicks
        'kwargs': {'limit': 200},
    },

    # ── Search keywords refresh ─────────────────────────────────────
    'refresh-keywords-every-15-min': {
        'task': 'apps.support.scheduler.tasks.task_refresh_keywords',
        'schedule': crontab(minute='*/15'),
        'kwargs': {'limit': 500},
    },

    # ── Relationship counts ─────────────────────────────────────────
    'recompute-relationship-counts-hourly': {
        'task': 'apps.support.scheduler.tasks.task_recompute_relationship_counts',
        'schedule': crontab(minute=0),
        'kwargs': {'limit': 5000, 'batch_size': 500},
    },

    # ── Model defaults (daily 2 AM) ────────────────────────────────
    'ensure-model-defaults-daily': {
        'task': 'apps.support.scheduler.tasks.task_ensure_model_defaults',
        'schedule': crontab(hour=2, minute=0),
    },

    # ── Alice schema watch (daily 2:20 AM) ─────────────────────────
    'alice-schema-watch-nightly': {
        'task': 'apps.ai_assistant.tasks.alice_schema_watch_task',
        'schedule': crontab(hour=2, minute=20),
    },

    # ── Config backup (daily 1 AM, 7-day rolling) ────────────────────
    # Settings + Reports — the only two models with user-created config.
    'alice-config-backup-daily': {
        'task': 'apps.ai_assistant.tasks.config_backup_task',
        'schedule': crontab(hour=1, minute=0),
    },
    # The installation has a system administrator (company profile config.system_admin).
    'alice-system-admin-daily': {
        'task': 'apps.ai_assistant.tasks.system_admin_task',
        'schedule': crontab(hour=1, minute=10),
    },
    # Bundle imports left in defects past config.system_admin.action_delay become an Action.
    'alice-bundle-defects-daily': {
        'task': 'apps.ai_assistant.tasks.bundle_defects_task',
        'schedule': crontab(hour=1, minute=20),
    },
    # Alice Sweep (links_sync.py): copies of changed records rewritten when load is low; the
    # nightly audit of every copy, then a sweep whatever the load; records flagged 'delete'.
    'alice-links-sweep': {
        'task': 'apps.ai_assistant.tasks.links_sweep_task',
        'schedule': crontab(minute='*/10'),
    },
    'alice-links-nightly': {
        'task': 'apps.ai_assistant.tasks.links_nightly_task',
        'schedule': crontab(hour=1, minute=30),
    },
    'alice-flagged-delete-daily': {
        'task': 'apps.ai_assistant.tasks.flagged_delete_task',
        'schedule': crontab(hour=1, minute=40),
    },
    # Connections past their end date: switched off, and the owner told (Bill, 2026-12-18, Q358).
    'alice-connection-sunset-daily': {
        'task': 'apps.ai_assistant.tasks.connection_sunset_task',
        'schedule': crontab(hour=1, minute=45),
    },
    # Expired refresh tokens leave the blacklist tables (token_blacklist, audit M11).
    'flush-expired-tokens-nightly': {
        'task': 'apps.support.scheduler.tasks.task_flush_expired_tokens',
        'schedule': crontab(hour=2, minute=30),
    },
    # Athena's pass over held documents: clear or reject, as Athena (Bill, 2026-11-29).
    'athena-document-pass': {
        'task': 'apps.ai_assistant.tasks.athena_document_pass_task',
        'schedule': crontab(minute='*/15'),
    },
    # Documents waiting for Athena: one Action to the admin, counts updated daily (Bill, 2026-11-29).
    'alice-documents-waiting-review-daily': {
        'task': 'apps.ai_assistant.tasks.documents_waiting_review_task',
        'schedule': crontab(hour=2, minute=0),
    },
    # Reps are outside the report loop: one Action to the admin, once (Bill, 2026-11-29).
    'alice-reports-reps-daily': {
        'task': 'apps.ai_assistant.tasks.reports_reps_task',
        'schedule': crontab(hour=1, minute=50),
    },
    # Athena's security check, then Alice's Action to the admin when it fails (Bill, 2026-11-29).
    'athena-security-check-daily': {
        'task': 'apps.ai_assistant.tasks.security_check_task',
        'schedule': crontab(hour=2, minute=10),
    },

    # ── Data backup (daily 3 AM) ────────────────────────────────────
    'export-data-backup-daily': {
        'task': 'apps.support.scheduler.tasks.task_export_data',
        'schedule': crontab(hour=3, minute=0),
    },

    # ── Aging reconciliation (daily 2:40 AM) ─────────────────────────
    'reconcile-aging-nightly': {
        'task': 'apps.support.scheduler.tasks.task_reconcile_aging',
        'schedule': crontab(hour=2, minute=40),
        'kwargs': {'batch_size': 500},
    },

    # ── Refs↔FK mismatch audit (daily 3:40 AM) ───────────────────────
    'audit-refs-fk-nightly': {
        'task': 'apps.support.scheduler.tasks.task_audit_refs_fk',
        'schedule': crontab(hour=3, minute=40),
        'kwargs': {'batch_size': 500},
    },

    # ── Metadata temp cleanup (daily 3:20 AM) ───────────────────────
    'cleanup-metadata-temp-daily': {
        'task': 'apps.support.scheduler.tasks.task_cleanup_metadata_temp',
        'schedule': crontab(hour=3, minute=20),
        'kwargs': {'limit_per_model': 1000},
    },

    # ── Registry docs (daily 5 AM) ─────────────────────────────────
    'refresh-model-registry-docs-daily': {
        'task': 'apps.support.scheduler.tasks.task_refresh_model_registry_docs',
        'schedule': crontab(hour=5, minute=0),
    },

    # ── Stats normalization (weekly Sun 4 AM) ───────────────────────
    'recompute-basic-stats-weekly': {
        'task': 'apps.support.scheduler.tasks.task_recompute_basic_stats',
        'schedule': crontab(hour=4, minute=0, day_of_week='sunday'),
        'kwargs': {'limit': 50000, 'batch_size': 500},
    },

    # ── Athena integrity verification (every 4 hours) ─────────────
    'athena-verify-integrity': {
        'task': 'apps.support.scheduler.tasks.task_athena_verify',
        'schedule': crontab(minute=0, hour='*/4'),
    },

    # ── Alice: Health scoring (daily 2:30 AM) ──────────────────────
    'alice-health-scoring-nightly': {
        'task': 'apps.ai_assistant.tasks.health_scoring_task',
        'schedule': crontab(hour=2, minute=30),
    },

    # ── Alice: Data cleanup (daily 3:10 AM) ────────────────────────
    'alice-data-cleanup-nightly': {
        'task': 'apps.ai_assistant.tasks.data_cleanup_task',
        'schedule': crontab(hour=3, minute=10),
    },

    # ── Alice: JSON optimization (daily 3:30 AM) ──────────────────
    'alice-json-optimize-nightly': {
        'task': 'apps.ai_assistant.tasks.json_optimize_task',
        'schedule': crontab(hour=3, minute=30),
    },

    # ── Alice: Relationship scan (daily 4 AM) ─────────────────────
    'alice-relationship-scan-nightly': {
        'task': 'apps.ai_assistant.tasks.relationship_scan_task',
        'schedule': crontab(hour=4, minute=0),
    },

    # ── Alice: Schema drift (weekly Monday 4:30 AM) ───────────────
    'alice-schema-drift-weekly': {
        'task': 'apps.ai_assistant.tasks.schema_drift_task',
        'schedule': crontab(hour=4, minute=30, day_of_week='monday'),
    },

    # ── Alice: Margin tracking (weekly Monday 5:00 AM) ────────────
    'alice-margin-tracking-weekly': {
        'task': 'apps.ai_assistant.tasks.margin_tracking_task',
        'schedule': crontab(hour=5, minute=0, day_of_week='monday'),
    },

    # ── Alice: Velocity (weekly Monday 5:30 AM) ──────────────────
    'alice-velocity-weekly': {
        'task': 'apps.ai_assistant.tasks.velocity_task',
        'schedule': crontab(hour=5, minute=30, day_of_week='monday'),
    },

    # ── Alice: Layout drift (weekly Monday 6:00 AM) ──────────────
    'alice-layout-drift-weekly': {
        'task': 'apps.ai_assistant.tasks.layout_drift_task',
        'schedule': crontab(hour=6, minute=0, day_of_week='monday'),
    },

    # ── Alice: Inventory pending patterns (weekly Monday 3:00 AM) ─
    'alice-pending-patterns-weekly': {
        'task': 'apps.support.scheduler.tasks.task_pending_patterns',
        'schedule': crontab(hour=3, minute=0, day_of_week='monday'),
    },

    # ── Alice: Cash flow patterns (weekly Monday 3:30 AM) ─────────
    'alice-cash-flow-patterns-weekly': {
        'task': 'apps.support.scheduler.tasks.task_cash_flow_patterns',
        'schedule': crontab(hour=3, minute=30, day_of_week='monday'),
    },

    # ── Alice: Inbox processor (every 60s) ────────────────────────
    # Real-time awareness — reads agent bus messages, creates observations
    'alice-inbox-realtime': {
        'task': 'apps.ai_assistant.tasks.alice_inbox_task',
        'schedule': 60.0,
    },

    # ── Alice: Accounting watchdog (daily 2:50 AM) ────────────────
    # GL balance, invoice balance, unapplied cash, aging, expenses that may be a bill's payment
    'alice-accounting-watchdog-nightly': {
        'task': 'apps.ai_assistant.tasks.accounting_watchdog_task',
        'schedule': crontab(hour=2, minute=50),
    },

    # ── Alice: Inventory watchdog (daily 4:10 AM) ─────────────────
    # Under/overstock, negative on_hand, dead stock, qty mismatches
    'alice-inventory-watchdog-nightly': {
        'task': 'apps.ai_assistant.tasks.inventory_watchdog_task',
        'schedule': crontab(hour=4, minute=10),
    },

    # ── Alice: Select list reality check (weekly Sunday 5:00 AM) ──
    # Unlisted values, unused options, coverage — detect hallucinated baselines
    'alice-select-list-watchdog-weekly': {
        'task': 'apps.ai_assistant.tasks.select_list_watchdog_task',
        'schedule': crontab(hour=5, minute=0, day_of_week='sunday'),
    },

    # ── Alice: Defaults check (weekly Sunday 5:20 AM) ────────────────
    # Records born without their model's defaults, values off a default field's list, the
    # profile's unread currency keys — one observation each (readme 106 rule 4)
    'alice-defaults-watchdog-weekly': {
        'task': 'apps.ai_assistant.tasks.defaults_watchdog_task',
        'schedule': crontab(hour=5, minute=20, day_of_week='sunday'),
    },

    # ── Alice: Episode harvest (every 6 hours) ───────────────────────
    # Harvest episodes from all active Connections with episode_harvest=true
    'alice-episode-harvest-6h': {
        'task': 'apps.ai_assistant.tasks.harvest_all_episodes_task',
        'schedule': crontab(minute=0, hour='*/6'),
    },

    # ── Alice: Episode pattern detection (daily 4:20 AM) ─────────────
    # Detect rejected patterns in recent episodes
    'alice-episode-patterns-nightly': {
        'task': 'apps.ai_assistant.tasks.detect_episode_patterns_task',
        'schedule': crontab(hour=4, minute=20),
    },

    # ── Alice: Help pattern detection (daily 4:40 AM) ────────────────
    # Detect recurring support/help request patterns
    'alice-help-patterns-nightly': {
        'task': 'apps.ai_assistant.tasks.detect_help_patterns_task',
        'schedule': crontab(hour=4, minute=40),
    },

    # ── Moved from scheduler/registry.py (Fable 2026-09-27: Celery reads only this dict, so
    #    these three never ran). One schedule, here.
    'drain-queued-cash-every-minute': {
        'task': 'apps.support.scheduler.tasks.task_drain_queued_cash',
        'schedule': crontab(minute='*'),
        'kwargs': {'limit': 200},
    },
    'alice-dedup-scan-weekly': {
        'task': 'apps.ai_assistant.tasks.dedup_scan_task',
        'schedule': crontab(hour=3, minute=30, day_of_week='wednesday'),
    },
    'import-digest-nightly': {
        'task': 'apps.support.scheduler.tasks.task_import_digest',
        'schedule': crontab(hour=3, minute=15),
    },
    # Alice keeps the work folders: prune by keep_days, name strays (common/work_folders.py).
    'work-folders-scrub-nightly': {
        'task': 'apps.support.scheduler.tasks.task_work_folders_scrub',
        'schedule': crontab(hour=4, minute=30),
    },
    # Alice: records pointing at a file that is gone (moved folders, renamed idas).
    'file-pointer-audit-nightly': {
        'task': 'apps.support.scheduler.tasks.task_file_pointer_audit',
        'schedule': crontab(hour=4, minute=45),
    },
}

# ── Payload size gates ─────────────────────────────────────────────
# Reject oversized requests before Django parses the body into memory.
# Documents go through Document.path — all other fields are bounded text.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024      # 2 MB — reject before parsing
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200                 # max form fields per request
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024       # 5 MB — files go through Document.path

# --- Inventory Pending Processing ---
# Controls how often the background processor checks for unprocessed inventory pending records
INVENTORY_PENDING_PROCESS_DELAY = int(config('INVENTORY_PENDING_PROCESS_DELAY', default=5))  # seconds
INVENTORY_PENDING_BATCH_SIZE = int(config('INVENTORY_PENDING_BATCH_SIZE', default=100))  # records per batch
INVENTORY_PENDING_AUTO_PROCESS = config('INVENTORY_PENDING_AUTO_PROCESS', default=False, cast=bool)  # enable in prod

# ── AI Assistant ────────────────────────────────────────────────────
# Empty = no LLM on this hardware: Alice and Andi are passengers (log in, keep the bus and
# rules, skip LLM work).
OLLAMA_BASE_URL = config('OLLAMA_BASE_URL', default='')
# The document index (DocChunk rows) and the local model that embeds it. The model runs in this
# instance's own LLM runtime (OLLAMA_BASE_URL); changing it means: manage.py index_docs --reset
DOC_COLLECTION = 'commerce_expert_docs'
EMBED_MODEL = config('EMBED_MODEL', default='nomic-embed-text')
