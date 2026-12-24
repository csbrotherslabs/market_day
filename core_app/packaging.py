"""MD6.D exact immutable package allocation, verification and release (synthetic only)."""
import re
from collections import defaultdict
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from core_app import qa_inspection as qa, quality_exceptions as exceptions
from core_app.measurements import measurement, quantity
from core_app.models import (InspectionSubmission, InspectionObservation, PackageManifest, FulfillmentPackage,
    PackageAllocation, PackageSeal, PackageRelease, QAReport)
from core_app.procurement_handoff import qa_actor
from core_app.services import record_audit

MAX_PACKAGES=10
MAX_ALLOCATIONS=200


def visible_plans(user, *, operations=False):
    rows=qa.visible_plans(user,operations=operations).filter(submission__result="APPROVED")
    if not operations:
        rows=rows.filter(submission__inspector=user)
    return rows.filter(order__status__in=("QA_APPROVED","DRIVER_PENDING_ASSIGNMENT","DRIVER_ASSIGNED","OUT_FOR_DELIVERY","DELIVERED","DISPUTED"))


def _lock(actor,plan_id):
    fresh,order,plan,_=qa._lock(actor,plan_id)
    submission=InspectionSubmission.objects.filter(plan=plan,result="APPROVED").first()
    if not submission or submission.inspector_id!=fresh.pk or not qa_actor(fresh,order):
        raise PermissionDenied("Packaging unavailable.")
    if exceptions.holding(order):
        raise ValidationError("Quality hold prevents packaging.")
    return fresh,order,submission


def _ready(order,submission):
    if order.status!="QA_APPROVED" or hasattr(submission,"package_release"):
        raise ValidationError("Packaging is not open for this order.")
    if not QAReport.objects.filter(order=order,result="APPROVED",packed_at__isnull=True,qa_user=submission.inspector).exists():
        raise ValidationError("Full approved QA report required.")


def _observations(submission):
    obs=list(submission.observations.select_related("line__order_item").order_by("line_id"))
    if not obs or len(obs)!=submission.plan.lines.count() or any(
        o.condition!="PASS" or o.accepted!=o.observed or o.accepted!=o.line.requested or o.accepted<=0
        or not o.identity_ok or not o.packaging_ok or o.line.order_item.qty_approved!=o.accepted
        or o.line.order_item.qa_condition!="PASS" for o in obs):
        raise ValidationError("Exact original approved quantities required.")
    return {o.line_id:o for o in obs}


def _normalize(submission,packages):
    obs=_observations(submission)
    if not isinstance(packages,list) or not 0<len(packages)<=MAX_PACKAGES:
        raise ValidationError("Use one to ten packages.")
    totals=defaultdict(Decimal);normalized=[];count=0
    for raw in packages:
        try:
            kind,rows=raw
            if kind not in dict(FulfillmentPackage.KINDS) or not isinstance(rows,list) or not rows:
                raise ValueError()
            seen=set();alloc=[]
            for pk,unit,value in rows:
                count+=1
                if count>MAX_ALLOCATIONS or type(pk) is not int or pk not in obs or pk in seen or obs[pk].line.unit!=unit:
                    raise ValueError()
                amount=quantity(value,measurement(unit),inventory=True)
                if not 0<amount<=obs[pk].accepted:
                    raise ValueError()
                seen.add(pk);totals[pk]+=amount;alloc.append((pk,unit,format(amount,".3f")))
            normalized.append((kind,sorted(alloc)))
        except (ValueError,TypeError,ArithmeticError,KeyError) as exc:
            raise ValidationError("Invalid original line, package type, unit or allocation.") from exc
    if set(totals)!=set(obs) or any(totals[pk]!=o.accepted for pk,o in obs.items()):
        raise ValidationError("Allocate every approved original line exactly, without excess or shortage.")
    return obs,normalized


def latest(submission):
    return submission.manifests.order_by("-revision").first()


def _revision(value):
    if type(value) is not int or not 0<=value<2**31:
        raise ValidationError("Invalid manifest revision.")


@transaction.atomic
def draft(actor,plan_id,*,revision,packages,key):
    _revision(revision);key=qa._key(key)
    fresh,order,submission=_lock(actor,plan_id)
    obs,normalized=_normalize(submission,packages)
    payload=qa._hash([revision,normalized])
    prior=PackageManifest.objects.filter(key=key).first()
    if prior:
        if (prior.submission_id,prior.created_by_id,prior.payload_hash)!=(submission.pk,fresh.pk,payload):
            raise ValidationError("Request key already used.")
        return prior,False
    _ready(order,submission)
    previous=latest(submission)
    if revision!=(previous.revision if previous else 0):
        raise ValidationError("Manifest changed. Reload before recording.")
    if previous and previous.packages.filter(seal__isnull=False).exists():
        raise ValidationError("A sealed draft cannot be replaced.")
    try:
        with transaction.atomic():
            manifest=PackageManifest.objects.create(submission=submission,revision=revision+1,created_by=fresh,key=key,payload_hash=payload)
    except IntegrityError as exc:
        raise ValidationError("Manifest revision or request key already recorded.") from exc
    for position,(kind,rows) in enumerate(normalized,1):
        package=FulfillmentPackage.objects.create(manifest=manifest,position=position,kind=kind)
        PackageAllocation.objects.bulk_create([PackageAllocation(package=package,observation=obs[pk],unit=unit,quantity=value)
            for pk,unit,value in rows])
    record_audit(fresh,"qa.package.manifest",manifest,correlation_id=key)
    return manifest,True


