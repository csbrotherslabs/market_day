"""Explicit actor and record scopes for service commands.

Legacy workspace roles remain in Profile until MD2 grant migration.
"""
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.contrib.auth.models import User
from core_app.models import Order, Product, SellerStore, DeliveryAssignment

def actor_role(user):
    if not user.is_authenticated or not user.is_active:
        return None
    return getattr(getattr(user, "profile", None), "role", None)

def has_role(user, roles):
    return actor_role(user) in frozenset(roles)

def buyer_orders(user):
    return Order.objects.filter(buyer=user) if has_role(user, {"BUYER"}) else Order.objects.none()

def seller_products(user):
    return Product.objects.filter(seller__user=user) if has_role(user, {"SELLER"}) else Product.objects.none()

def seller_stores(user):
    return SellerStore.objects.filter(seller__user=user) if has_role(user, {"SELLER"}) else SellerStore.objects.none()

def driver_assignments(user):
    if not has_role(user, {"DRIVER"}):
        return DeliveryAssignment.objects.none()
    # Preserve access to legacy assigned drivers without a profile, but disabled profiles are blocked.
    return DeliveryAssignment.objects.filter(driver=user).filter(
        Q(driver__driverprofile__isnull=True) | Q(driver__driverprofile__active=True)
    )


def available_drivers():
    return User.objects.filter(profile__role="DRIVER", is_active=True,
                               driverprofile__active=True, driverprofile__available=True)

def qa_region_orders(user):
    if not has_role(user, {"QA"}):
        return Order.objects.none()
    profile = getattr(user, "qaprofile", None)
    if not profile or not profile.active or not profile.region.strip():
        return Order.objects.none()
    return Order.objects.filter(market__region__iexact=profile.region.strip())


def qa_orders(user):
    return qa_region_orders(user).filter(
        Q(status="QA_PENDING") | Q(status="SELLER_CONFIRMED", checkout_key__isnull=True)
    )


def require_role(user, roles):
    if not has_role(user, roles):
        raise PermissionDenied("Action not permitted")


