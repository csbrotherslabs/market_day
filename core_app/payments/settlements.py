"""MD9.E: synthetic, evidence-bound obligations and separately verified transfers."""
from uuid import UUID
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.models import F, Sum
from django.utils import timezone
from core_app.grants import lock_actor
from core_app.models import (Order, SettlementPolicy, PayoutDestination, SettlementBatch as Batch,
    SettlementLine as Line, MockDisbursement as Transfer, MockCollection, MockRefund,
    ProcurementAuthorization, ProcurementAssignment, DeliveryAssignment, CustodyDispatch, Market)
from core_app import procurement_handoff, packaging
from .authorization import require_finance
from .ledger import Approvals, _mode, _lock_scope, _write
from .ledger_types import Code, Entry, Kind, Side, SHARED
from .money import to_minor_units, from_minor_units
from .mock import PaymentDenied
from .adjustments import financial_hold

PAYABLE = {"seller": Code.SELLER_PAYABLE, "reimbursement": Code.ERRAND_PAYABLE,
           "errand": Code.ERRAND_PAYABLE, "driver": Code.DELIVERY_PAYABLE}


@transaction.atomic
def register_policy(market_id, approvals, *, commission_bps, errand_minor, driver_minor):
    _mode()
    market, ids = _lock_scope(market_id, approvals)
    if type(commission_bps) is not int or not 0 <= commission_bps <= 10000:
        raise PaymentDenied("Explicit valid synthetic commission required")
    from_minor_units(errand_minor)
    from_minor_units(driver_minor)
    previous = SettlementPolicy.objects.filter(market=market).order_by("-revision").first()
    return SettlementPolicy.objects.create(market=market, revision=1 if not previous else previous.revision+1,
        commission_bps=commission_bps, errand_minor=errand_minor, driver_minor=driver_minor,
        prepared_by_id=ids[0], reviewed_by_id=ids[1], authorized_by_id=ids[2])


@transaction.atomic
def register_destination(actor, market_id, beneficiary_id, role):
    _mode()
    lock_actor(actor)
    require_finance(actor, "FINANCE_REVIEW", market_id)
    if actor.pk == beneficiary_id or role not in ("seller", "errand", "driver") or not User.objects.filter(pk=beneficiary_id,is_active=True).exists():
        raise PermissionDenied("Independent synthetic destination verification required")
    Market.objects.select_for_update().get(pk=market_id)
    row, _ = PayoutDestination.objects.get_or_create(market_id=market_id,beneficiary_id=beneficiary_id,
        role=role,revoked_at=None,defaults={"verified_by":actor})
    return row


@transaction.atomic
def revoke_destination(actor, destination_id):
    _mode()
    lock_actor(actor)
    dest = PayoutDestination.objects.select_for_update().get(pk=destination_id)
    require_finance(actor,"FINANCE_REVIEW",dest.market_id)
    if actor.pk == dest.beneficiary_id:
        raise PermissionDenied("Independent destination review required")
    if not dest.revoked_at:
        dest.revoked_at, dest.revoked_by = timezone.now(), actor
        dest.save(update_fields=["revoked_at","revoked_by"])
    return dest


def _independent(actor, order):
    if (actor.pk == order.buyer_id or order.items.filter(seller__user_id=actor.pk).exists()
        or ProcurementAssignment.objects.filter(task__seller_order__order=order,worker=actor).exists()
        or DeliveryAssignment.objects.filter(order=order,driver=actor).exists()):
        raise PermissionDenied("Finance actors cannot be order beneficiaries")


def _intent(order):
    intent = order.payment_intents.filter(state="verified",journal__posted=True).first()
    if not intent or order.financial_version != 1 or financial_hold(order):
        raise PaymentDenied("Verified funding and absence of unresolved financial exceptions required")
    return intent


def _net(intent):
    return intent.amount_minor - (intent.adjustments.filter(state="confirmed").aggregate(s=Sum("amount_minor"))["s"] or 0)


