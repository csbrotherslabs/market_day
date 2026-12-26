"""Redacted broker envelope. The request table is the recovery queue."""

from uuid import UUID
from celery import shared_task
from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone
from kombu.exceptions import OperationalError as BrokerError
from core_app.models import LumiRequest
from .config import enabled
from .orchestration import process


def dispatch(identifier):
    if enabled():
        try:
            execute.apply_async(args=[identifier], retry=False, expires=300)
        except (BrokerError, OSError):
            # The committed request stays pending for recover().
            return False
        return True
    return False


OPTIONS = dict(
    ignore_result=True,
    acks_late=True,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
    soft_time_limit=15,
    time_limit=20,
)


@shared_task(**OPTIONS)
def execute(identifier):
    if not enabled() or type(identifier) is not str or len(identifier) != 36:
        return
    try:
        key = UUID(identifier)
    except ValueError:
        return
    if str(key) == identifier:
        process(key)


@shared_task(**OPTIONS)
def recover():
    if not enabled():
        return
    pending = (
        LumiRequest.objects.filter(execution__isnull=True)
        .filter(Q(channel="pwa") | Q(expires_at__lte=timezone.now()))
        .order_by("created_at", "pk")
    )
    for key in list(pending.values_list("pk", flat=True)[:10]):
        process(key)


@shared_task(ignore_result=True)
def expire_memory():
    from django.db import transaction
    from core_app.models import LumiMemory
    from .context import remove

    with transaction.atomic():
        rows = list(
            LumiMemory.objects.select_for_update(skip_locked=True)
            .filter(expires_at__lte=timezone.now())
            .order_by("expires_at", "pk")[:100]
        )
        for row in rows:
            remove(row, "expire")
        return len(rows)
