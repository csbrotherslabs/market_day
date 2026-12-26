"""MD6.E synthetic, assignment-version-bound two-sided physical handoff."""
from uuid import UUID
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from core_app import packaging, qa_inspection as qa
from core_app.grants import actor_role
from core_app.auth_security import email_verified
from core_app.staff_mfa import approved_staff
from core_app.procurement_handoff import qa_actor
from core_app.models import (Order, DeliveryAssignment, DeliveryIncident, DriverProfile, PersonnelApplication,
    PackageRelease, CustodyDispatch, CustodyDecision, CustodyOffer, CustodyReceipt, CustodyIssue)
from core_app.services import record_audit


def enabled():
    return settings.DJANGO_ENV in ("development", "test")


def driver_applications():
    return PersonnelApplication.objects.filter(role="DRIVER",status="APPROVED",market__active=True,
        grant__role="DRIVER",grant__scope="ASSIGNED",grant__source="APPROVED",grant__status="ACTIVE",
        grant__user_id=F("user_id"),user__is_active=True,user__driverprofile__active=True,
        user__profile__email_verified_at__isnull=False,user__profile__verified_email=F("user__email")
    ).exclude(user__email="").filter(Q(grant__expires_at__isnull=True)|Q(grant__expires_at__gt=timezone.now()))


def driver_authorized(user, order):
    return enabled() and actor_role(user)=="DRIVER" and driver_applications().filter(user=user,market_id=order.market_id).exists()


def ops_grants(user):
    return approved_staff(user,"ADMIN_STAFF").filter(scope="MARKET",source="APPROVED",market__active=True,
        capabilities__code="ORDER_READ").filter(capabilities__code="ORDER_DISPATCH") if enabled() and actor_role(user)=="ADMIN_STAFF" and email_verified(user) else approved_staff(user,"ADMIN_STAFF").none()


def _fresh(actor,locked):
    if not locked.is_active:
        raise PermissionDenied("Custody unavailable.")
    locked._staff_mfa=getattr(actor,"_staff_mfa",None)
    locked._workspace_context=getattr(actor,"_workspace_context",None)
    return locked


def current(order):
    return CustodyDispatch.objects.filter(assignment__order=order,version=F("assignment__dispatch_version")).select_related("assignment","release").first()


def expected_rows(release):
    return sorted([[str(p.identifier),p.seal.seal_code,True] for p in release.manifest.packages.select_related("seal")],key=lambda r:r[0])


