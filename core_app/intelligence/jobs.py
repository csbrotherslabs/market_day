"""Opt-in read-only evidence check. No prices, recipients or identities on Redis."""

from celery import shared_task
from django.conf import settings
from django.db import OperationalError
from django.db.models import Exists, OuterRef
from core_app.models import AuditEvent, PriceObservation


@shared_task(
    ignore_result=True,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
    soft_time_limit=10,
    time_limit=15,
)
def check_recent():
    if getattr(settings, "MD10_AUDIT_ENABLED", False) is not True:
        return
    audit = AuditEvent.objects.filter(
        target_type="PriceObservation",
        correlation_id=OuterRef("pk"),
        actor_id=OuterRef("actor_id"),
        action__in=("price.capture", "price.correct"),
    )
    recent = PriceObservation.objects.order_by("-recorded_at", "pk").annotate(
        audited=Exists(audit)
    )
    if not all(recent.values_list("audited", flat=True)[:100]):
        raise ValueError("Missing market observation audit")


@shared_task(
    ignore_result=True,
    acks_late=True,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
    soft_time_limit=45,
    time_limit=60,
)
def morning_tick():
    """Unscheduled by default. Drain at most three due, approved mock editions per tick."""
    from django.db.models import Exists, OuterRef
    from django.utils import timezone
    from django.core.exceptions import PermissionDenied
    from core_app.models import MorningEdition, BriefingPage
    from .notifications import enabled, run_page

    if not enabled():
        return
    now = timezone.now()
    done = BriefingPage.objects.filter(edition_id=OuterRef("pk"), complete=True)
    due = (
        MorningEdition.objects.filter(scheduled_at__lte=now, closes_at__gt=now)
        .filter(~Exists(done))
        .order_by("scheduled_at", "pk")
    )
    for pk in list(due.values_list("pk", flat=True)[:3]):
        try:
            run_page(pk)
        except PermissionDenied:
            continue
