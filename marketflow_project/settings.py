"""Environment-driven Django configuration. See docs/engineering/LOCAL_DEVELOPMENT.md."""
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# Only an explicitly selected local development process may read a dotenv file.
if os.environ.get("DJANGO_ENV", "").lower() == "development":
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env", override=False, interpolate=False)


def env_bool(name, default=False):
    value = os.environ.get(name, str(default)).strip().lower()
    if value not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
        raise ImproperlyConfigured(f"{name} must be a boolean")
    return value in {"true", "1", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DJANGO_ENV = os.environ.get("DJANGO_ENV", "development").lower()
if DJANGO_ENV not in {"development", "test", "production", "alpha"}:
    raise ImproperlyConfigured("DJANGO_ENV must be development, test, alpha or production")
DEBUG = env_bool("DJANGO_DEBUG", False)
if DJANGO_ENV == "production" and DEBUG:
    raise ImproperlyConfigured("Production cannot run with DEBUG enabled")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY or len(SECRET_KEY) < 50 or SECRET_KEY.startswith(("django-insecure", "CHANGE_ME")):
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a unique random secret (50+ characters)")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]" if DJANGO_ENV != "production" else "")
if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Configure explicit DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "core_app.admin_config.MarketDayAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core_app",
    "buyers_app",
    "sellers_app",
    "drivers_app",
    "qa_app",
    "adminops_app",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core_app.middleware.AuthGenerationMiddleware",
    "core_app.middleware.WorkspaceContextMiddleware",
    "core_app.middleware.PrivateNavigationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "marketflow_project.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core_app.context_processors.global_ui_context",
    ]},
}]
WSGI_APPLICATION = "marketflow_project.wsgi.application"
ASGI_APPLICATION = "marketflow_project.asgi.application"


def required_env(name):
    value = os.environ.get(name)
    if not value:
        raise ImproperlyConfigured(f"Set {name}")
    return value


DB_ENGINE = os.environ.get("DB_ENGINE", "postgresql").lower()
if DB_ENGINE == "postgresql":
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": required_env("POSTGRES_DB"),
        "USER": required_env("POSTGRES_USER"),
        "PASSWORD": required_env("POSTGRES_PASSWORD"),
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "0")),
        "OPTIONS": {"connect_timeout": 5},
    }}
elif DB_ENGINE == "sqlite" and DJANGO_ENV == "test":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    raise ImproperlyConfigured("PostgreSQL is required; SQLite is only permitted with DJANGO_ENV=test")

# Never serve the disposable founder dataset through web, socket or worker processes.
if DATABASES["default"]["NAME"] == "md13_founder":
    if DJANGO_ENV != "test" or sys.argv[1:2] != ["md13_founder"]:
        raise ImproperlyConfigured("The founder database is reserved for the rehearsal command")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Accra"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

PASSWORD_RESET_TIMEOUT = 3600
# Public origin for account links; never derive production links from request Host.
ACCOUNT_PUBLIC_ORIGIN = os.environ.get("ACCOUNT_PUBLIC_ORIGIN", "https://" + next((host for host in ALLOWED_HOSTS if host and not host.startswith(".")), ""))
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "home"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTHENTICATION_BACKENDS = [
    "core_app.auth_backends.UsernameOrEmailBackend",
]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_SECURE = DJANGO_ENV == "production"
CSRF_COOKIE_SECURE = DJANGO_ENV == "production"
SECURE_SSL_REDIRECT = DJANGO_ENV == "production"
SECURE_HSTS_SECONDS = 31536000 if DJANGO_ENV == "production" else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = DJANGO_ENV == "production"
SECURE_HSTS_PRELOAD = False
if DJANGO_ENV == "production":
    if not CSRF_TRUSTED_ORIGINS or any(not value.startswith("https://") for value in CSRF_TRUSTED_ORIGINS):
        raise ImproperlyConfigured("Set HTTPS DJANGO_CSRF_TRUSTED_ORIGINS for production")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if env_bool("DJANGO_TRUST_PROXY", False) else None

EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend" if DJANGO_ENV != "production" else "django.core.mail.backends.smtp.EmailBackend",
)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "no-reply@marketflow.africa")
if DJANGO_ENV == "production":
    if not os.environ.get("EMAIL_HOST"):
        raise ImproperlyConfigured("Configure EMAIL_HOST for production email")
    EMAIL_HOST = os.environ["EMAIL_HOST"]
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1


# Separate encryption key for authenticator credentials. Production MFA fails closed
# without an explicitly configured Fernet key; development/test derive an isolated key.
STAFF_MFA_KEY = os.environ.get("STAFF_MFA_KEY", "")

# MD7 development-only, locally hosted licensed raster tiles. No remote provider
# URL or token. Explicit attribution is mandatory; never enable with real data.
MD7_LOCAL_MAP_ATTRIBUTION = os.environ.get("MD7_LOCAL_MAP_ATTRIBUTION", "").strip()[:255]
MD7_LOCAL_MAP_TILES = (DJANGO_ENV == "development" and
                      os.environ.get("MD7_LOCAL_MAP_TILES", "") == "1" and
                      bool(MD7_LOCAL_MAP_ATTRIBUTION))

