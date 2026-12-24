"""Read-only structural report; no real transport or production certification."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Count, Q, F
from core_app.communications.gateway import CATALOG
from core_app.models import (CommunicationTemplate, CommunicationOutbox, CommunicationAttempt, CommunicationEvent)


class Command(BaseCommand):
    help = "Check mock message scope, retained delivery evidence, and PostgreSQL guards."

    def handle(self, *args, **options):
        if "core_app_communicationoutbox" not in connection.introspection.table_names():
            raise CommandError("Apply migration 0042 before delivery integrity checks.")
        bad_templates = sum(CATALOG.get((t.code, t.version, t.locale)) != (t.purpose, t.body)
                            for t in CommunicationTemplate.objects.iterator())
        bad_scope = CommunicationOutbox.objects.exclude(
            template__channel=F("channel"), template__purpose=F("purpose"),
            consent__channel=F("channel"), consent__purpose=F("purpose"),
            consent__claim=F("claim"), consent__decision="opt_in", claim__method="MOCK_OTP").count()
        bad_counts = CommunicationOutbox.objects.annotate(n=Count("delivery_attempts"),
            reserved=Count("delivery_attempts", filter=Q(delivery_attempts__outcome="reserved"))).exclude(
            Q(state="submitting", n=F("attempts"), reserved=1) |
            (~Q(state="submitting") & Q(n=F("attempts"), reserved=0))).count()
        bad_events = CommunicationEvent.objects.exclude(provider=F("attempt__provider"),
                                               attempt__outcome__in=("accepted","unknown")).count()
        bad_refs = sum(a.reference != f"{a.provider}-{a.pk.hex}" or
                       (a.provider, a.message.channel) not in (("mock_meta","whatsapp"),("mock_sms","sms"))
                       for a in CommunicationAttempt.objects.select_related("message").iterator())
        guards = 0
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("""SELECT count(*) FROM pg_trigger
                    WHERE tgname IN ('md8_template_guard','md8_consent_guard','md8_outbox_guard','md8_attempt_guard','md8_event_guard')
                    AND tgenabled IN ('O','A') AND NOT tgisinternal""")
                guards = cursor.fetchone()[0]
        self.stdout.write(f"Templates: {CommunicationTemplate.objects.count()}; messages: {CommunicationOutbox.objects.count()}; attempts: {CommunicationAttempt.objects.count()}; events: {CommunicationEvent.objects.count()}.")
        self.stdout.write(f"Invalid templates/scope/counts/events/references: {bad_templates}/{bad_scope}/{bad_counts}/{bad_events}/{bad_refs}. PostgreSQL guards: {guards}/5.")
        if any((bad_templates, bad_scope, bad_counts, bad_events, bad_refs)) or (connection.vendor == "postgresql" and guards != 5):
            raise CommandError("Mock delivery structural integrity failed.")
        self.stdout.write("Mock delivery structural integrity passed; provider, real consent and production readiness not certified.")
