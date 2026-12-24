"""Private, no-cache handoff screens. Scanners enter plain UUID text."""
from uuid import uuid4
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_GET
from django.contrib.auth.models import User
from django.contrib import messages
from core_app import custody
from core_app.models import Order, PackageRelease
from core_app.procurement_handoff import qa_actor
from core_app.grants import actor_role
from core_app import fulfillment_workspace as workspace
from core_app.qa_inspection_views import access


@login_required
@never_cache
@require_GET
def queue(request,role):
    if not custody.enabled():
        raise PermissionDenied("Custody unavailable.")
    if role=="OPS" and not custody.ops_grants(request.user).exists():
        raise PermissionDenied("Custody unavailable.")
    if role=="QA":
        denied=access(request,False)
        if denied:return denied
    if role=="DRIVER" and actor_role(request.user)!="DRIVER":
        raise PermissionDenied("Custody unavailable.")
    context=workspace.custody_queue(request.user,request,role)
    return render(request,"core_app/custody_queue.html",{**context,"role":role})


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def detail(request,order_id,role):
    user=request.user
    order=Order.objects.filter(pk=order_id,fulfillment_version=1).first()
    if not order:raise PermissionDenied("Custody unavailable.")
    d=custody.current(order)
    if role=="OPS":
        allowed=custody.ops_grants(user).filter(market_id=order.market_id).exists()
    elif role=="QA":
        allowed=d and d.release.actor_id==user.pk and qa_actor(user,order)
    else:
        allowed=d and d.driver_id==user.pk and custody.driver_authorized(user,order)
    if not allowed:raise PermissionDenied("Custody unavailable.")
    if request.method=="POST":
        data=request.POST
        try:
            if role=="OPS" and data.get("action")=="dispatch":
                custody.dispatch(user,order.pk,driver_id=int(data["driver"]),revision=int(data["revision"]),key=data["key"])
            elif d and role=="DRIVER" and data.get("action") in ("accept","decline"):
                custody.decide(user,d.pk,version=int(data["version"]),accepted=data["action"]=="accept",reason=data.get("reason",""),notes=data.get("notes",""),key=data["key"])
            elif d and role in ("QA","DRIVER") and data.get("action")==("offer" if role=="QA" else "receive"):
                rows=list(zip(data.getlist("identifier"),data.getlist("seal"),[x=="yes" for x in data.getlist("condition")],strict=True))
                custody.handoff(user,d.pk,version=int(data["version"]),rows=rows,key=data["key"],receive=role=="DRIVER")
            elif d and role=="DRIVER" and data.get("action")=="issue":
                custody.issue(user,d.pk,version=int(data["version"]),reason=data["reason"],identifier=data.get("identifier"),notes=data.get("notes",""),key=data["key"])
            else:raise ValidationError("Action unavailable.")
        except (ValidationError,ValueError,KeyError,IntegrityError):
            messages.error(request,"Custody action rejected. Verify current assignment, authorization and package details.")
        else:messages.success(request,"Custody evidence recorded.")
        return redirect("custody_"+role.lower(),order_id=order.pk)
    release=PackageRelease.objects.filter(submission__plan__order=order).first()
    drivers=User.objects.none()
    if role=="OPS" and order.status=="DRIVER_PENDING_ASSIGNMENT" and release and release.actor_id!=user.pk:
        drivers=User.objects.filter(pk__in=custody.driver_applications().filter(market_id=order.market_id,user__driverprofile__available=True).values("user_id")).exclude(pk__in=[user.pk,release.actor_id]).order_by("username")
    packages=list(release.manifest.packages.order_by("position").only("position","kind")) if release else []
    history=Paginator(d.assignment.custody_dispatches.select_related("driver","decision","offer","receipt","issue").order_by("-version"),20).get_page(request.GET.get("history_page")) if d and role=="OPS" else []
    status=d.assignment.status if d else ""
    return render(request,"core_app/custody_detail.html",{"order":order,"dispatch":d,"role":role,"drivers":drivers[:50],
        "packages":packages,"history":history,"key":uuid4(),"package_count":len(packages),"has_release":bool(release),"can_decide":role=="DRIVER" and status=="ASSIGNED" and order.status=="DRIVER_ASSIGNED",
        "can_verify":bool(d and status=="ACCEPTED" and order.status=="DRIVER_ASSIGNED" and not d.assignment.picked_up_at and
                          ((role=="QA" and not hasattr(d,"offer")) or (role=="DRIVER" and hasattr(d,"offer")))),
        "can_issue":role=="DRIVER" and status=="ACCEPTED" and order.status in ("DRIVER_ASSIGNED","OUT_FOR_DELIVERY")})
