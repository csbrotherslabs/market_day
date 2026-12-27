"""Synthetic internal read models and human-controlled case routing."""

import re
from datetime import timedelta
from types import MappingProxyType
from uuid import UUID
from django.db import transaction
from django.db.models import Count, F, Min, Q, OuterRef, Subquery
from django.utils import timezone
from core_app import (
    models as m,
    procurement,
    qa_inspection,
    quality_exceptions,
    logistics,
    procurement_spending,
    operations_policy,
)
from core_app.communications import support
from core_app.intelligence import quality, reports as intelligence, access
from core_app.payments import reports, reconciliation
from core_app.payments.authorization import require_finance
from . import personnel, buyer
from .context import require

DESKS = MappingProxyType(
    dict(
        orders="ORDER_READ",
        delivery="ORDER_DISPATCH",
        support="CASE_READ",
        procurement="PROCUREMENT_READ",
        quality="QA_READ",
        intelligence="PRICE_ADMIN",
        finance="FINANCE_READ",
        management="MARKET_READ",
    )
)
REPLIES = MappingProxyType(
    dict(
        ORDER=(
            "Please confirm which item or order step needs review.",
            "Order reference",
        ),
        QUALITY=(
            "Please identify the affected item and quantity.",
            "Item, quantity and optional product photograph",
        ),
        DELIVERY=(
            "We can check the delivery stage with the assigned team.",
            "Order reference and delivery issue",
        ),
        OTHER=(
            "Please describe the issue without sharing payment credentials.",
            "Order reference and issue type",
        ),
    )
)


def _staff(request, desk, market):
    require(type(desk) is str and desk in DESKS and type(market) is int)
    actor, grant = personnel._gate(request, "operations." + desk, False)
    require(grant.role == "ADMIN_STAFF" and grant.market_id == market)
    code = DESKS[desk]
    if desk == "finance":
        require_finance(actor, code, market)
    elif desk == "intelligence":
        access.require(actor, market, code)
    else:
        require(
            grant.capabilities.filter(code=code).exists()
            and operations_policy.at_market(actor, code, market)
        )
        if desk == "support":
            require(support.staff_markets(actor).filter(market_id=market).exists())
        if desk == "delivery":
            logistics.selected_market(actor, market)
    return actor


def _cases(actor, market):
    return (
        support.visible(actor, operations=True)
        .filter(market_id=market, order__market_id=market)
        .exclude(owner=actor)
    )


