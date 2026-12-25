"""Private, CSRF-protected finance dashboards. No HTTP payment execution."""
from datetime import timedelta, datetime, date, time, timezone as utc_zone
from uuid import UUID, uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, connection
from django.db.models import IntegerField, Func, F, Sum, OuterRef, Subquery, Case, When, BigIntegerField
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_GET
from core_app.decorators import role_required
from core_app.grants import actor_role, shopper_grants
from core_app.models import ReconciliationRun, PaymentIntent, FinancialAdjustment, SettlementBatch, MockDisbursement, SettlementLine, LedgerLine
from . import reconciliation as rec, reports
from .authorization import require_finance
from .checkout import enabled
from .mock import PaymentDenied


@login_required
@never_cache
@role_required(["ADMIN_STAFF"])
@require_http_methods(["GET","POST"])
def command(request):
    if not enabled() or connection.vendor!="postgresql":
        raise Http404
    markets=rec.allowed_markets(request.user)
    market_id=request.GET.get("market")
    if market_id is None:
        market=markets.first()
    elif market_id.isascii() and market_id.isdecimal() and len(market_id)<=18:
        market=get_object_or_404(markets,pk=int(market_id))
    else:
        raise Http404
    if not market:
        raise Http404
    require_finance(request.user,"FINANCE_READ",market.pk)
    can_capture=can_review=False
    for duty in ("FINANCE_RECONCILE","FINANCE_REVIEW"):
        try:
            require_finance(request.user,duty,market.pk)
        except PermissionDenied:
            continue
        if duty=="FINANCE_RECONCILE":
            can_capture=True
        else:
            can_review=True
    base=reverse("finance_command")+"?market="+str(market.pk)
    runs=ReconciliationRun.objects.filter(market=market).select_related("decision").order_by("-captured_at","-pk")
    if request.method=="POST":
        action=request.POST.get("action")
        try:
            if action in ("capture","followup"):
                if not can_capture:
                    raise PermissionDenied
                key=UUID(request.POST.get("key",""))
                prior=get_object_or_404(runs,pk=UUID(request.POST.get("run",""))) if action=="followup" else None
                if prior:
                    start,end=prior.window_start,prior.window_end
                elif request.POST.get("start") or request.POST.get("end"):
                    start=datetime.combine(date.fromisoformat(request.POST.get("start","")),time.min,tzinfo=utc_zone.utc)
                    end=datetime.combine(date.fromisoformat(request.POST.get("end","")),time.min,tzinfo=utc_zone.utc)
                else:
                    end=datetime.fromisoformat(request.POST.get("window_end",""))
                    start=end-timedelta(days=7)
                result=rec.capture(request.user,market.pk,start,end,key=key,predecessor_id=prior.pk if prior else None)
            elif action in ("close","investigate"):
                if not can_review:
                    raise PermissionDenied
                result=get_object_or_404(runs,pk=UUID(request.POST.get("run","")))
                rec.decide(request.user,result.pk,close=action=="close")
            else:
                raise PaymentDenied("Unsupported action")
        except (ValueError,PaymentDenied,IntegrityError):
            messages.error(request,"Action unavailable. Refresh the snapshot or investigate retained evidence.")
            return redirect(base)
        return redirect(base+"&run="+str(result.pk))
    try:
        selected=get_object_or_404(runs,pk=UUID(request.GET["run"])) if "run" in request.GET else runs.first()
    except ValueError:
        raise Http404
    result_page=Paginator(selected.results if selected else [],25).get_page(request.GET.get("result_page"))
    for row in result_page.object_list:
        row["label"]=row["result"].replace("_"," ").title()
        for source in ("internal","statement","ledger"):
            if row[source]:
                row[source]["display_amount"]=reports.major(row[source]["amount"])
    queue=request.GET.get("queue","collections")
    if queue not in ("collections","exceptions","instructions","transfers","payables","residual"):
        queue="collections"
    payable_rows=SettlementLine.objects.filter(batch__intent__order__market=market,batch__state="posted",
        kind__in=("seller","driver","errand","reimbursement"),transfer__isnull=True)
    balance=LedgerLine.objects.filter(journal__posted=True,account__market=market,account__code="buyer_liability",
        account__subject_ref=OuterRef("order__checkout_quote_id")).values("account_id").annotate(
        net=Sum(Case(When(side="C",then=F("amount_minor")),default=-F("amount_minor"),output_field=BigIntegerField()))).values("net")
    residual_rows=PaymentIntent.objects.filter(order__market=market,journal__posted=True).annotate(
        residual=Coalesce(Subquery(balance,output_field=BigIntegerField()),0,output_field=BigIntegerField())).filter(residual__gt=0)
    counts={"collections":PaymentIntent.objects.filter(order__market=market,state__in=("pending","uncertain","verified"),journal__isnull=True).count(),
            "exceptions":FinancialAdjustment.objects.filter(intent__order__market=market,state__in=FinancialAdjustment.ACTIVE).count(),
            "instructions":SettlementBatch.objects.filter(intent__order__market=market,state__in=("prepared","reviewed","approved"),journal__isnull=True).exclude(lines__transfer__journal__posted=True).distinct().count(),
            "transfers":MockDisbursement.objects.filter(line__batch__intent__order__market=market,journal__isnull=True).count(),
            "payables":payable_rows.count(),"residual":residual_rows.count()}
    if queue=="collections":
        q=PaymentIntent.objects.filter(order__market=market,state__in=("pending","uncertain","verified"),journal__isnull=True).values("order_id","state","amount_minor","created_at")
    elif queue=="exceptions":
        q=FinancialAdjustment.objects.filter(intent__order__market=market,state__in=FinancialAdjustment.ACTIVE).annotate(order_id=F("intent__order_id")).values("order_id","state","amount_minor","created_at")
    elif queue=="instructions":
        q=SettlementBatch.objects.filter(intent__order__market=market,state__in=("prepared","reviewed","approved"),journal__isnull=True).exclude(lines__transfer__journal__posted=True).annotate(order_id=F("intent__order_id"),amount_minor=F("total_minor")).values("order_id","state","amount_minor","created_at")
    elif queue=="transfers":
        q=MockDisbursement.objects.filter(line__batch__intent__order__market=market,journal__isnull=True).annotate(order_id=F("line__batch__intent__order_id"),state=F("status")).values("order_id","state","amount_minor","created_at")
    elif queue=="payables":
        from django.db.models import Value, CharField
        q=payable_rows.annotate(order_id=F("batch__intent__order_id"),state=Value("Awaiting transfer",output_field=CharField()),created_at=F("batch__created_at")).values("order_id","state","amount_minor","created_at")
    else:
        from django.db.models import Value, CharField
        q=residual_rows.annotate(state_label=Value("Unallocated liability",output_field=CharField())).values("order_id","created_at",amount=F("residual"),label=F("state_label"))
    queue_page=Paginator(q.order_by("-created_at","-pk"),15).get_page(request.GET.get("queue_page"))
    for item in queue_page:
        item["amount"]=reports.major(item.get("amount_minor",item.get("amount")))
        item["state"]=item.get("label",item.get("state"))
    return render(request,"adminops_app/finance.html",{"market":market,"markets":markets,"summary":reports.market_summary(request.user,market.pk),
        "runs":Paginator(runs.defer("internal","statement","ledger","results").annotate(result_count=Func("results",function="jsonb_array_length",output_field=IntegerField())),15).get_page(request.GET.get("page")),"selected":selected,
        "result_page":result_page,"queue_page":queue_page,"queue":queue,"key":uuid4(),"window_end":timezone.now().isoformat(),"can_capture":can_capture,"can_review":can_review,"counts":counts,
        "issue_count":sum(r["result"] not in rec.MATCHED for r in selected.results) if selected else 0})


@login_required
@never_cache
@require_GET
def statements(request):
    if not enabled() or connection.vendor!="postgresql":
        raise Http404
    role="BUYER" if request.GET.get("view")=="buyer" else actor_role(request.user)
    if role not in ("BUYER","SELLER","ERRAND","DRIVER") or (role=="BUYER" and not shopper_grants(request.user).exists()):
        raise PermissionDenied
    request.user._workspace_context=role
    rows=reports.participant_statement(request.user,role.lower())
    page=Paginator(rows,20).get_page(request.GET.get("page"))
    entries=[]
    for row in page:
        if role=="BUYER":
            refunded=row.refunded_minor or 0
            entries.append({"order":row.order_id,"kind":"Collection receipt","amount":reports.major(row.amount_minor),
                "status":"Recorded synthetic collection","date":row.journal.created_at,"receipt":row.journal_id,
                "refund":reports.major(refunded)})
        else:
            entries.append({"order":row.batch.intent.order_id,"kind":row.kind.title(),"amount":reports.major(row.amount_minor),
                "status":reports.line_status(row),"date":row.batch.created_at})
    return render(request,"core_app/financial_statements.html",{"entries":entries,"page":page,"role":role})
