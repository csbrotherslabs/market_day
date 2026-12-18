"""Non-destructive local infrastructure acceptance check."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from marketflow_project.celery import app
import redis


class Command(BaseCommand):
    help = "Verify local PostgreSQL, Redis and asynchronous worker execution."

    def handle(self, *args, **options):
        if settings.DJANGO_ENV != "development" or connection.vendor != "postgresql":
            raise CommandError("Requires local development PostgreSQL configuration")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                if cursor.fetchone() != (1,):
                    raise ValueError("Unexpected database response")
            if not redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=5, socket_timeout=5).ping():
                raise ValueError("Redis ping failed")
            result = app.send_task("celery.accumulate", args=[10, 20, 30], expires=60)
            if result.get(timeout=30) != [10, 20, 30] or result.state != "SUCCESS":
                raise ValueError("Unexpected worker result")
            result.forget()
        except Exception as exc:
            raise CommandError(f"Infrastructure smoke failed: {type(exc).__name__}") from None
        self.stdout.write(self.style.SUCCESS("PostgreSQL, Redis and asynchronous task execution passed"))