def _destination(order, beneficiary, role):
    dest = PayoutDestination.objects.filter(market_id=order.market_id,beneficiary_id=beneficiary,role=role,
        revoked_at=None,beneficiary__is_active=True).first()
    if not dest:
        raise PaymentDenied("Verified synthetic destination required")
    return dest.pk


def _transfer_batch(auth, purpose):
    return Batch.objects.filter(authorization=auth,purpose=purpose).first()


def _confirmed(batch):
    return bool(batch and Transfer.objects.filter(line__batch=batch,status="succeeded",journal__posted=True).exists())


def _receipts(auth):
    commitments = list(auth.commitments.select_related("receipt__review").defer("receipt__image_webp"))
    if any(not getattr(c,"receipt",None) or getattr(getattr(c.receipt,"review",None),"decision",None)!="VERIFIED"
           or c.receipt.amount > c.amount for c in commitments):
        raise PaymentDenied("All original commitments require independent receipt verification")
    return sum(to_minor_units(c.receipt.amount) for c in commitments)


def _terms(order, intent, policy, purpose, authorization=None, amount=None):
    rows = []
    def add(kind, minor, beneficiary=None, role=None, **evidence):
        if minor:
            from_minor_units(minor)
            rows.append(dict(kind=kind,amount_minor=minor,beneficiary_id=beneficiary,
                destination_id=_destination(order,beneficiary,role) if beneficiary else None,**evidence))
    if purpose in ("advance","return"):
        auth = authorization
        if not auth or auth.assignment.task.seller_order.order_id != order.pk or order.procurement_version!=1:
            raise PaymentDenied("Original procurement authorization required")
        worker = auth.assignment.worker_id
        if purpose == "advance":
            if (order.status not in ("CREATED","SELLER_CONFIRMED") or auth.assignment.status!="ACCEPTED"
                or auth.assignment.closed_at or hasattr(auth,"revocation") or auth.expires_at<=timezone.now()
                or auth.commitments.exists() or _transfer_batch(auth,"return")):
                raise PaymentDenied("Only current unspent approved procurement may receive an advance")
            from_minor_units(amount)
            if not 0 < amount <= min(to_minor_units(auth.ceiling),to_minor_units(auth.assignment.task.seller_order.subtotal)):
                raise PaymentDenied("Advance exceeds original approved ceiling")
            others = intent.settlement_batches.filter(purpose="advance").exclude(authorization=auth).exclude(state="rejected").aggregate(s=Sum("total_minor"))["s"] or 0
            if others+amount > _net(intent):
                raise PaymentDenied("Advance exceeds available synthetic collection")
        else:
            advance = _transfer_batch(auth,"advance")
            if not _confirmed(advance) or order.status not in ("DELIVERED","QA_PENDING","QA_APPROVED","DRIVER_PENDING_ASSIGNMENT","DRIVER_ASSIGNED","OUT_FOR_DELIVERY"):
                raise PaymentDenied("Confirmed advance and completed custody evidence required")
            if not procurement_handoff.handoff_ready(auth.assignment.task):
                raise PaymentDenied("Verified original procurement handoff required")
            amount = advance.total_minor - _receipts(auth)
            if amount <= 0:
                raise PaymentDenied("No unused advance to return")
        add(purpose,amount,worker,"errand",authorization_id=auth.pk)
        return rows
    if purpose!="settlement" or authorization is not None:
        raise PaymentDenied("Unsupported settlement purpose")
    if order.status!="DELIVERED" or not order.items.exists() or order.items.filter(
            qty_approved__isnull=True).exists() or order.items.exclude(qty_approved=F("qty_requested")).exists():
        raise PaymentDenied("Full original delivered quantities required")
    qa = getattr(order,"qareport",None)
    delivery = getattr(order,"deliveryassignment",None)
    if (not qa or qa.result!="APPROVED" or not qa.packed_at or not delivery or delivery.status!="COMPLETED"
        or not delivery.delivered_at or not delivery.handoff_recipient or not hasattr(delivery,"private_proof")):
        raise PaymentDenied("Verified QA, packing and completed delivery proof required")
    if order.fulfillment_version and (not packaging.released(order) or not CustodyDispatch.objects.filter(
        assignment=delivery,version=delivery.dispatch_version,driver=delivery.driver,receipt__isnull=False,issue__isnull=True).exists()):
        raise PaymentDenied("Complete custody evidence required")
    groups=list(order.seller_orders.select_related("seller"))
    from core_app.seller_orders import groups_consistent
    if not groups or not groups_consistent(order,groups,list(order.items.all())) or any(g.stage!="READY" for g in groups):
        raise PaymentDenied("Original seller group snapshots required")
    if order.procurement_version:
        if not procurement_handoff.order_ready(order):
            raise PaymentDenied("Verified procurement handoffs required")
        for group in groups:
            task=group.procurement_task
            auth=ProcurementAuthorization.objects.get(assignment=task.handoff.assignment)
            spend=_receipts(auth)
            if not 0 < spend <= to_minor_units(group.subtotal):
                raise PaymentDenied("Verified spend above original merchandise is held for exception review")
            advance=_transfer_batch(auth,"advance")
            used=0
            if advance and advance.state!="rejected":
                if not _confirmed(advance):
                    raise PaymentDenied("Unresolved procurement advance")
                used=min(advance.total_minor,spend)
                unused=advance.total_minor-used
                if unused:
                    returned=_transfer_batch(auth,"return")
                    if not _confirmed(returned) or returned.total_minor!=unused:
                        raise PaymentDenied("Unused procurement advance must be returned")
            add("offset",used,authorization_id=auth.pk)
            add("reimbursement",spend-used,auth.assignment.worker_id,"errand",authorization_id=auth.pk)
            add("errand",policy.errand_minor,auth.assignment.worker_id,"errand",authorization_id=auth.pk)
    else:
        for group in groups:
            gross=to_minor_units(group.subtotal)
            fee=(gross*policy.commission_bps+5000)//10000
            add("seller",gross-fee,group.seller.user_id,"seller",seller_order_id=group.pk)
            add("fee",fee,seller_order_id=group.pk)
    if sum(r["amount_minor"] for r in rows if r["kind"]=="errand")+policy.driver_minor > to_minor_units(order.delivery_fee):
        raise PaymentDenied("Compensation exceeds quoted delivery fee")
    add("driver",policy.driver_minor,delivery.driver_id,"driver",delivery_id=delivery.pk)
    if not rows or len(rows)>100 or sum(r["amount_minor"] for r in rows)>_net(intent):
        raise PaymentDenied("Settlement exceeds verified unrefunded funding or line limit")
    return rows


