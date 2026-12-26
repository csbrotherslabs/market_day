"""Recovery delivery worker; broker payload contains request ID and public origin only."""
from datetime import timedelta
from urllib.parse import urlsplit

from celery import shared_task
from django.db import transaction
from django.utils import timezone
from core_app.models import RecoveryRequest
from core_app.account_forms import UniqueEmailPasswordResetForm
from core_app.auth_security import reset_token_generator


@shared_task(ignore_result=True)
def process_recovery_request(request_id, origin):
    with transaction.atomic():
        row = RecoveryRequest.objects.select_for_update().filter(pk=request_id).first()
        if not row:
            return
        email, fresh = row.email, row.created_at > timezone.now() - timedelta(minutes=10)
        row.delete()
    if not fresh:
        return
    parsed = urlsplit(origin)
    form = UniqueEmailPasswordResetForm({"email": email})
    if form.is_valid():
        # Django's reset helper logs errors with account identifiers, so use the form's
        # redacted sender override. Token generation remains Django's standard implementation.
        form.save(domain_override=parsed.netloc, use_https=parsed.scheme == "https",
                  token_generator=reset_token_generator,
                  email_template_name="core_app/password_reset_email.txt",
                  subject_template_name="core_app/password_reset_subject.txt")


@shared_task(ignore_result=True, acks_late=True, reject_on_worker_lost=True)
def process_communication_outbox(message_id):
    """Single opaque UUID only; no result body, raw payload, automatic retries or schedule."""
    from .communications.gateway import enabled, process
    from .communications.mock import CommunicationDenied
    if not enabled():
        return
    try:
        process(message_id)
    except CommunicationDenied:
        return


@shared_task(ignore_result=True, acks_late=True, reject_on_worker_lost=True)
def project_mock_business_notice(notice_id):
    """Scheduler-ready opaque UUID task, intentionally unscheduled and mock-only."""
    from uuid import UUID
    from .communications.notifications import enabled, project
    if not enabled():
        return
    try:
        identifier = UUID(notice_id)
    except (ValueError, TypeError, AttributeError):
        return
    project(identifier)

from core_app.intelligence.jobs import check_recent, morning_tick  # noqa: E402,F401
from core_app.lumi.jobs import execute as lumi_execute, recover as lumi_recover  # noqa: E402,F401
from core_app.lumi.execution import expire_tasks  # noqa: E402,F401
