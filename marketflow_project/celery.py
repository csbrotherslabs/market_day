"""Celery app for future durable asynchronous workflows."""
import os
from celery import Celery, Task
from celery.exceptions import Reject
from celery.signals import heartbeat_sent

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "marketflow_project.settings")


class ControlledTask(Task):
    def __call__(self, *args, **kwargs):
        from django.conf import settings
        if settings.MD13_EMERGENCY_STOP:
            raise Reject("Operations paused", requeue=True)
        return super().__call__(*args, **kwargs)


app = Celery("market_day", task_cls=ControlledTask)
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@heartbeat_sent.connect
def report_worker(**kwargs):
    from django.conf import settings
    if settings.MD13_TELEMETRY and not settings.MD13_EMERGENCY_STOP:
        from core_app.md13_ops import heartbeat
        heartbeat()
