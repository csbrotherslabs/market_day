"""Closed MD13 rehearsal profile. There is deliberately no admission switch."""
import base64
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage
from django.http import HttpResponse

KEYS = ("STAFF_MFA_KEY", "MD8_PHONE_INDEX_KEY", "MD8_PHONE_ENCRYPTION_KEY",
        "MD8_OTP_KEY", "MD8_WEBHOOK_KEY", "MD8_SUPPORT_KEY",
        "MD11_CONTEXT_KEY")


def require(condition, boundary):
    if not condition:
        raise ImproperlyConfigured("MD13 alpha configuration rejected: " + boundary)


def configure(s, env):
    host = "market.alpha.internal"
    require(not s["CSRF_TRUSTED_ORIGINS"] and not s["DEBUG"] and s["ALLOWED_HOSTS"] == [host]
            and s["ACCOUNT_PUBLIC_ORIGIN"] == "https://" + host, "origin")
    require(s["MD8_COMMUNICATION"].mode == s["MD9_PAYMENT"].mode == "mock"
            and s["MD11_LUMI_MODE"] == "disabled" and s["MD11_LUMI_STOP"], "providers")
    require(not any(k.startswith("CELERY_") and k != "CELERY_BROKER_URL" for k in env), "worker overrides")
    for name in ("MD7_MAPBOX_SERVER_TOKEN", "MD7_MAPBOX_PUBLIC_TOKEN", "MD7_MAPBOX_LIVE",
                 "MD7_LOCAL_MAP_TILES", "EMAIL_HOST", "EMAIL_HOST_PASSWORD", "EMAIL_BACKEND",
                 "MD10_MOCK_BRIEFINGS", "MD12_SYNTHETIC",
                 "DJANGO_SETTINGS_OVERRIDE", "DJANGO_TRUST_PROXY"):
        require(not env.get(name), name)
    db = s["DATABASES"]["default"]
    require((db["HOST"], db["NAME"], db["USER"], db["PORT"]) ==
            ("db.alpha.internal", "market_alpha", "market_alpha_app", "5432"), "database")
    db["OPTIONS"].update(sslmode="verify-full")
    require(re.fullmatch(r"[0-9a-f]{64}", s["MD9_WEBHOOK_KEY"]), "MD9_WEBHOOK_KEY")
    secrets = [s["SECRET_KEY"], db["PASSWORD"], s["MD9_WEBHOOK_KEY"]]
    for name in KEYS:
        value = s[name]
        require(re.fullmatch(r"[A-Za-z0-9_-]{43}=", value)
                and base64.urlsafe_b64encode(base64.urlsafe_b64decode(value)).decode() == value, name)
        secrets.append(value)
    for name, role, number in (("CELERY_BROKER_URL", "worker", 0),
                               ("MD7_TRACKING_REDIS_URL", "tracking", 1)):
        url = env.get(name, "")
        match = re.fullmatch(rf"rediss://{role}:([A-Za-z0-9_-]{{32,}})@redis\.alpha\.internal:6379/{number}", url)
        require(match, name)
        secrets.append(match[1])
        s[name] = url
    require(len(set(secrets)) == len(secrets)
            and all(len(v) >= 32 and len(set(v)) >= 12 and not v.isspace() for v in secrets),
            "independent credentials")
    s.update(
        SESSION_COOKIE_NAME="__Host-md13session", CSRF_COOKIE_NAME="__Host-md13csrf",
        SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SESSION_COOKIE_AGE=1800,
        SESSION_COOKIE_SAMESITE="Strict", CSRF_COOKIE_SAMESITE="Strict",
        SECURE_SSL_REDIRECT=True, SECURE_HSTS_SECONDS=3600, SECURE_REFERRER_POLICY="no-referrer",
        EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
        MEDIA_ROOT=Path("/srv/market-alpha/private"), FILE_UPLOAD_PERMISSIONS=0o600,
        FILE_UPLOAD_DIRECTORY_PERMISSIONS=0o700, DATA_UPLOAD_MAX_MEMORY_SIZE=2097152,
        STORAGES={"default": {"BACKEND": "marketflow_project.alpha.PrivateStorage"},
                  "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
        CELERY_RESULT_BACKEND=None, CELERY_TASK_IGNORE_RESULT=True,
        CELERY_BROKER_USE_SSL={"ssl_cert_reqs": "required", "ssl_check_hostname": True},
        CELERY_BROKER_TRANSPORT_OPTIONS={"global_keyprefix": "md13:", "visibility_timeout": 3600},
        CELERY_TASK_DEFAULT_QUEUE="md13.alpha", CELERY_TASK_CREATE_MISSING_QUEUES=False,
        CELERY_WORKER_ENABLE_REMOTE_CONTROL=False, CELERY_TASK_SOFT_TIME_LIMIT=90,
        CELERY_TASK_TIME_LIMIT=120, CELERY_BEAT_SCHEDULE={},
        MD7_POSTGIS_ENABLED=True,
    )
    s["MIDDLEWARE"].insert(1, "marketflow_project.alpha.ClosedAdmission")


class PrivateStorage(FileSystemStorage):
    def url(self, name):
        raise ValueError("Private evidence requires authorized retrieval")


class ClosedAdmission:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.get_host()
        response = HttpResponse(status=403)
        response["Cache-Control"] = "private, no-store"
        response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response["X-Frame-Options"] = "DENY"
        return response