def _order(actor, order_id, duty):
    lock_actor(actor)
    order=Order.objects.select_for_update().get(pk=order_id)
    _independent(actor,order)
    require_finance(actor,duty,order.market_id)
    return order


@transaction.atomic
def prepare(actor, order_id, policy_id, *, key, purpose="settlement", authorization_id=None, amount_minor=None):
    _mode()
    if not isinstance(key,UUID) or not key.int:
        raise PaymentDenied("Opaque request key required")
    order=_order(actor,order_id,"FINANCE_PREPARE")
    intent=_intent(order)
    policy=SettlementPolicy.objects.get(pk=policy_id,market_id=order.market_id)
    prior=Batch.objects.filter(key=key).first()
    if prior:
        if (prior.intent_id,prior.policy_id,prior.purpose,prior.authorization_id,prior.prepared_by_id)!=(intent.pk,policy.pk,purpose,authorization_id,actor.pk) or (purpose=="advance" and prior.total_minor!=amount_minor):
            raise PaymentDenied("Settlement replay conflict")
        return prior
    if (purpose=="settlement" and intent.settlement_batches.filter(purpose=purpose).exists()) or (authorization_id and Batch.objects.filter(authorization_id=authorization_id,purpose=purpose).exists()):
        raise PaymentDenied("Existing retained settlement instruction")
    auth=ProcurementAuthorization.objects.get(pk=authorization_id) if authorization_id else None
    rows=_terms(order,intent,policy,purpose,auth,amount_minor)
    batch=Batch.objects.create(key=key,intent=intent,policy=policy,purpose=purpose,authorization=auth,
        prepared_by=actor,total_minor=sum(r["amount_minor"] for r in rows),line_count=len(rows))
    Line.objects.bulk_create([Line(batch=batch,**r) for r in rows])
    return batch


