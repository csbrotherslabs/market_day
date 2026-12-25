"""Redacted MD8.F structural report; not live-provider readiness."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Count,F
from core_app.models import SupportCase, SupportCaseEvent, NotificationRead, LumiInboundIntent, CommunicationLanguage

GUARDS=("md8_support_case_guard","md8_support_event_guard","md8_support_case_projection",
        "md8_support_event_projection","md8_inbox_read_guard","md8_lumi_intent_guard")

class Command(BaseCommand):
    help="Check retained mock support and communication experience evidence without revealing private content."

    def handle(self,*args,**options):
        cases=SupportCase.objects.annotate(event_count=Count("events"))
        inconsistent=0
        for case in cases.iterator():
            last=SupportCaseEvent.objects.filter(case=case).order_by("-revision").first()
            if (case.owner_id!=case.order.buyer_id or case.market_id!=case.order.market_id or
                    case.event_count!=case.revision+1 or not last or last.revision!=case.revision or
                    last.to_state!=case.status or last.assignee_id!=case.assignee_id):
                inconsistent+=1
        reads=NotificationRead.objects.filter(read_at__lt=F("notice__created_at")).count()
        enabled=0
        if connection.vendor=="postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM pg_trigger WHERE tgname=ANY(%s) AND tgenabled IN ('O','A')",[list(GUARDS)])
                enabled=cursor.fetchone()[0]
        self.stdout.write(f"Support cases: {cases.count()}; inconsistent cases: {inconsistent}; invalid read timestamps: {reads}")
        self.stdout.write(f"Read acknowledgements: {NotificationRead.objects.count()}; language preferences: {CommunicationLanguage.objects.count()}; retained mock Lumi intents: {LumiInboundIntent.objects.count()}")
        self.stdout.write(f"PostgreSQL experience guards enabled: {enabled}/{len(GUARDS)}")
        if inconsistent or reads or (connection.vendor=="postgresql" and enabled!=len(GUARDS)):
            raise CommandError("Communication experience integrity failed.")
        self.stdout.write("Communication experience structural checks passed. No live delivery, translation, AI execution or production readiness certified.")