def consistent(manifest):
    """Reconcile persisted allocations with immutable original observations, never product names."""
    packages=list(manifest.packages.order_by("position").prefetch_related(
        Prefetch("allocations",queryset=PackageAllocation.objects.select_related("observation__line"))))
    if not packages or [p.position for p in packages]!=list(range(1,len(packages)+1)):
        return False
    raw=[(p.kind,[(a.observation.line_id,a.unit,a.quantity) for a in p.allocations.all()]) for p in packages]
    try:
        _,normalized=_normalize(manifest.submission,raw)
    except ValidationError:
        return False
    return qa._hash([manifest.revision-1,normalized])==manifest.payload_hash


@transaction.atomic
def seal(actor,plan_id,*,revision,package_id,seal_code,contents_verified,condition_verified,sealed,key):
    _revision(revision);key=qa._key(key)
    if type(package_id) is not int or not 0<package_id<2**63:
        raise ValidationError("Invalid package.")
    if not isinstance(seal_code,str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{2,63}",seal_code.strip().upper()):
        raise ValidationError("Record a unique seal code (3–64 letters, numbers or hyphens).")
    seal_code=seal_code.strip().upper()
    if not all(v is True for v in (contents_verified,condition_verified,sealed)):
        raise ValidationError("Verify contents, condition and physical seal explicitly.")
    fresh,order,submission=_lock(actor,plan_id)
    package=FulfillmentPackage.objects.filter(pk=package_id,manifest__submission=submission,manifest__revision=revision).first()
    if not package:
        raise ValidationError("Package does not match this manifest revision.")
    prior=PackageSeal.objects.filter(key=key).first()
    if prior:
        if (prior.package_id,prior.actor_id,prior.seal_code)!=(package.pk,fresh.pk,seal_code):
            raise ValidationError("Request key already used.")
        return prior,False
    _ready(order,submission)
    manifest=latest(submission)
    if not manifest or manifest.pk!=package.manifest_id or not consistent(manifest):
        raise ValidationError("Current complete manifest required.")
    if hasattr(package,"seal") or PackageSeal.objects.filter(seal_code=seal_code).exists():
        raise ValidationError("Package already sealed or seal code already used.")
    try:
        with transaction.atomic():
            result=PackageSeal.objects.create(package=package,actor=fresh,seal_code=seal_code,
                contents_verified=True,condition_verified=True,sealed=True,key=key)
    except IntegrityError as exc:
        raise ValidationError("Seal or request key already recorded.") from exc
    record_audit(fresh,"qa.package.sealed",package,correlation_id=key)
    return result,True


def released(order, actor=None):
    """D/E gate: exact latest sealed manifest and retained release; does not authorize pickup."""
    if order.fulfillment_version!=1 or exceptions.holding(order):
        return False
    release=PackageRelease.objects.filter(submission__plan__order=order).select_related("manifest__submission").first()
    if not release or (actor is not None and release.actor_id!=actor.pk) or release.manifest.submission_id!=release.submission_id:
        return False
    manifest=release.manifest
    return (not manifest.submission.manifests.filter(revision__gt=manifest.revision).exists()
            and consistent(manifest) and not manifest.packages.filter(seal__isnull=True).exists()
            and not manifest.packages.exclude(seal__actor_id=release.actor_id,seal__contents_verified=True,
                seal__condition_verified=True,seal__sealed=True).exists())


@transaction.atomic
def release(actor,plan_id,*,revision,confirmed,key):
    _revision(revision);key=qa._key(key)
    if confirmed is not True:
        raise ValidationError("Confirm all packages are sealed and ready.")
    fresh,order,submission=_lock(actor,plan_id)
    prior=PackageRelease.objects.filter(key=key).first()
    if prior:
        if prior.submission_id!=submission.pk or prior.actor_id!=fresh.pk or prior.manifest.revision!=revision:
            raise ValidationError("Request key already used.")
        return prior,False
    _ready(order,submission)
    manifest=latest(submission)
    if not manifest or manifest.revision!=revision or not consistent(manifest) or manifest.packages.filter(seal__isnull=True).exists():
        raise ValidationError("All packages on the current manifest must be verified and sealed.")
    try:
        with transaction.atomic():
            result=PackageRelease.objects.create(submission=submission,manifest=manifest,actor=fresh,key=key)
    except IntegrityError as exc:
        raise ValidationError("Release or request key already recorded.") from exc
    report=QAReport.objects.get(order=order)
    report.packed_at=result.created_at;report.packed_by=fresh
    report.save(update_fields=["packed_at","packed_by"])
    from core_app.order_tracking import set_order_status
    set_order_status(order,"DRIVER_PENDING_ASSIGNMENT",action="QA_PACK",actor=fresh)
    record_audit(fresh,"qa.package.released",manifest,correlation_id=key)
    from core_app.communications.notifications import capture_package
    capture_package(result)
    return result,True