def normalize(release, rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=packaging.MAX_PACKAGES:
        raise ValidationError("Verify every package separately.")
    result=[]
    try:
        for identifier, seal, intact in rows:
            if intact is not True or not isinstance(seal,str) or len(seal)>64:
                raise ValueError()
            result.append([str(UUID(str(identifier))),seal.strip().upper(),True])
    except (ValueError,TypeError,AttributeError):
        raise ValidationError("Enter each package identifier, observed seal and intact confirmation.")
    result.sort(key=lambda r:r[0])
    if result!=expected_rows(release):
        raise ValidationError("Package or seal mismatch. Do not transfer custody; report an issue.")
    return result


def _replay(model,key,**fields):
    prior=model.objects.filter(key=key).first()
    if prior and any(getattr(prior,k)!=v for k,v in fields.items()):
        raise ValidationError("Request key already used.")
    return prior


@transaction.atomic
def dispatch(actor,order_id,*,driver_id,revision,key,route_run_id=None):
    key=qa._key(key)
    if type(driver_id) is not int or not 0<driver_id<2**63 or type(revision) is not int or revision<0:
        raise ValidationError("Invalid dispatch request.")
    users={u.pk:u for u in User.objects.select_for_update().filter(pk__in=[actor.pk,driver_id]).order_by("pk")}
    if actor.pk not in users or driver_id not in users:
        raise PermissionDenied("Dispatch unavailable.")
    order=Order.objects.select_for_update().get(pk=order_id)
    driver=users[driver_id]
    actor=_fresh(actor,users[actor.pk])
    if not order.fulfillment_version or not ops_grants(actor).filter(market_id=order.market_id).exists():
        raise PermissionDenied("Dispatch unavailable.")
    prior=_replay(CustodyDispatch,key,dispatcher_id=actor.pk,driver_id=driver_id)
    if prior:
        event=list(order.lifecycle_events.filter(action="DISPATCH").order_by("revision").values_list("revision","actor_id_snapshot")[prior.version-1:prior.version])
        if prior.assignment.order_id!=order.pk or event!=[(revision+1,actor.pk)]: raise ValidationError("Request key already used.")
        return prior,False
    release=PackageRelease.objects.filter(submission__plan__order=order).first()
    if (order.lifecycle_revision!=revision or order.status!="DRIVER_PENDING_ASSIGNMENT" or not release
        or not packaging.released(order) or actor.pk==release.actor_id or driver_id in (actor.pk,release.actor_id)
        or not driver_applications().filter(user=driver,market_id=order.market_id).exists()
        or not DriverProfile.objects.select_for_update().filter(user=driver,available=True,active=True).exists()):
        raise ValidationError("Released order and eligible independent market driver required.")
    from core_app.dispatch_capacity import check_capacity, ACTIVE
    from core_app.models import DispatchRun, DispatchJob
    active_routes=DispatchJob.objects.filter(dispatch__driver_id=driver_id,
        dispatch__assignment__driver_id=driver_id,dispatch__assignment__status__in=ACTIVE,
        dispatch__version=F("dispatch__assignment__dispatch_version"))
    if route_run_id is not None and not DispatchRun.objects.filter(pk=route_run_id,driver_id=driver_id,
        dispatcher=actor,market_id=order.market_id,routes__isnull=True).exists():
        raise ValidationError("Route assignment unavailable.")
    if active_routes.exclude(run_id=route_run_id).exists():
        raise ValidationError("Driver already has an active route.")
    check_capacity(driver_id, release.manifest.packages.count())
    assignment=DeliveryAssignment.objects.select_for_update().filter(order=order).first()
    if assignment:
        old=current(order)
        if not old or assignment.status!="DECLINED" or not hasattr(old,"decision") or old.decision.accepted or any(hasattr(old,x) for x in ("offer","receipt","issue")):
            raise ValidationError("Existing custody cannot be reassigned.")
        assignment.dispatch_version+=1
    else:
        assignment=DeliveryAssignment(order=order)
    assignment.driver=driver; assignment.assigned_by=actor; assignment.assigned_at=timezone.now()
    assignment.status="ASSIGNED"; assignment.accepted_at=None; assignment.picked_up_at=None
    assignment.save()
    result=CustodyDispatch.objects.create(assignment=assignment,release=release,version=assignment.dispatch_version,
        driver=driver,dispatcher=actor,assigned_at=assignment.assigned_at,key=key)
    from core_app.order_tracking import set_order_status
    set_order_status(order,"DRIVER_ASSIGNED",action="DISPATCH",actor=actor)
    record_audit(actor,"custody.dispatch",result,correlation_id=key)
    from core_app.communications.notifications import capture_dispatch
    capture_dispatch(result)
    return result,True


def _lock(actor,dispatch_id,version,role):
    fresh=_fresh(actor,User.objects.select_for_update().get(pk=actor.pk))
    d=CustodyDispatch.objects.select_related("assignment","release").get(pk=dispatch_id)
    order=Order.objects.select_for_update().get(pk=d.assignment.order_id)
    assignment=DeliveryAssignment.objects.select_for_update().get(pk=d.assignment_id)
    if (role=="DRIVER" and (d.driver_id!=actor.pk or not driver_authorized(fresh,order))) or (
        role=="QA" and (d.release.actor_id!=actor.pk or not qa_actor(fresh,order))):
        raise PermissionDenied("Custody unavailable.")
    if not enabled() or not order.fulfillment_version or version!=d.version or version!=assignment.dispatch_version:
        raise ValidationError("Assignment changed. Reload.")
    return d,order,assignment


@transaction.atomic
def decide(actor,dispatch_id,*,version,accepted,reason="",notes="",key):
    key=qa._key(key); d,order,a=_lock(actor,dispatch_id,version,"DRIVER")
    if type(accepted) is not bool or len(notes)>500 or (accepted and (reason or notes)) or (
        not accepted and (reason not in dict(DeliveryIncident.REASONS) or (reason=="OTHER" and not notes.strip()))):
        raise ValidationError("Invalid decision.")
    prior=_replay(CustodyDecision,key,dispatch_id=d.pk,actor_id=actor.pk,accepted=accepted,reason=reason,notes=notes)
    if prior:return prior,False
    if order.status!="DRIVER_ASSIGNED" or a.status!="ASSIGNED" or hasattr(d,"decision"):
        raise ValidationError("Decision is no longer available.")
    result=CustodyDecision.objects.create(dispatch=d,actor=actor,accepted=accepted,reason=reason,notes=notes,key=key)
    a.status="ACCEPTED" if accepted else "DECLINED"
    a.accepted_at=result.created_at if accepted else None
    a.save(update_fields=["status","accepted_at"])
    if not accepted:
        DeliveryIncident.objects.create(assignment=a,driver=actor,dispatch_version=version,kind="DECLINED",reason=reason,notes=notes)
        from core_app.order_tracking import set_order_status
        set_order_status(order,"DRIVER_PENDING_ASSIGNMENT",action="DRIVER_DECLINE",actor=actor)
    record_audit(actor,"custody.decision",result,correlation_id=key)
    return result,True


@transaction.atomic
def handoff(actor,dispatch_id,*,version,rows,key,receive=False):
    key=qa._key(key); d,order,a=_lock(actor,dispatch_id,version,"DRIVER" if receive else "QA")
    rows=normalize(d.release,rows); model=CustodyReceipt if receive else CustodyOffer
    prior=_replay(model,key,dispatch_id=d.pk,actor_id=actor.pk,observations=rows)
    if prior:return prior,False
    if (order.status!="DRIVER_ASSIGNED" or a.status!="ACCEPTED" or a.picked_up_at or hasattr(d,"issue")
        or not hasattr(d,"decision") or not d.decision.accepted or not packaging.released(order)
        or not driver_applications().filter(user_id=d.driver_id,market_id=order.market_id).exists()):
        raise ValidationError("Accepted, released and unheld custody required.")
    if receive:
        if not hasattr(d,"offer") or d.offer.observations!=rows or hasattr(d,"receipt"):
            raise ValidationError("QA must independently offer every sealed package first.")
        result=model.objects.create(dispatch=d,offer=d.offer,actor=actor,observations=rows,key=key)
        a.picked_up_at=result.created_at;a.save(update_fields=["picked_up_at"])
    else:
        if hasattr(d,"offer"):raise ValidationError("Custody offer already recorded.")
        result=model.objects.create(dispatch=d,actor=actor,observations=rows,key=key)
    record_audit(actor,"custody.receipt" if receive else "custody.offer",result,correlation_id=key)
    return result,True


@transaction.atomic
def issue(actor,dispatch_id,*,version,reason,identifier=None,notes="",key):
    key=qa._key(key);d,order,a=_lock(actor,dispatch_id,version,"DRIVER")
    try: identifier=UUID(str(identifier)) if identifier else None
    except ValueError: raise ValidationError("Invalid package identifier.")
    if reason not in dict(CustodyIssue.REASONS) or len(notes)>500 or (reason=="OTHER" and not notes.strip()):
        raise ValidationError("Select a discrepancy reason.")
    prior=_replay(CustodyIssue,key,dispatch_id=d.pk,actor_id=actor.pk,reason=reason,package_identifier=identifier,notes=notes)
    if prior:return prior,False
    if order.status not in ("DRIVER_ASSIGNED","OUT_FOR_DELIVERY") or a.status!="ACCEPTED" or hasattr(d,"issue"):
        raise ValidationError("Issue cannot be recorded in this state.")
    result=CustodyIssue.objects.create(dispatch=d,actor=actor,reason=reason,package_identifier=identifier,notes=notes,key=key)
    DeliveryIncident.objects.create(assignment=a,driver=actor,dispatch_version=version,kind="EXCEPTION",reason="PACKAGE",notes=notes)
    a.status="EXCEPTION";a.save(update_fields=["status"])
    from core_app.order_tracking import set_order_status
    set_order_status(order,"DISPUTED",action="DRIVER_EXCEPTION",actor=actor)
    record_audit(actor,"custody.issue",result,correlation_id=key)
    return result,True


def lifecycle_evidence(order,action,actor):
    d=current(order)
    if not d or not enabled():return False
    if action=="DISPATCH":return (actor is not None and d.dispatcher_id==actor.pk and packaging.released(order)
        and ops_grants(actor).filter(market_id=order.market_id).exists() and driver_applications().filter(user_id=d.driver_id,market_id=order.market_id).exists())
    if actor is None or not driver_authorized(actor,order) or d.driver_id!=actor.pk:return False
    if action=="DRIVER_DECLINE":return hasattr(d,"decision") and not d.decision.accepted
    if action=="DRIVER_EXCEPTION":return hasattr(d,"issue")
    return (hasattr(d,"receipt") and not hasattr(d,"issue") and packaging.released(order)
        and d.receipt.actor_id==actor.pk and d.receipt.observations==expected_rows(d.release)
        and d.assignment.picked_up_at==d.receipt.created_at)