def _age(value):
    return (
        max(0, int((timezone.now() - value).total_seconds() // 60)) if value else None
    )


def _summary(actor, market, desk):
    if desk == "orders":
        active = m.Order.objects.filter(market_id=market).exclude(
            status__in=("CANCELLED", "DELIVERED")
        )
        return dict(
            active=active.count(),
            stages=list(
                active.values("status").annotate(count=Count("pk")).order_by("status")
            ),
            oldest_minutes=_age(active.aggregate(first=Min("created_at"))["first"]),
        )
    if desk == "delivery":
        result = logistics.summary(m.Market.objects.get(pk=market), 7)
        result["incidents_7d"] = m.DeliveryIncident.objects.filter(
            assignment__order__market_id=market,
            created_at__gte=timezone.now() - timedelta(days=7),
        ).count()
        return result
    if desk == "support":
        cases = _cases(actor, market).exclude(status="RESOLVED")
        return dict(
            unresolved=cases.count(),
            escalated=cases.filter(status="ESCALATED").count(),
            unassigned=cases.filter(assignee=None).count(),
            oldest_minutes=_age(cases.aggregate(t=Min("created_at"))["t"]),
        )
    if desk == "procurement":
        tasks = procurement.visible_tasks(actor, operations=True).filter(
            seller_order__order__market_id=market,
            seller_order__order__status__in=["CREATED", "SELLER_CONFIRMED", "DISPUTED"],
        )
        return dict(
            outstanding=tasks.count(),
            unassigned=tasks.filter(status="PENDING").count(),
            exceptions=m.ProcurementException.objects.filter(
                task__in=tasks, decision__isnull=True
            ).count(),
        )
    if desk == "quality":
        plans = qa_inspection.visible_plans(actor, operations=True).filter(
            order__market_id=market, order__status="QA_PENDING"
        )
        return dict(
            awaiting=plans.count(),
            accepted=plans.filter(latest_action="ACCEPT").count(),
        )
    if desk == "intelligence":
        return dict(observations_24h=list(quality.monitor(actor, market)))
    if desk == "finance":
        return dict(ledger=reports.market_summary(actor, market))
    require(desk == "management")
    return dict(
        active_stores=m.SellerStore.objects.filter(
            market_id=market, active=True, seller__active=True
        ).count()
    )


@transaction.atomic
def report(request, market, desks):
    require(
        type(desks) in (tuple, list)
        and 1 <= len(desks) <= len(DESKS)
        and all(type(d) is str for d in desks)
        and len(set(desks)) == len(desks)
    )
    sections = {
        desk: _summary(_staff(request, desk, market), market, desk) for desk in desks
    }
    return dict(market=market, as_of=timezone.now(), draft=True, sections=sections)


@transaction.atomic
def investigate(request, market, desk):
    actor = _staff(request, desk, market)
    if desk == "procurement":
        require(
            procurement_spending.scoped_markets(actor, "PROCUREMENT_EXCEPTION")
            .filter(market_id=market)
            .exists()
        )
        cases = m.ProcurementException.objects.filter(
            task__seller_order__order__market_id=market, decision__isnull=True
        )
        records = list(
            cases.order_by("-pk").values(
                "id",
                "kind",
                "task_id",
                "observed_quantity",
                "observed_unit",
                "line__order_item__qty_requested",
            )[:25]
        )
        receipts = m.ProcurementCommitment.objects.filter(
            authorization__assignment__task__seller_order__order__market_id=market,
            receipt__isnull=True,
        )
        return dict(
            discrepancies=records,
            awaiting_receipt=list(
                receipts.order_by("pk").values_list("pk", flat=True)[:25]
            ),
            next_step="Check original quantities and receipt evidence with an independent reviewer.",
        )
    if desk == "quality":
        require(
            quality_exceptions.review_markets(actor).filter(market_id=market).exists()
        )
        cases = quality_exceptions.visible(actor, operations=True).filter(
            observation__submission__plan__order__market_id=market
        )
        return dict(
            exceptions=list(
                cases.order_by("-pk").values(
                    "id",
                    "reason",
                    "observation__observed",
                    "observation__accepted",
                    "observation__line__requested",
                    "observation__line__unit",
                )[:25]
            ),
            next_step="Compare measurements and request independent quality review.",
        )
    if desk == "delivery":
        jobs = m.DeliveryAssignment.objects.filter(order__market_id=market)
        incidents = m.DeliveryIncident.objects.filter(assignment__in=jobs)
        alerts = m.AuditEvent.objects.filter(
            action="lumi.driver.incident", target_type="DeliveryAssignment"
        )
        from django.db.models.functions import Cast
        from django.db.models import CharField

        scoped = alerts.filter(
            target_id__in=jobs.annotate(ref=Cast("pk", CharField())).values("ref")
        )
        inconsistent = jobs.filter(
            Q(status="COMPLETED")
            & (~Q(order__status="DELIVERED") | Q(delivered_at__isnull=True))
            | Q(
                status="ACCEPTED",
                order__status="OUT_FOR_DELIVERY",
                picked_up_at__isnull=True,
            )
        )
        return dict(
            incidents=list(
                incidents.order_by("-pk").values("id", "reason", "kind")[:25]
            ),
            alerts=list(
                scoped.order_by("-pk").values("id", "reason", "created_at")[:25]
            ),
            discrepancies=list(
                inconsistent.order_by("pk").values_list("pk", flat=True)[:25]
            ),
            next_step="Verify custody and delivery records before contacting the assigned team.",
        )
    if desk == "finance":
        require_finance(actor, "FINANCE_RECONCILE", market)
        from core_app.payments.ledger import _mode

        _mode()
        runs = m.ReconciliationRun.objects.filter(
            market_id=market, successor__isnull=True
        ).order_by("-captured_at")[:10]
        rows = []
        for run in runs:
            require(reconciliation.fingerprint(run) == run.digest)
            rows.append(
                dict(
                    run=run.pk,
                    at=run.captured_at,
                    unmatched=sum(r["result"] != "matched" for r in run.results),
                )
            )
        return dict(
            reconciliation=rows,
            next_step="Refer unmatched evidence to the independent finance reviewer.",
        )
    require(
        desk == "management"
        and operations_policy.capability_grants(actor, "CATALOG_READ")
        .filter(scope="GLOBAL", source="APPROVED")
        .exists()
    )
    movement = m.StockMovement.objects.filter(product_id=OuterRef("pk")).order_by(
        "-revision"
    )
    rows = (
        m.Product.objects.filter(store__market_id=market)
        .annotate(
            last=Subquery(movement.values("after_qty")[:1]),
            revision=Subquery(movement.values("revision")[:1]),
        )
        .filter(
            ~Q(last=F("available_qty"))
            | ~Q(revision=F("stock_revision"))
            | Q(last__isnull=True, stock_revision__gt=0)
            | ~Q(store__seller=F("seller"))
        )
    )
    return dict(
        review=list(rows.order_by("pk").values_list("pk", flat=True)[:25]),
        next_step="Reconcile against seller stock history.",
    )


def _projection(case):
    return dict(
        case=case.pk,
        category=case.category,
        status=case.status,
        revision=case.revision,
        age_minutes=_age(case.created_at),
        inactive_minutes=_age(case.updated_at),
        assigned=case.assignee_id is not None,
    )


@transaction.atomic
def support_draft(request, conversation, order, text):
    require(type(text) is str and 0 < len(text.strip()) <= 500)
    user, market, _ = buyer._scope(request, conversation, "support")
    owned = buyer._owned(user, market, order)
    words = set(re.findall("[a-z]+", text.lower()))
    choices = [
        name
        for name, tokens in (
            ("cancel", {"cancel", "cancellation"}),
            ("damaged", {"damaged", "spoiled", "rotten"}),
            ("missing", {"missing", "short"}),
            ("incorrect", {"wrong", "incorrect"}),
        )
        if words & tokens
    ]
    category = (
        "DELIVERY" if words & {"delivery", "driver", "late", "delay"} else "OTHER"
    )
    if choices:
        category = "ORDER" if choices == ["cancel"] else "QUALITY"
    return dict(
        order=owned.pk,
        status=owned.status,
        category=category,
        clarify=len(choices) > 1,
        issue=choices[0] if len(choices) == 1 else None,
        evidence=REPLIES[category][1],
    )


@transaction.atomic
def case_status(request, conversation, case_id):
    user, market, _ = buyer._scope(request, conversation, "support")
    case = support.visible(user).filter(pk=case_id, market_id=market).first()
    require(case)
    return dict(_projection(case), order_status=case.order.status)


@transaction.atomic
def escalations(request, market):
    actor = _staff(request, "support", market)
    cases = (
        _cases(actor, market)
        .exclude(status="RESOLVED")
        .order_by("updated_at", "pk")[:50]
    )
    return [
        dict(
            _projection(c),
            mine=c.assignee_id == actor.pk,
            suggested_reply=REPLIES[c.category][0],
            evidence=REPLIES[c.category][1],
        )
        for c in cases
    ]


@transaction.atomic
def route_case(request, market, case_id, action, revision, key, *, confirmed=False):
    actor = _staff(request, "support", market)
    require(
        confirmed is True
        and action in ("TAKE", "ESCALATE")
        and type(key) is UUID
        and key.version == 4
    )
    case = (
        _cases(actor, market).select_for_update(of=("self",)).filter(pk=case_id).first()
    )
    require(
        case
        and case.revision == revision
        and (action == "TAKE" or case.assignee_id == actor.pk)
    )
    support.change(
        actor,
        case_id,
        action,
        revision=revision,
        key=key,
        body="Independent support review requested." if action == "ESCALATE" else "",
    )
    case.refresh_from_db()
    return _projection(case)


@transaction.atomic
def admin_reference(request, market, product, source="field"):
    actor = _staff(request, "intelligence", market)
    return dict(
        current=intelligence.current(actor, market, product, source),
        history=intelligence.history(actor, market, product, source, days=7),
    )
