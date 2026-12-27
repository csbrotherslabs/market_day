"""MD7.D human-confirmed common-pickup route planning, separate from custody.

No provider I/O or GPS collection in transactions. Local distance is advisory.
"""
import hashlib
import json
from uuid import uuid5, NAMESPACE_URL
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from core_app import custody, packaging, qa_inspection as qa
from core_app.delivery_zones import valid_destination
from core_app.geo import Coordinate, distance_m
from core_app.dispatch_capacity import load, check_capacity
from core_app.models import (Order, GeoLocation, PackageRelease, DriverDispatchCapacity,
    DispatchRun, DispatchJob, DispatchRouteRevision)
from core_app.services import record_audit

MAX_ORDERS=8


def market_scope(actor):
    return custody.ops_grants(actor).values_list("market_id",flat=True)


def recommendations(actor, market_id, package_count=1, order_count=1, exclude=()):
    if not custody.ops_grants(actor).filter(market_id=market_id).exists(): raise PermissionDenied
    if type(package_count) is not int or not 1<=package_count<=80 or type(order_count) is not int or not 1<=order_count<=8:
        raise ValidationError("Invalid load.")
    caps=DriverDispatchCapacity.objects.filter(driver_id__in=custody.driver_applications().filter(
        market_id=market_id,user__driverprofile__available=True).values("user_id")).exclude(
        driver_id__in=set(exclude)|{actor.pk}).select_related("driver").order_by("driver_id")[:101]
    if len(caps)>100: raise ValidationError("Candidate set too large; use individual custody dispatch.")
    result=[]
    for cap in caps:
        orders, packages, known=load(cap.driver_id)
        if known and orders+order_count<=cap.max_orders and packages+package_count<=cap.max_packages:
            result.append((cap,cap.max_orders-orders,cap.max_packages-packages))
    return sorted(result,key=lambda r:(-r[1],-r[2],r[0].driver_id))


def _sequence(origin, points):
    """Deterministic nearest neighbor then bounded open-route two-opt."""
    left=set(points); route=[]; point=origin
    while left:
        k=min(left,key=lambda k:(distance_m(point,points[k]),k))
        route.append(k);left.remove(k);point=points[k]
    def cost(seq):
        return sum(distance_m(a,b) for a,b in zip([origin]+[points[k] for k in seq],[points[k] for k in seq]))
    best=cost(route)
    for _ in range(MAX_ORDERS):
        changed=False
        for i in range(len(route)):
            for j in range(i+2,len(route)+1):
                candidate=route[:i]+list(reversed(route[i:j]))+route[j:]
                length=cost(candidate)
                if length<best:route,best,changed=candidate,length,True
        if not changed:break
    return route,best


def _point(order):
    if not valid_destination(order.destination_snapshot,order.market_id):
        raise ValidationError("Order has no confirmed geographic destination.")
    return Coordinate(order.destination_snapshot["latitude"],order.destination_snapshot["longitude"])


def _actor_pair(actor, driver_id):
    users={u.pk:u for u in User.objects.select_for_update().filter(pk__in=[actor.pk,driver_id]).order_by("pk")}
    if actor.pk not in users or driver_id not in users:raise PermissionDenied
    return custody._fresh(actor,users[actor.pk])


def _pickup(market_id,pickup_id,revision,*,locked=False):
    qs=GeoLocation.objects.filter(pk=pickup_id,market_id=market_id,kind__in=("QA","COLLECTION"),
                                 country_id="GH",country__active=True,market__active=True,market__country_ref_id="GH")
    if locked:qs=qs.select_for_update(of=("self",))
    pickup=qs.first()
    if not pickup or pickup.revision!=revision:raise ValidationError("Pickup reference changed or unavailable.")
    return pickup


def _version(run,actor,key,jobs,reason,revision):
    origin=Coordinate(run.pickup_latitude,run.pickup_longitude)
    points={job.pk:_point(job.dispatch.assignment.order) for job in jobs}
    seq,distance=_sequence(origin,points)
    row=DispatchRouteRevision.objects.create(run=run,revision=revision,actor=actor,key=key,
        job_sequence=seq,distance_m=distance,reason=reason)
    record_audit(actor,"dispatch.route."+reason.lower(),row,correlation_id=key)
    return row


