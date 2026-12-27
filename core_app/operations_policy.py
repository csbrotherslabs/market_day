"""Explicit capability and geography, no implicit access from administrative labels."""
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Prefetch
from django.contrib.auth.models import User
from django.utils import timezone
from core_app.models import Market, Order, SellerStore, Product, PersonnelApplication, DeliveryAssignment, QAReport, RoleGrant
from core_app.staff_mfa import approved_staff
from core_app.grants import live_grants

GLOBAL_CODES = frozenset(("CATALOG_READ", "CATALOG_REVIEW", "AUDIT_READ"))
PROCUREMENT_CODES = frozenset(("PROCUREMENT_READ", "PROCUREMENT_ASSIGN", "PROCUREMENT_AUTHORIZE", "PROCUREMENT_VERIFY", "PROCUREMENT_EXCEPTION", "PROCUREMENT_RECEIVE"))
QA_CODES = frozenset(("QA_READ", "QA_ASSIGN", "QA_EXCEPTION_REVIEW"))
LOCATION_CODES = frozenset(("LOCATION_MANAGE",))
FINANCE_CODES = frozenset(("FINANCE_READ", "FINANCE_PREPARE", "FINANCE_REVIEW", "FINANCE_AUTHORIZE", "FINANCE_RECONCILE"))
PRICE_CODES = frozenset(("PRICE_COLLECT", "PRICE_VERIFY", "PRICE_PUBLISH", "PRICE_ADMIN"))
MARKET_ONLY_CODES = PRICE_CODES | PROCUREMENT_CODES | QA_CODES | LOCATION_CODES | FINANCE_CODES
LOCAL_CODES = MARKET_ONLY_CODES | frozenset(("ORDER_READ","ORDER_DISPATCH","ORDER_CANCEL","ORDER_DISPUTE","EVIDENCE_READ",
                         "CASE_READ","CASE_DECIDE","MARKET_READ","PEOPLE_READ"))


def legacy(user):
    return settings.DJANGO_ENV != "production" and approved_staff(user, "ADMIN_STAFF").filter(
        scope="LEGACY_OPS", source="DEVELOPMENT").exists()


def capability_grants(user, code):
    # Financial actions must use the dedicated fresh-MFA, verified-identity
    # and segregation gate; legacy operational helpers cannot authorize them.
    if code in FINANCE_CODES or code in PRICE_CODES:
        return RoleGrant.objects.none()
    rows = approved_staff(user, "ADMIN_STAFF").filter(capabilities__code=code)
    if code in MARKET_ONLY_CODES:
        rows = rows.filter(scope="MARKET", source="APPROVED")
    return rows


def markets(user, code):
    if code not in MARKET_ONLY_CODES and legacy(user):
        return Market.objects.all()
    grants = capability_grants(user, code)
    return Market.objects.filter(Q(pk__in=grants.filter(scope="MARKET").values("market_id")) |
                                 Q(country_ref_id__in=grants.filter(scope="COUNTRY").values("country_id")))


def has(user, code):
    if code not in MARKET_ONLY_CODES and legacy(user):
        return True
    grants = capability_grants(user, code)
    return grants.filter(scope="GLOBAL").exists() if code in GLOBAL_CODES else grants.filter(scope__in=("COUNTRY","MARKET")).exists()


def require(user, code):
    if not has(user, code):
        raise PermissionDenied("Operational permission not granted")


def scoped(rows, user, code, path="market_id"):
    require(user, code)
    if code not in MARKET_ONLY_CODES and legacy(user):
        return rows
    return rows.filter(**{path+"__in": markets(user, code).values("pk")})


def people(rows, user):
    require(user, "PEOPLE_READ")
    if legacy(user):
        return rows
    ids = markets(user, "PEOPLE_READ").values("pk")
    rows = rows.prefetch_related(None).prefetch_related(Prefetch("role_grants",
        queryset=live_grants().filter(Q(role__in=("BUYER","SELLER","DRIVER")) |
            Q(role__in=("QA", "ERRAND"),market_id__in=ids)).order_by("role"),to_attr="active_grants"))
    return rows.filter(Q(pk__in=Order.objects.filter(market_id__in=ids).values("buyer_id")) |
                       Q(pk__in=SellerStore.objects.filter(market_id__in=ids).values("seller__user_id")) |
                       Q(pk__in=PersonnelApplication.objects.filter(market_id__in=ids).values("user_id")) |
                       Q(pk__in=DeliveryAssignment.objects.filter(order__market_id__in=ids).values("driver_id")) |
                       Q(pk__in=QAReport.objects.filter(order__market_id__in=ids).values("qa_user_id")))


def drivers(rows, user, order):
    if legacy(user):
        return rows
    # Explicit approved driver application originating at the dispatch market.
    return rows.filter(pk__in=PersonnelApplication.objects.filter(role="DRIVER", status="APPROVED",
        market_id=order.market_id, grant__status="ACTIVE", grant__source="APPROVED").filter(Q(grant__expires_at__isnull=True)|Q(grant__expires_at__gt=timezone.now())).values("user_id"))


def at_market(user, code, market_id):
    return has(user, code) and ((code not in MARKET_ONLY_CODES and legacy(user)) or markets(user, code).filter(pk=market_id).exists())


def navigation(user):
    # One scoped projection for presentation; scoped write checks remain independent.
    grants = approved_staff(user, "ADMIN_STAFF")
    market_codes = set(grants.filter(scope="MARKET", source="APPROVED", capabilities__code__in=MARKET_ONLY_CODES - FINANCE_CODES - PRICE_CODES)
                       .values_list("capabilities__code", flat=True))
    if settings.DJANGO_ENV != "production" and grants.filter(scope="LEGACY_OPS", source="DEVELOPMENT").exists():
        return GLOBAL_CODES | (LOCAL_CODES - MARKET_ONLY_CODES) | market_codes
    result = set(grants.filter(scope__in=("MARKET", "COUNTRY", "GLOBAL"))
                 .values_list("capabilities__code", flat=True)) - MARKET_ONLY_CODES
    return result | market_codes
