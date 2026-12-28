from threading import Thread

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from django.db.migrations.executor import MigrationExecutor
from django.db import connection

from testing_center import field
from testing_center.models import Gate


class Command(BaseCommand):
    help = "Tester-only field window. Requires private authenticated TLS ingress."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["serve", "status", "stop", "invite"])
        parser.add_argument("values", nargs="*")

    def handle(self, action, values, **options):
        if len(values) != (2 if action in ("invite", "serve") else 0):
            raise CommandError("Check field command arguments")
        try:
            if action == "status":
                gate = Gate.objects.get(pk=1)
                if field.live(gate):
                    return f"Field campaign #{gate.field_campaign_id} until {gate.field_until.isoformat()}"
                return "Field access closed"
            if action == "stop":
                field.stop()
                return "Field access closed"
            if action == "invite":
                return field.invite(*values)
            self.serve(*values)
        except PermissionDenied:
            raise CommandError("Check local access, field window, campaign and tester role") from None

    def serve(self, campaign, host):
        if (not campaign.isascii() or not campaign.isdigit() or len(campaign) > 18
                or not field.valid_host(host) or host != getattr(settings, "FIELD_HOST", None)
                or settings.ROOT_URLCONF != "marketflow_project.field_urls"):
            raise CommandError("Use the isolated field launcher with a campaign ID and exact DNS host")
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError("Run python uat.py migrate first")
        from waitress import create_server

        window = settings.FIELD_WINDOW
        server = create_server(
            get_wsgi_application(), host="127.0.0.1", port=8015, url_scheme="https",
            threads=4, connection_limit=40, channel_timeout=30,
            max_request_header_size=16384, max_request_body_size=3500000,
            clear_untrusted_proxy_headers=True,
        )
        try:
            field.start(int(campaign), host, window)
            thread = Thread(target=server.run, daemon=True)
            thread.start()
            self.stdout.write("Field listener on loopback 8015. Private TLS ingress required.")
            while thread.is_alive():
                thread.join(2)
                gate = Gate.objects.get(pk=1)
                if str(gate.field_id) != window or not field.live(gate):
                    break
        finally:
            server.close()
            field.stop(window)
