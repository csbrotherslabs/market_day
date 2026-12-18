"""Celery app for future durable asynchronous workflows."""
import os
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "marketflow_project.settings")

app = Celery("market_day")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
