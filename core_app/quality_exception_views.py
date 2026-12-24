"""Scoped exception queues, immutable review and private evidence retrieval."""
import hashlib
from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from core_app import quality_exceptions as exceptions, qa_inspection as qa
from core_app.qa_inspection_views import access
from core_app.models import QualityExceptionPhoto, QualityException


def _access(request,operations):
    denied=access(request,operations)
    if not denied and operations and not exceptions.review_markets(request.user).exists():
        raise PermissionDenied("Quality review unavailable.")
    return denied


def _rows(user,operations):
    return exceptions.visible(user,operations=operations).select_related(
        "observation__line__order_item","observation__submission__plan__order__market",
        "review__reviewer","review__inspector","review__reinspection")


@login_required
@never_cache
@require_GET
def queue(request,operations=False):
    denied=_access(request,operations)
    if denied:
        return denied
    from core_app.fulfillment_workspace import page_for
    stages=(("review","Awaiting review","clipboard-check",Q(review__isnull=True)),
        ("followup","Awaiting reinspection","magnifying-glass",Q(review__decision="REINSPECT",review__reinspection__isnull=True)),
        ("retained","Reviewed hold","shield",Q(review__isnull=False) & ~Q(review__decision="REINSPECT",review__reinspection__isnull=True)))
    context=page_for(_rows(request.user,operations),request,stages,order_path="observation__submission__plan__order_id",
        market_path="observation__submission__plan__order__market__name")
    from core_app import custody
    return render(request,"core_app/quality_exception_queue.html",{**context,"operations":operations,"can_review":operations,"can_custody":operations and custody.ops_grants(request.user).exists()})


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def detail(request,case_id,operations=False):
    denied=_access(request,operations)
    if denied:
        return denied
    case=get_object_or_404(_rows(request.user,operations),pk=case_id)
    b=case.observation;line=b.line;order=b.submission.plan.order
    review=getattr(case,"review",None)
    url="qa_exception_ops_detail" if operations else "qa_exception_detail"
    if request.method=="POST":
        try:
            if request.FILES:
                raise ValidationError("No additional upload accepted here.")
            if operations:
                decision=request.POST.get("decision")
                worker=int(request.POST.get("worker","")) if decision=="REINSPECT" else None
                exceptions.review(request.user,case.pk,decision=decision,notes=request.POST.get("notes",""),
                    key=request.POST.get("key"),worker_id=worker)
            else:
                row=(line.pk,line.unit,request.POST.get("observed"),request.POST.get("accepted"),
                    request.POST.get("condition"),request.POST.get("identity")=="yes",request.POST.get("packaging")=="yes")
                exceptions.reinspect(request.user,case.pk,row=row,reason=request.POST.get("reason","UNSPECIFIED"),
                    notes=request.POST.get("notes",""),key=request.POST.get("key"))
            messages.success(request,"Evidence recorded; fulfillment remains on hold.")
        except (ValidationError,ValueError) as exc:
            messages.error(request,str(exc))
        return redirect(url,case_id=case.pk)
    workers=[]
    if operations and not review:
        candidates=User.objects.filter(is_active=True,role_grants__role="QA",role_grants__market=order.market,
            role_grants__source="APPROVED",role_grants__status="ACTIVE",qaprofile__active=True).exclude(
                pk__in=(request.user.pk,b.submission.inspector_id)).distinct().order_by("username")[:100]
        workers=[u for u in candidates if qa.worker_eligible(u,order)]
    return render(request,"core_app/quality_exception_detail.html",{"case":case,"line":line,"order":order,
        "operations":operations,"review":review,"workers":workers,"key":uuid4(),"reasons":QualityException.REASONS,
        "has_photo":QualityExceptionPhoto.objects.filter(exception=case).exists(),
        "can_reinspect":not operations and review and review.inspector_id==request.user.pk and not hasattr(review,"reinspection")})


@login_required
@never_cache
@require_GET
def photo(request,case_id,operations=False):
    denied=_access(request,operations)
    if denied:
        return denied
    case=get_object_or_404(exceptions.visible(request.user,operations=operations),pk=case_id)
    evidence=get_object_or_404(QualityExceptionPhoto,exception=case)
    data=bytes(evidence.image_webp)
    if not 12<=len(data)<=1048576 or hashlib.sha256(data).hexdigest()!=evidence.sha256:
        raise Http404("Evidence unavailable.")
    response=HttpResponse(data,content_type="image/webp")
    response["X-Content-Type-Options"]="nosniff"
    response["Content-Disposition"]='inline; filename="quality-evidence.webp"'
    return response
