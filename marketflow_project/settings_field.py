"""Private TLS ingress only. Never imported by the local operator process."""
from .settings_uat import *  # noqa: F403
import os

FIELD_HOST = os.environ["MD14_FIELD_HOST"]
FIELD_WINDOW = os.environ["MD14_FIELD_WINDOW"]
ALLOWED_HOSTS = [FIELD_HOST]
ROOT_URLCONF = "marketflow_project.field_urls"
MIDDLEWARE = ["testing_center.field.boundary", *MIDDLEWARE]
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_NAME = "__Host-md14field"
CSRF_COOKIE_NAME = "__Host-md14csrf"
SESSION_COOKIE_DOMAIN = CSRF_COOKIE_DOMAIN = None
USE_X_FORWARDED_HOST = False
SECURE_PROXY_SSL_HEADER = None
APPEND_SLASH = False