def _locked(actor,batch_id,duty):
    order=_order(actor,Batch.objects.values_list("intent__order_id",flat=True).get(pk=batch_id),duty)
    return order,Batch.objects.select_for_update().get(pk=batch_id)


@transaction.atomic
def review(actor,batch_id,*,approve=True):
    _mode()
    _,b=_locked(actor,batch_id,"FINANCE_REVIEW")
    if type(approve) is not bool or actor.pk==b.prepared_by_id:
        raise PermissionDenied("Independent review required")
    if b.state!="prepared":
        raise PaymentDenied("Review unavailable")
    b.state,b.reviewed_by,b.reviewed_at=("reviewed" if approve else "rejected"),actor,timezone.now()
    b.save(update_fields=["state","reviewed_by","reviewed_at"])
    return b


@transaction.atomic
def authorize(actor,batch_id,*,approve=True):
    _mode()
    _,b=_locked(actor,batch_id,"FINANCE_AUTHORIZE")
    if type(approve) is not bool or actor.pk in (b.prepared_by_id,b.reviewed_by_id):
        raise PermissionDenied("Independent authorization required")
    if b.state!="reviewed":
        raise PaymentDenied("Authorization unavailable")
    b.state,b.authorized_by,b.authorized_at=("approved" if approve else "rejected"),actor,timezone.now()
    b.save(update_fields=["state","authorized_by","authorized_at"])
    return b


