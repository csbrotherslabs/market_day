"""Dedicated MD14 local fixture. Only uat.py supplies the process environment."""
import os
from django.core.exceptions import ImproperlyConfigured

if os.environ.get("DJANGO_ENV") != "test":
    raise ImproperlyConfigured("Use python uat.py for local UAT")

from .settings import *  # noqa: E402,F403
from uat import HOME

db = DATABASES["default"]
if (DEBUG or db["ENGINE"] != "django.db.backends.postgresql"
        or (db["HOST"], db["PORT"], db["NAME"], db["USER"]) !=
        ("127.0.0.1", "55414", "marketday_uat", "marketday_uat")
        or MD8_COMMUNICATION.mode != "mock" or MD9_PAYMENT.mode != "mock"
        or MD11_LUMI_MODE != "mock" or MD7_MAPBOX_LIVE or MD7_TRACKING_REDIS_URL
        or any(k in os.environ for k in ("CELERY_BROKER_URL", "CELERY_RESULT_BACKEND",
                                         "CELERY_BROKER_READ_URL", "CELERY_BROKER_WRITE_URL"))):
    raise ImproperlyConfigured("Unsafe UAT configuration")

MD14_UAT = True
ROOT_URLCONF = "marketflow_project.uat_urls"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = []
SESSION_COOKIE_NAME = "md14_session"
CSRF_COOKIE_NAME = "md14_csrf"
MEDIA_ROOT = HOME / "media"
MD14_EVIDENCE_ROOT = HOME / "uat_evidence"
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
_redis = "redis://:" + os.environ["MD14_REDIS"] + "@127.0.0.1:16380/"
CELERY_BROKER_URL = _redis + "0"
CELERY_RESULT_BACKEND = _redis + "1"
CELERY_TASK_DEFAULT_QUEUE = "marketday_uat"
CELERY_TASK_CREATE_MISSING_QUEUES = False
CELERY_WORKER_ENABLE_REMOTE_CONTROL = False
CELERY_RESULT_EXPIRES = 120
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = False

# Only the local launcher installs tester tables and authentication.
INSTALLED_APPS = [*INSTALLED_APPS, "testing_center"]
SESSION_COOKIE_AGE = 3600
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Strict"
SECURE_REFERRER_POLICY = "same-origin"
TEMPLATES[0]["OPTIONS"]["context_processors"].remove("core_app.context_processors.global_ui_context")
DATA_UPLOAD_MAX_NUMBER_FILES = 1
FILE_UPLOAD_MAX_MEMORY_SIZE = 3400000
