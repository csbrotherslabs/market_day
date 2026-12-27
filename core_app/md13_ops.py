"""Private aggregate monitoring. No notification or automatic repair transport."""
from datetime import timedelta
import json
import logging
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.db import connection, DatabaseError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import InconsistentMigrationHistory
from django.db.models import Q
from django.http import HttpResponse
from django.utils.timezone import now
from redis import Redis, RedisError

log = logging.getLogger("marketday.operations")


class OperationsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = monotonic()
        request.trace_id = uuid4().hex
        if settings.MD13_EMERGENCY_STOP:
            response = HttpResponse("Service paused", status=503, headers={"Cache-Control": "no-store"})
        else:
            response = self.get_response(request)
        if settings.MD13_TELEMETRY:
            route = getattr(getattr(request, "resolver_match", None), "url_name", None)
            log.info(json.dumps(dict(event="http", at=now().isoformat(), trace=request.trace_id,
                                     route=route, status=response.status_code,
                                     ms=round((monotonic() - started) * 1000))))
            if "no-store" in response.get("Cache-Control", ""):
                response["X-Request-ID"] = request.trace_id
        return response


def broker():
    return Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=1, socket_connect_timeout=1,
                          **getattr(settings, "CELERY_BROKER_USE_SSL", {}))


def queue():
    return getattr(settings, "CELERY_BROKER_TRANSPORT_OPTIONS", {}).get("global_keyprefix", "") + getattr(
        settings, "CELERY_TASK_DEFAULT_QUEUE", "celery")


def heartbeat():
    try:
        with broker() as client:
            client.set(queue() + ":heartbeat", "1", ex=60)
    except (RedisError, ValueError, OSError):
        log.warning('{"event":"heartbeat_failed"}')


def metrics():
    from core_app import models as m
    from core_app.lumi.execution import health
    from core_app.tasks import process_recovery_request, process_communication_outbox
    from marketflow_project.celery import app, ControlledTask
    result = dict(database=False, broker=False, paused=settings.MD13_EMERGENCY_STOP,
                  configuration=settings.MD8_COMMUNICATION.mode == settings.MD9_PAYMENT.mode == "mock"
                  and not settings.MD7_MAPBOX_LIVE and settings.CELERY_ACCEPT_CONTENT == ["json"]
                  and all(isinstance(app.tasks[t.name], ControlledTask)
                          for t in (process_recovery_request, process_communication_outbox)))
    try:
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        result["migrated"] = not executor.migration_plan(executor.loader.graph.leaf_nodes())
        cutoff = now() - timedelta(minutes=5)
        result.update(orders=m.Order.objects.count(), lumi=health()["states"],
                      uncertain=m.PaymentIntent.objects.filter(state="uncertain").count(),
                      escalated=m.SupportCase.objects.filter(status="ESCALATED").count(),
                      stalled=m.CommunicationOutbox.objects.filter(
                          Q(state="queued", next_at__lt=cutoff) |
                          Q(state="submitting", updated_at__lt=cutoff) | Q(state="unknown")).count(),
                      database=True)
    except InconsistentMigrationHistory:
        result["migrated"] = False
    except DatabaseError:
        pass
    if settings.MD13_TELEMETRY:
        try:
            with broker() as client:
                result.update(worker=bool(client.exists(queue() + ":heartbeat")),
                              backlog=sum(client.llen(queue() + suffix)
                                          for suffix in ("", "\x06\x163", "\x06\x166", "\x06\x169")),
                              broker=True)
        except (RedisError, ValueError, OSError):
            pass
    return result


def report(values, minutes=0):
    alerts = []
    def alert(code, owner, priority="P1"):
        alerts.append(dict(code=code, owner=owner, severity=priority, transport="mock",
                           escalate=minutes >= 15 or priority == "P0",
                           action="contain" if minutes >= 30 or priority == "P0" else "investigate"))

    for key in ("database", "configuration", "migrated"):
        if values.get(key) is False:
            alert(key, "engineering", "P0")
    if values["paused"]:
        alert("paused", "incident lead", "P0")
    if not values["broker"]:
        alert("broker", "platform")
    elif not values["worker"]:
        alert("worker", "platform")
    if values.get("backlog", 0) >= 100:
        alert("backlog", "platform")
    for key, owner in (("stalled", "communications"), ("uncertain", "finance"), ("escalated", "support")):
        if values.get(key):
            alert(key, owner)
    return dict(at=now().isoformat(), metrics=values, alerts=alerts, release="blocked",
                mandatory_gates=["Pillow", "PostGIS"])
