"""Ops-only route workspace and driver-only capacity settings. No private pins rendered."""
from uuid import uuid4
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models import F
from django.core.paginator import Paginator
from django.shortcuts import render,redirect
from django.contrib import messages
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from core_app import custody, dispatch_routes as routes, dispatch_capacity as capacity
from core_app.grants import actor_role
from core_app.models import DispatchRun, Order, GeoLocation, DriverDispatchCapacity, DriverProfile


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def workspace(request):
    actor=request.user
    scope=routes.market_scope(actor)
    if not scope.exists():raise PermissionDenied
    if request.method=="POST":
        try:
            data=request.POST
            if data.get("action")=="create":
                orders={}
                for row in data.getlist("order"):
                    pk,revision=map(int,row.split(":"))
                    if pk in orders:raise ValueError
                    orders[pk]=revision
                pickup_id,pickup_revision=map(int,data["pickup"].split(":"))
                run,_=routes.create_run(actor,market_id=int(data["market"]),driver_id=int(data["driver"]),
                    pickup_id=pickup_id,pickup_revision=pickup_revision,orders=orders,
                    key=data["key"],confirmed=data.get("confirmed")=="yes")
                return redirect("dispatch_run",run_id=run.pk)
            raise ValidationError("Action unavailable.")
        except (ValidationError,ValueError,KeyError,IntegrityError):
            messages.error(request,"Dispatch rejected. Refresh the order, capacity and pickup selection.")
            return redirect("dispatch_workspace")
    from core_app.models import Market
    markets=Market.objects.filter(pk__in=scope,country_ref_id="GH",country_ref__active=True,active=True).order_by("name","pk")
    market_raw=request.GET.get("market","")
    market=markets.filter(pk=int(market_raw)).first() if market_raw.isascii() and market_raw.isdigit() and len(market_raw)<=18 else None
    eligible=Order.objects.none();pickups=GeoLocation.objects.none();drivers=[]
    if market:
        eligible=Order.objects.filter(market=market,status="DRIVER_PENDING_ASSIGNMENT",fulfillment_version=1,
            destination_snapshot__isnull=False).order_by("pk")
        pickups=GeoLocation.objects.filter(market=market,country_id="GH",kind__in=("QA","COLLECTION")).order_by("label","pk")[:50]
        try:drivers=routes.recommendations(actor,market.pk)
        except ValidationError:messages.warning(request,"Too many driver candidates; use individual custody dispatch.")
    page=Paginator(DispatchRun.objects.filter(market_id__in=scope).select_related("market","driver").order_by("-pk"),20).get_page(request.GET.get("page"))
    return render(request,"core_app/dispatch_workspace.html",{"markets":markets[:100],"market":market,
        "orders":eligible[:50],"pickups":pickups,"drivers":drivers,"page":page,"key":uuid4()})


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def detail(request,run_id):
    run=DispatchRun.objects.filter(pk=run_id,market_id__in=routes.market_scope(request.user)).select_related("market","driver").first()
    if not run:raise PermissionDenied
    if request.method=="POST":
        try:
            routes.replan(request.user,run.pk,revision=int(request.POST["revision"]),key=request.POST["key"],reason=request.POST["reason"])
            messages.success(request,"New route revision recorded.")
        except (ValidationError,ValueError,KeyError,IntegrityError):
            messages.error(request,"Recalculation rejected. Verify custody status and current revision.")
        return redirect("dispatch_run",run_id=run.pk)
    latest=run.routes.order_by("-revision").first()
    jobs={j.pk:j for j in routes.run_jobs(run)}
    rows=[(jobs[k],routes.job_state(jobs[k])) for k in latest.job_sequence] if latest else []
    omitted=[(j,routes.job_state(j)) for k,j in jobs.items() if not latest or k not in latest.job_sequence]
    return render(request,"core_app/dispatch_run.html",{"run":run,"latest":latest,"rows":rows,"omitted":omitted,"key":uuid4()})


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def driver_capacity(request):
    user=request.user
    if not custody.enabled() or actor_role(user)!="DRIVER" or not custody.driver_applications().filter(user=user).exists():
        raise PermissionDenied
    if request.method=="POST":
        try:
            capacity.configure(user,max_orders=int(request.POST["max_orders"]),max_packages=int(request.POST["max_packages"]),
                revision=int(request.POST["revision"]),available=request.POST.get("available")=="yes")
            messages.success(request,"Capacity updated.")
        except (ValidationError,ValueError,KeyError,IntegrityError):
            messages.error(request,"Capacity not changed. Verify active load and revision.")
        return redirect("driver_dispatch_capacity")
    active_runs=DispatchRun.objects.filter(driver=user,market_id__in=custody.driver_applications().filter(user=user).values("market_id"),
        jobs__dispatch__assignment__driver=user,jobs__dispatch__assignment__status__in=capacity.ACTIVE,
        jobs__dispatch__version=F("jobs__dispatch__assignment__dispatch_version")).distinct().order_by("-pk")[:20]
    return render(request,"core_app/dispatch_capacity.html",{"runs":active_runs,"capacity":DriverDispatchCapacity.objects.filter(driver=user).first(),
        "profile":DriverProfile.objects.get(user=user),"load":capacity.load(user.pk)})

@login_required
@never_cache
@require_http_methods(["GET"])
def driver_route(request,run_id):
    user=request.user
    if not custody.enabled() or actor_role(user)!="DRIVER":raise PermissionDenied
    run=DispatchRun.objects.filter(pk=run_id,driver=user,market_id__in=custody.driver_applications().filter(user=user).values("market_id")).first()
    if not run:raise PermissionDenied
    current={j.pk:j for j in routes.run_jobs(run) if j.dispatch.assignment.driver_id==user.pk and
             j.dispatch.version==j.dispatch.assignment.dispatch_version and j.dispatch.assignment.status in capacity.ACTIVE}
    if not current:raise PermissionDenied
    latest=run.routes.order_by("-revision").first()
    rows=[(current[k],routes.job_state(current[k])) for k in latest.job_sequence if k in current]
    return render(request,"core_app/dispatch_run.html",{"run":run,"latest":latest,"rows":rows,"driver_view":True})