# PostGIS is opt-in after local extension/index qualification. No paid provider calls by default.
MD7_POSTGIS_ENABLED = DJANGO_ENV in ("development", "test") and os.environ.get("MD7_POSTGIS_ENABLED") == "1"
MD7_MAPBOX_SERVER_TOKEN = os.environ.get("MD7_MAPBOX_SERVER_TOKEN", "")
MD7_MAPBOX_PUBLIC_TOKEN = os.environ.get("MD7_MAPBOX_PUBLIC_TOKEN", "")
MD7_MAPBOX_LIVE = DJANGO_ENV == "development" and os.environ.get("MD7_MAPBOX_LIVE") == "1"
MD7_MAPBOX_DAILY_LIMIT = int(os.environ.get("MD7_MAPBOX_DAILY_LIMIT", "0"))

# MD7.E: separate disposable Redis; never point at a persistent broker/result
# store. Explicit synthetic development/test configuration, production disabled.
MD7_TRACKING_REDIS_URL = os.environ.get("MD7_TRACKING_REDIS_URL", "") if DJANGO_ENV in ("development", "test") else ""

# MD8.A: no runtime endpoints, live provider credential loading, or production sends.
# Mock mode is explicit and capped; later batches introduce durable governed delivery.
from core_app.communications.config import load_config as load_md8_config

try:
    MD8_COMMUNICATION = load_md8_config(DJANGO_ENV, os.environ)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None

# MD8.B: distinct secret keys, optional while staged enrollment is disabled.
from core_app.communications.phone_crypto import validate_keys as validate_md8_phone_keys
MD8_PHONE_INDEX_KEY = os.environ.get("MD8_PHONE_INDEX_KEY", "")
MD8_PHONE_ENCRYPTION_KEY = os.environ.get("MD8_PHONE_ENCRYPTION_KEY", "")
try:
    validate_md8_phone_keys(MD8_PHONE_INDEX_KEY, MD8_PHONE_ENCRYPTION_KEY)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None

# MD8.C: optional independent keyed OTP digest; no live credentials.
from core_app.communications.phone_crypto import validate_otp_key as validate_md8_otp_key
MD8_OTP_KEY = os.environ.get("MD8_OTP_KEY", "")
try:
    validate_md8_otp_key(MD8_OTP_KEY, MD8_PHONE_INDEX_KEY, MD8_PHONE_ENCRYPTION_KEY)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None
AUTHENTICATION_BACKENDS += ["core_app.communications.otp.PhoneOTPBackend"]

# MD8.D synthetic callback authentication, independent of OTP and contact secrets.
from core_app.communications.phone_crypto import validate_webhook_key as validate_md8_webhook_key
MD8_WEBHOOK_KEY = os.environ.get("MD8_WEBHOOK_KEY", "")
try:
    validate_md8_webhook_key(MD8_WEBHOOK_KEY, MD8_PHONE_INDEX_KEY, MD8_PHONE_ENCRYPTION_KEY, MD8_OTP_KEY)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None

# MD8.F: independent encrypted support conversation key. Default disabled.
from core_app.communications.phone_crypto import validate_support_key as validate_md8_support_key
MD8_SUPPORT_KEY = os.environ.get("MD8_SUPPORT_KEY", "")
try:
    validate_md8_support_key(MD8_SUPPORT_KEY, MD8_PHONE_INDEX_KEY, MD8_PHONE_ENCRYPTION_KEY,
                             MD8_OTP_KEY, MD8_WEBHOOK_KEY)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None

# MD9.A: no live payment configuration, credentials, routes, or provider calls.
from core_app.payments.config import load_config as load_md9_config
try:
    MD9_PAYMENT = load_md9_config(DJANGO_ENV, os.environ)
except ValueError as exc:
    raise ImproperlyConfigured(str(exc)) from None

# Independent synthetic callback signing key; no configured key means no endpoint.
MD9_WEBHOOK_KEY = os.environ.get("MD9_WEBHOOK_KEY", "")

# Explicit synthetic MD10 rehearsal only. MD8 must independently permit mock delivery.
MD10_MOCK_BRIEFINGS = DJANGO_ENV in ("test", "development") and os.environ.get("MD10_MOCK_BRIEFINGS") == "1"

# Both switches are required. No real provider mode exists.
from core_app.lumi.config import load as load_lumi_config
MD11_LUMI_MODE, MD11_LUMI_STOP = load_lumi_config(DJANGO_ENV, os.environ)
MD11_CONTEXT_KEY = os.environ.get("MD11_CONTEXT_KEY", "")
MD11_SUSPENDED_USERS = os.environ.get("MD11_SUSPENDED_USERS", "")

# Explicitly isolated fixture databases only. MD11 switches also apply.
MD12_SYNTHETIC = DJANGO_ENV in ("development", "test") and os.environ.get("MD12_SYNTHETIC") == "1"
MD12_SUSPEND = tuple(os.environ.get("MD12_SUSPEND", "").split(","))

if DJANGO_ENV == "alpha":
    from .alpha import configure
    configure(globals(), os.environ)

MD13_TELEMETRY = env_bool("MD13_TELEMETRY", DJANGO_ENV == "alpha")
MD13_EMERGENCY_STOP = env_bool("MD13_EMERGENCY_STOP")
if MD13_TELEMETRY or MD13_EMERGENCY_STOP:
    MIDDLEWARE.insert(0, "core_app.md13_ops.OperationsMiddleware")
    LOGGING = {
        "version": 1, "disable_existing_loggers": False,
        "handlers": {"ops": {"class": "logging.StreamHandler"}},
        "loggers": {"marketday.operations": {"handlers": ["ops"], "level": "INFO", "propagate": False}},
    }
