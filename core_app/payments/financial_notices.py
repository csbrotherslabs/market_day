"""MD8 generic in-app finance notices, bound to posted clearing lines."""
from django.db import connection
from core_app.models import LedgerLine
from core_app.communications import notifications


def capture(journal,recipient_id):
    if not notifications.enabled():
        return
    line=journal.lines.get(account__code="provider_clearing")
    notifications._capture("finance_update",line.pk,recipient_id,journal.created_at)


def allowed(notice,user):
    from .reports import participant_lines
    from core_app.policies import buyer_orders
    if connection.vendor!="postgresql":
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT role,order_id FROM md9_f_notice WHERE source_id=%s AND recipient_id=%s",[notice.source_id,user.pk])
        row=cursor.fetchone()
    if not row:
        return False
    role,order_id=row
    if role=="buyer":
        return buyer_orders(user).filter(pk=order_id).exists()
    line=LedgerLine.objects.filter(pk=notice.source_id).values_list("journal_id",flat=True).first()
    return participant_lines(user,role).filter(transfer__journal_id=line).exists()
