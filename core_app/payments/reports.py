"""Owner-only participant statements and scoped posted ledger exposure reporting."""
from decimal import Decimal, localcontext
from django.db.models import Sum, Q
from django.core.exceptions import PermissionDenied
from core_app.models import LedgerLine, LedgerJournal, SettlementLine, PaymentIntent, FinancialAdjustment, SettlementBatch
from core_app import policies
from core_app.grants import actor_role
from .authorization import require_finance
from .ledger import _mode


def major(value):
    # Aggregates can exceed single transaction maximum; integer arithmetic only.
    with localcontext() as ctx:
        ctx.prec=40
        return Decimal(int(value or 0))/100


def participant_lines(user,role):
    rows=SettlementLine.objects.filter(beneficiary_id=user.pk).exclude(batch__state="rejected")
    if role=="seller":
        if not policies.scoped_grants(user,"SELLER").filter(scope="OWNED").exists():
            return rows.none()
        return rows.filter(kind="seller",seller_order__seller__user_id=user.pk,seller_order__seller__active=True)
    if role=="driver":
        return rows.filter(kind="driver",delivery_id__in=policies.driver_assignments(user).values("pk"))
    if role=="errand":
        from core_app.procurement import visible_tasks
        return rows.filter(kind__in=("errand","reimbursement","advance","return"),
            authorization__assignment__worker_id=user.pk,authorization__assignment__task_id__in=visible_tasks(user).values("pk"))
    return rows.none()


def participant_statement(user,role):
    if role=="buyer":
        orders=policies.buyer_orders(user)
        return PaymentIntent.objects.filter(order__in=orders,journal__posted=True).annotate(refunded_minor=Sum("adjustments__amount_minor",filter=Q(adjustments__state="confirmed"))).select_related("journal").order_by("-journal__created_at","-pk")
    return participant_lines(user,role).select_related("batch__intent","transfer__journal").order_by("-batch__created_at","-pk")


def line_status(line):
    transfer=getattr(line,"transfer",None)
    if transfer and transfer.journal_id and transfer.journal.posted:
        return "Recorded return" if line.kind=="return" else "Recorded transfer"
    if transfer:
        return {"failed":"Failed — held","unknown":"Uncertain — held","pending":"Awaiting provider",
                "succeeded":"Verified result — posting required"}[transfer.status]
    return "Payable — not transferred" if line.batch.state=="posted" else "Instruction — not transferred"


def market_summary(actor,market_id):
    _mode()
    require_finance(actor,"FINANCE_READ",market_id)
    rows=LedgerLine.objects.filter(journal__market_id=market_id,journal__posted=True).values("account__code","side").annotate(total=Sum("amount_minor"))
    totals={(r["account__code"],r["side"]):r["total"] for r in rows}
    def net(code,debit=False):
        d=totals.get((code,"D"),0); c=totals.get((code,"C"),0)
        return major(d-c if debit else c-d)
    journals=LedgerJournal.objects.filter(market_id=market_id,posted=True)
    flows=dict(journals.values_list("kind").annotate(total=Sum("total_minor")))
    return [
        ("Collections recorded",major(flows.get("collection"))),
        ("Refunds recorded",major(flows.get("refund"))),
        ("Provider clearing (ledger)",net("provider_clearing",True)),
        ("Buyer liability",net("buyer_liability")),
        ("Seller payable",net("seller_payable")),
        ("Errand payable",net("errand_payable")),
        ("Driver payable",net("delivery_payable")),
        ("Procurement advances",net("procurement_advance",True)),
        ("Platform revenue (synthetic)",net("platform_revenue")),
    ]