@transaction.atomic
def create_run(actor,*,market_id,driver_id,pickup_id,pickup_revision,orders,key,confirmed):
    key=qa._key(key)
    if (confirmed is not True or any(type(x) is not int or x<1 for x in (market_id,driver_id,pickup_id,pickup_revision))
        or not isinstance(orders,dict) or not 1<=len(orders)<=MAX_ORDERS or
        any(type(k) is not int or k<1 or type(v) is not int or v<0 for k,v in orders.items())):
        raise ValidationError("Confirm a bounded set of current released orders.")
    actor=_actor_pair(actor,driver_id)
    if not custody.ops_grants(actor).filter(market_id=market_id).exists():raise PermissionDenied
    digest=hashlib.sha256(json.dumps([market_id,driver_id,pickup_id,pickup_revision,sorted(orders.items())]).encode()).hexdigest()
    prior=DispatchRun.objects.filter(key=key).first()
    if prior:
        if prior.dispatcher_id!=actor.pk or prior.request_digest!=digest:raise ValidationError("Request key already used.")
        return prior,False
    pickup=_pickup(market_id,pickup_id,pickup_revision,locked=True)
    rows=list(Order.objects.select_for_update().filter(pk__in=orders,market_id=market_id).order_by("pk"))
    if len(rows)!=len(orders):raise PermissionDenied
    releases=[]
    for order in rows:
        _point(order)
        release=PackageRelease.objects.filter(submission__plan__order=order).first()
        if (order.fulfillment_version!=1 or order.status!="DRIVER_PENDING_ASSIGNMENT" or
            order.lifecycle_revision!=orders[order.pk] or not release or not packaging.released(order)):
            raise ValidationError("Order changed or is not released.")
        releases.append(release)
    # No arbitrary facility-to-release claim: dispatcher attests common pickup;
    # independent physical handoff remains mandatory for every order.
    if len({r.actor_id for r in releases})!=1:raise ValidationError("Common releasing QA required.")
    if not DriverDispatchCapacity.objects.filter(driver_id=driver_id).exists():
        raise ValidationError("Driver must configure capacity.")
    # One route per active driver to avoid conflicting route directions.
    if load(driver_id)[0]:raise ValidationError("Driver already has active or held assignments.")
    run=DispatchRun.objects.create(market_id=market_id,driver_id=driver_id,dispatcher=actor,
        pickup=pickup,pickup_revision=pickup.revision,pickup_latitude=pickup.latitude,pickup_longitude=pickup.longitude,
        key=key,request_digest=digest)
    jobs=[]
    for order,release in zip(rows,releases):
        count=release.manifest.packages.count()
        check_capacity(driver_id,count,required=True)
        d,_=custody.dispatch(actor,order.pk,driver_id=driver_id,revision=orders[order.pk],
                             key=uuid5(NAMESPACE_URL,f"md7:{key}:{order.pk}"),route_run_id=run.pk)
        jobs.append(DispatchJob.objects.create(run=run,dispatch=d,package_count=count))
    _version(run,actor,uuid5(NAMESPACE_URL,f"md7-route:{key}"),jobs,"INITIAL",1)
    record_audit(actor,"dispatch.run",run,correlation_id=key)
    return run,True


def job_state(job):
    d=job.dispatch;a=d.assignment;order=a.order
    if d.version!=a.dispatch_version or a.driver_id!=d.driver_id:return "SUPERSEDED"
    if a.status=="COMPLETED" and order.status=="DELIVERED":return "COMPLETED"
    if a.status=="DECLINED":return "DECLINED"
    if a.status=="EXCEPTION" or hasattr(d,"issue") or order.status=="DISPUTED":return "HELD"
    if a.status in ("ASSIGNED","ACCEPTED") and order.status=="DRIVER_ASSIGNED" and not a.picked_up_at and not hasattr(d,"offer"):
        return "PENDING"
    return "IN_PROGRESS"


def run_jobs(run):
    return list(run.jobs.select_related("dispatch__assignment__order","dispatch__issue","dispatch__offer","dispatch__receipt").order_by("pk"))


@transaction.atomic
def replan(actor,run_id,*,revision,key,reason):
    key=qa._key(key)
    if reason not in ("RECALCULATE","RECOVERY") or type(revision) is not int:raise ValidationError("Invalid revision.")
    run=DispatchRun.objects.filter(pk=run_id,market_id__in=market_scope(actor)).first()
    if not run:raise PermissionDenied
    actor=_actor_pair(actor,run.driver_id)
    if not custody.ops_grants(actor).filter(market_id=run.market_id).exists():raise PermissionDenied
    run=DispatchRun.objects.select_for_update().get(pk=run.pk)
    prior=DispatchRouteRevision.objects.filter(key=key).first()
    if prior:
        if prior.run_id!=run.pk or prior.actor_id!=actor.pk or prior.revision!=revision+1 or prior.reason!=reason:
            raise ValidationError("Request key already used.")
        return prior,False
    latest=run.routes.order_by("-revision").first()
    if not latest or latest.revision!=revision:raise ValidationError("Route changed. Reload.")
    _pickup(run.market_id,run.pickup_id,run.pickup_revision,locked=True)
    list(Order.objects.select_for_update(of=("self",)).filter(deliveryassignment__custody_dispatches__route_job__run=run).order_by("pk"))
    jobs=run_jobs(run);states={j.pk:job_state(j) for j in jobs}
    if any(s in ("IN_PROGRESS","HELD") for s in states.values()):
        raise ValidationError("Custody underway or held. Use existing exception workflow; do not reassign.")
    pending=[j for j in jobs if states[j.pk]=="PENDING"]
    if not pending or (reason=="RECALCULATE" and len(pending)!=len(jobs)):
        raise ValidationError("Use recovery for declined or superseded stops; no active stops may mean route complete.")
    if not custody.driver_applications().filter(user_id=run.driver_id,market_id=run.market_id).exists():
        raise ValidationError("Driver no longer authorized.")
    if any(not packaging.released(j.dispatch.assignment.order) for j in pending):
        raise ValidationError("Release no longer valid.")
    return _version(run,actor,key,pending,reason,revision+1),True
