"""Read-only checks plus a synthetic round trip to the dedicated worker."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from marketflow_project.celery import app


class Command(BaseCommand):
    help = "Verify MD14 local fixture and queue without issuing invitations."
    requires_system_checks = []

    def handle(self, *args, **options):
        if settings.SETTINGS_MODULE != "marketflow_project.settings_uat":
            raise CommandError("Use python uat.py verify")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, rolsuper, rolcreatedb, "
                           "rolcreaterole FROM pg_roles WHERE rolname=current_user")
            if cursor.fetchone() != ("marketday_uat", "marketday_uat", False, False, False):
                raise CommandError("Unexpected database or role privileges")
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Run python uat.py migrate")
        if app.conf.task_default_queue != "marketday_uat" or app.conf.task_always_eager:
            raise CommandError("Invalid worker configuration")
        result = app.send_task("celery.accumulate", args=[14, 1], expires=15, retry=False)
        if result.get(timeout=15) != [14, 1]:
            raise CommandError("Unexpected worker result")
        result.forget()
        from testing_center.access import operate
        from testing_center.models import Gate
        from testing_center.field import live
        field = "Field window active" if live(Gate.objects.get(pk=1)) else "External admission closed"
        self.stdout.write(f"UAT database, migrations and worker verified. {field}. " + operate("status"))
