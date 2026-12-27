"""Capacity is measured by concurrent orders and sealed package count, not weight."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, F
from core_app import custody
from core_app.grants import actor_role
from core_app.models import DriverDispatchCapacity, DriverProfile, DeliveryAssignment, CustodyDispatch
from core_app.services import record_audit

ACTIVE = ("ASSIGNED","ACCEPTED","EXCEPTION")


def load(driver_id):
    active = DeliveryAssignment.objects.filter(driver_id=driver_id,status__in=ACTIVE)
    orders = active.count()
    current = CustodyDispatch.objects.filter(assignment__in=active,version=F("assignment__dispatch_version"),driver_id=driver_id)
    counts = list(current.annotate(packages=Count("release__manifest__packages")).values_list("packages",flat=True))
    # Legacy or unresolved assignment with no provable package count: fail closed.
    return orders, sum(counts), len(counts)==orders and all(n>0 for n in counts)


def check_capacity(driver_id, package_count, *, required=False):
    # Driver user row must already be locked by dispatch.
    capacity = DriverDispatchCapacity.objects.filter(driver_id=driver_id).first()
    if capacity is None:
        if required: raise ValidationError("Driver must configure capacity.")
        return
    orders, packages, known = load(driver_id)
    if not known or orders+1>capacity.max_orders or packages+package_count>capacity.max_packages:
        raise ValidationError("Driver capacity unavailable.")


@transaction.atomic
def configure(actor, *, max_orders, max_packages, revision, available):
    if not custody.enabled() or actor_role(actor)!="DRIVER":
        raise PermissionDenied
    fresh = custody._fresh(actor,User.objects.select_for_update().get(pk=actor.pk))
    if not custody.driver_applications().filter(user=fresh).exists():
        raise PermissionDenied
    if (type(max_orders) is not int or not 1<=max_orders<=8 or type(max_packages) is not int
        or not 1<=max_packages<=80 or type(revision) is not int or type(available) is not bool):
        raise ValidationError("Invalid capacity.")
    profile = DriverProfile.objects.select_for_update().get(user=fresh)
    capacity = DriverDispatchCapacity.objects.filter(driver=fresh).first()
    if revision!=(capacity.revision if capacity else 0):
        raise ValidationError("Capacity changed. Reload.")
    orders, packages, known = load(actor.pk)
    if not known or max_orders<orders or max_packages<packages:
        raise ValidationError("Resolve active assignments before reducing or configuring capacity.")
    if capacity is None: capacity=DriverDispatchCapacity(driver=fresh)
    else: capacity.revision+=1
    capacity.max_orders=max_orders;capacity.max_packages=max_packages;capacity.save()
    profile.available=available;profile.save(update_fields=["available"])
    record_audit(actor,"dispatch.capacity",capacity)
    return capacity