def _execution(batch_id,approvals):
    if type(approvals) is not Approvals:
        raise PermissionDenied("Recorded approvals required")
    ids=[a.pk for a in (approvals.preparer,approvals.reviewer,approvals.authorizer)]
    list(User.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    order=Order.objects.select_for_update().get(pk=Batch.objects.values_list("intent__order_id",flat=True).get(pk=batch_id))
    batch=Batch.objects.select_for_update().get(pk=batch_id)
    if ids!=[batch.prepared_by_id,batch.reviewed_by_id,batch.authorized_by_id]:
        raise PermissionDenied("Recorded approvals required")
    for actor in (approvals.preparer,approvals.reviewer,approvals.authorizer):
        _independent(actor,order)
    market,ids=_lock_scope(order.market_id,approvals)
    _intent(order)
    return order,batch,market,ids


def _recheck(order,batch):
    fields=("kind","amount_minor","beneficiary_id","destination_id","seller_order_id","authorization_id","delivery_id")
    expected=_terms(order,batch.intent,batch.policy,batch.purpose,batch.authorization,batch.total_minor)
    if sorted((tuple(str(r.get(f)) for f in fields) for r in expected)) != sorted(
            tuple(str(r[f]) for f in fields) for r in batch.lines.values(*fields)):
        raise PaymentDenied("Original settlement terms changed; hold for reconciliation")


@transaction.atomic
def post(batch_id,approvals):
    _mode()
    order,b,market,ids=_execution(batch_id,approvals)
    if b.state=="posted":
        return b
    if b.state!="approved" or b.purpose!="settlement":
        raise PaymentDenied("Approved settlement required")
    _recheck(order,b)
    entries=[Entry(Code.BUYER_LIABILITY,order.checkout_quote_id,Side.DEBIT,b.total_minor)]
    fee=0
    for line in b.lines.select_related("authorization"):
        if line.kind=="fee":
            fee+=line.amount_minor
        else:
            code,subject=(Code.PROCUREMENT_ADVANCE,line.authorization.key) if line.kind=="offset" else (PAYABLE[line.kind],line.pk)
            entries.append(Entry(code,subject,Side.CREDIT,line.amount_minor))
    if fee:
        entries.append(Entry(Code.PLATFORM_REVENUE,SHARED,Side.CREDIT,fee))
    b.journal=_write(market,ids,kind=Kind.SETTLEMENT,subject=order.checkout_quote_id,key=b.pk,evidence=b.pk,
        source=b.intent.journal_id,entries=entries)
    b.state="posted"
    b.save(update_fields=["state","journal"])
    return b


@transaction.atomic
def submit(line_id,approvals,*,scenario="succeeded"):
    _mode()
    order,b,_,_=_execution(Line.objects.values_list("batch_id",flat=True).get(pk=line_id),approvals)
    line=Line.objects.select_related("destination").get(pk=line_id)
    prior=Transfer.objects.filter(line=line).first()
    if prior:
        return prior
    if (not line.destination_id or line.destination.revoked_at or not line.destination.beneficiary.is_active
        or scenario not in ("pending","unknown","succeeded","failed") or b.state!=("posted" if b.purpose=="settlement" else "approved")):
        raise PaymentDenied("Approved payable and active synthetic destination required")
    if b.purpose!="settlement":
        _recheck(order,b)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(9030047)")
    if MockCollection.objects.count()+MockRefund.objects.count()+Transfer.objects.count()>=settings.MD9_PAYMENT.attempt_limit:
        raise PaymentDenied("Synthetic provider attempt ceiling reached")
    return Transfer.objects.create(line=line,reference=f"mock-transfer-{line.pk.hex}",destination_ref=line.destination_id,
        amount_minor=line.amount_minor,status=scenario)


@transaction.atomic
def resolve_mock(line_id,status):
    _mode()
    row=Transfer.objects.select_for_update().get(line_id=line_id)
    if row.status==status:
        return row
    if row.status not in ("unknown","pending") or status not in ("succeeded","failed"):
        raise PaymentDenied("Synthetic transfer result is final")
    row.status=status
    row.save(update_fields=["status"])
    return row


@transaction.atomic
def verify(line_id,approvals):
    _mode()
    order,b,market,ids=_execution(Line.objects.values_list("batch_id",flat=True).get(pk=line_id),approvals)
    row=Transfer.objects.select_for_update(of=("self",)).select_related("line__authorization").get(line_id=line_id)
    if row.journal_id or row.status!="succeeded":
        return row
    line=row.line
    if b.purpose=="settlement":
        kind,code,subject,source=Kind.PAYOUT,PAYABLE[line.kind],line.pk,b.journal_id
    else:
        kind,code,subject,source=Kind(b.purpose),Code.PROCUREMENT_ADVANCE,line.authorization.key,b.intent.journal_id
    debit,credit=(Side.DEBIT,Side.CREDIT) if kind!=Kind.RETURN else (Side.CREDIT,Side.DEBIT)
    row.journal=_write(market,ids,kind=kind,subject=order.checkout_quote_id,key=line.pk,evidence=line.pk,source=source,
        entries=[Entry(code,subject,debit,line.amount_minor),Entry(Code.PROVIDER_CLEARING,SHARED,credit,line.amount_minor)])
    row.save(update_fields=["journal"])
    from .financial_notices import capture
    capture(row.journal,line.beneficiary_id)
    return row


def refund_available(intent, amount):
    # Conservative until reconciliation handles already-allocated and/or advanced cash.
    return not intent.settlement_batches.exclude(state="rejected").exists()
