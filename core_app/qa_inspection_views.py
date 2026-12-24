"""Private, bounded foundational inspection workspace; no photo input in B."""
from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_GET
from core_app import qa_inspection as inspection, quality_exceptions as exceptions
from core_app.grants import actor_role
from core_app.staff_mfa import mfa_satisfied
from core_app.auth_security import email_verified


def access(request, operations):
    inspection._require()
    role="ADMIN_STAFF" if operations else "QA"
    if actor_role(request.user)!=role or not email_verified(request.user):
        raise PermissionDenied("Inspection unavailable.")
    if not mfa_satisfied(request.user):
        return redirect("staff_mfa")
    if operations and not inspection.ops_markets(request.user).exists():
        raise PermissionDenied("Inspection unavailable.")


@login_required
@never_cache
@require_GET
def queue(request, operations=False):
    denied=access(request,operations)
    if denied:
        return denied
    from core_app import fulfillment_workspace as workspace, custody
    context=workspace.inspection_queue(request.user,request,operations)
    context.update(operations=operations,can_review=operations and exceptions.review_markets(request.user).exists(),
        can_custody=not operations or custody.ops_grants(request.user).exists())
    return render(request,"core_app/inspection_queue.html",context)


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def detail(request,plan_id,operations=False):
    denied=access(request,operations)
    if denied:
        return denied
    plan=get_object_or_404(inspection.visible_plans(request.user,operations=operations).select_related("order__market"),pk=plan_id)
    lines=list(plan.lines.select_related("order_item__product__catalog").order_by("pk"))
    latest=plan.events.order_by("-revision").first()
    url="qa_inspection_ops_detail" if operations else "qa_inspection_detail"
    if request.method=="POST":
        action=request.POST.get("action")
        try:
            if action not in (("ASSIGN","WITHDRAW") if operations else ("ACCEPT","SUBMIT")) or (request.FILES and action!="SUBMIT"):
                raise PermissionDenied("Action unavailable.")
            revision=int(request.POST.get("revision",""))
            key=request.POST.get("key")
            if action=="SUBMIT":
                rows=[(line.pk,line.unit,request.POST.get(f"observed_{line.pk}"),request.POST.get(f"accepted_{line.pk}"),
                    request.POST.get(f"condition_{line.pk}"),request.POST.get(f"identity_{line.pk}")=="yes",
                    request.POST.get(f"packaging_{line.pk}")=="yes") for line in lines]
                reasons={line.pk:request.POST[f"reason_{line.pk}"] for line in lines
                         if request.POST.get(f"reason_{line.pk}") not in (None,"","UNSPECIFIED")}
                allowed={f"photo_{line.pk}":line.pk for line in lines}
                if set(request.FILES)-set(allowed) or any(len(v)!=1 for _,v in request.FILES.lists()):
                    raise ValidationError("Unexpected or duplicate photo.")
                photos={allowed[name]:upload for name,upload in request.FILES.items()}
                inspection.submit(request.user,plan.pk,revision=revision,key=key,rows=rows,notes=request.POST.get("notes",""),reasons=reasons,photos=photos)
            else:
                worker=int(request.POST.get("worker","")) if action=="ASSIGN" else None
                inspection.command(request.user,plan.pk,action,revision=revision,key=key,worker_id=worker)
            messages.success(request,"Inspection evidence recorded.")
        except (ValidationError,ValueError) as exc:
            messages.error(request,str(exc))
        return redirect(url,plan_id=plan.pk)
    can_write=operations and inspection.ops_markets(request.user,write=True).filter(market_id=plan.order.market_id).exists()
    workers=[]
    if can_write and plan.order.status=="QA_PENDING" and (not latest or latest.action=="WITHDRAW"):
        candidates=User.objects.filter(is_active=True,role_grants__role="QA",role_grants__market=plan.order.market,
            role_grants__source="APPROVED",role_grants__status="ACTIVE",qaprofile__active=True).distinct().order_by("username")[:100]
        workers=[u for u in candidates if u.pk!=request.user.pk and inspection.worker_eligible(u,plan.order)]
    submission=getattr(plan,"submission",None)
    return render(request,"core_app/inspection_detail.html",{"plan":plan,"lines":lines,"latest":latest,"operations":operations,
        "can_write":can_write,"workers":workers,"submission":submission,"observations":submission.observations.select_related("line__order_item__product__catalog","quality_exception") if submission else [],
        "key":uuid4(),"revision":latest.revision if latest else 0,"can_review":operations and exceptions.review_markets(request.user).filter(market_id=plan.order.market_id).exists()})
