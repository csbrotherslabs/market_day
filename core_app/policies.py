"""Deny-by-default actor and record scopes backed by live RoleGrant rows."""
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Exists, OuterRef, F
from django.db.models.functions import Trim
from django.contrib.auth.models import User

from core_app.grants import actor_role, grants_for, live_grants, shopper_grants
from core_app.models import Order, Product, SellerStore, DeliveryAssignment, SellerOrder


def has_role(user, roles):
    return actor_role(user) in frozenset(roles)


def scoped_grants(user, role):
    # HTTP requests have a validated active context. Internal service callers may
    # request a particular capability but still need a live grant and object scope.
    selected = getattr(user, "_workspace_context", None)
    rows = grants_for(user, role)
    if role == "QA":
        from core_app.staff_mfa import approved_staff
        rows = approved_staff(user, role)
    return rows.none() if selected is not None and selected != role else rows


def buyer_orders(user):
    return Order.objects.filter(buyer_id=user.pk).filter(Exists(shopper_grants(user))) if user.is_authenticated else Order.objects.none()


def seller_products(user):
    return Product.objects.filter(seller__user_id=user.pk).filter(
        Exists(scoped_grants(user, "SELLER").filter(scope="OWNED"))) if user.is_authenticated else Product.objects.none()


def seller_stores(user):
    return SellerStore.objects.filter(seller__user_id=user.pk).filter(
        Exists(scoped_grants(user, "SELLER").filter(scope="OWNED"))) if user.is_authenticated else SellerStore.objects.none()


def driver_assignments(user):
    if not user.is_authenticated:
        return DeliveryAssignment.objects.none()
    from core_app.custody import driver_applications, enabled
    market_scope = driver_applications().filter(user_id=user.pk,market_id=OuterRef("order__market_id"))
    return DeliveryAssignment.objects.filter(driver_id=user.pk).filter(
        Q(order__fulfillment_version=0) | (Q(Exists(market_scope)) if enabled() else Q(pk__in=[])),
        Exists(scoped_grants(user, "DRIVER").filter(scope="ASSIGNED")),
        Q(driver__driverprofile__isnull=True) | Q(driver__driverprofile__active=True),
    )


def available_drivers():
    grants = live_grants().filter(role="DRIVER", scope="ASSIGNED", user_id=OuterRef("pk"))
    return User.objects.filter(is_active=True, driverprofile__active=True,
                               driverprofile__available=True).filter(Exists(grants))


def qa_region_orders(user):
    if not user.is_authenticated:
        return Order.objects.none()
    grants = scoped_grants(user, "QA").filter(user__qaprofile__active=True)
    market = grants.filter(scope="MARKET", market_id=OuterRef("market_id"))
    # Preserve existing regional QA scope only within the initial Ghana pilot;
    # a change to the profile region cannot expand the separately granted region.
    legacy = grants.annotate(profile_region=Trim("user__qaprofile__region")).filter(
        scope="LEGACY_REGION", region__iexact=OuterRef("market__region"), profile_region__iexact=F("region"))
    ghana = (Q(market__country_ref_id="GH") |
             Q(market__country_ref__isnull=True, market__country__iexact="Ghana") |
             Q(market__country_ref__isnull=True, market__country__iexact="GH") |
             Q(market__country_ref__isnull=True, market__country=""))
    from core_app.procurement_handoff import qa_scope
    return qa_scope(user, Order.objects.filter(Q(Exists(market)) | (ghana & Q(Exists(legacy)))))


def qa_orders(user):
    groups = SellerOrder.objects.filter(order_id=OuterRef("pk"))
    return qa_region_orders(user).filter(
        Q(status="QA_PENDING") | Q(status="SELLER_CONFIRMED", checkout_key__isnull=True)
    ).filter(Q(seller_decomposition_version=0) | (
        Q(seller_decomposition_version=1) & Q(Exists(groups)) & ~Q(Exists(groups.exclude(stage="READY")))))


def require_role(user, roles):
    if not has_role(user, roles):
        raise PermissionDenied("Action not permitted")
