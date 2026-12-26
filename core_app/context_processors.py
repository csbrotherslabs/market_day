from django.conf import settings
from .models import Market, Profile
from .grants import workspace_roles, select_role


def _session_location(request):
    return {
        'current_city': request.session.get('current_city', ''),
        'current_region': request.session.get('current_region', ''),
        'current_country': request.session.get('current_country', ''),
        'current_latitude': request.session.get('current_latitude'),
        'current_longitude': request.session.get('current_longitude'),
    }


# Navigation is presentation only; each workspace retains its own authorization.
WORKSPACE_LINKS = {
    "SELLER": (("seller_dashboard", "Seller overview", "chart-line"), ("seller_products", "Products & inventory", "boxes-stacked"), ("seller_orders", "Seller orders", "receipt"), ("seller_stores", "My stores", "store")),
    "QA": (("qa_dashboard", "Inspection queue", "clipboard-check"),),
    "ERRAND": (("procurement_my_tasks", "My collections", "clipboard-list"),),
    "DRIVER": (("driver_dashboard", "Delivery assignments", "truck-fast"), ("driver_profile_setup", "Driver profile", "id-card")),
    "ADMIN_STAFF": (("admin_dashboard", "Command center", "gauge-high"), ("admin_order_list", "All orders", "list-check"), ("admin_disputes", "Support & disputes", "triangle-exclamation"), ("admin_marketplace", "Marketplace", "store"), ("admin_audit", "Audit history", "clipboard-list"), ("admin_user_list", "Users", "users")),
}


def global_ui_context(request):
    markets = Market.objects.filter(active=True)[:6]
    location = _session_location(request)
    if request.user.is_authenticated and hasattr(request.user, 'profile'):
        profile = request.user.profile
        location = {
            'current_city': profile.current_city or location['current_city'],
            'current_region': profile.current_region or location['current_region'],
            'current_country': profile.current_country or location['current_country'],
            'current_latitude': profile.current_latitude if profile.current_city else location['current_latitude'],
            'current_longitude': profile.current_longitude if profile.current_city else location['current_longitude'],
        }
    roles = workspace_roles(request.user)
    active_role = select_role(request.user, roles)
    labels = dict(Profile.ROLE_CHOICES)
    workspace_links = WORKSPACE_LINKS.get(active_role, ())
    ops_permissions = set()
    if active_role == "ADMIN_STAFF":
        from core_app.operations_policy import navigation
        ops_permissions = navigation(request.user)
        route_codes = {"admin_order_list":"ORDER_READ","admin_disputes":"CASE_READ","admin_marketplace":"MARKET_READ",
                       "admin_audit":"AUDIT_READ","admin_user_list":"PEOPLE_READ"}
        workspace_links = tuple(link for link in workspace_links if link[0] == "admin_dashboard" or
            route_codes.get(link[0]) in ops_permissions or (link[0]=="admin_marketplace" and "CATALOG_READ" in ops_permissions))
        if settings.DJANGO_ENV in ("development", "test") and "LOCATION_MANAGE" in ops_permissions and "MARKET_READ" in ops_permissions:
            workspace_links += (("delivery_zones", "Delivery coverage", "location-dot"),)
        if "QA_READ" in ops_permissions:
            workspace_links += (("qa_inspection_ops_queue", "Inspection operations", "clipboard-check"),)
        if "PROCUREMENT_READ" in ops_permissions:
            workspace_links += (("procurement_dispatch", "Procurement command center", "clipboard-list"),)
    if settings.DJANGO_ENV in ("development","test"):
        if active_role == "ADMIN_STAFF" and {"ORDER_READ","ORDER_DISPATCH"}.issubset(ops_permissions):
            workspace_links += (("dispatch_workspace","Dispatch planning","route"),("logistics_command","Logistics command center","truck-fast"),)
        elif active_role == "DRIVER":
            workspace_links += (("driver_dispatch_capacity","Delivery capacity","truck-fast"),)
    from core_app.payments.checkout import enabled as payment_enabled
    finance_navigation = False
    if payment_enabled():
        if active_role == "ADMIN_STAFF":
            from core_app.payments.reconciliation import allowed_markets
            from core_app.payments.authorization import require_finance
            from django.core.exceptions import PermissionDenied
            market = allowed_markets(request.user).first()
            if market:
                try:
                    require_finance(request.user,"FINANCE_READ",market.pk)
                    finance_navigation = True
                except PermissionDenied:
                    pass
            if finance_navigation:
                workspace_links += (("finance_command","Finance command center","wallet"),)
        elif active_role in ("SELLER","ERRAND","DRIVER"):
            workspace_links += (("financial_statements","Financial statements","file-invoice"),)
    from core_app.communications.gateway import enabled as communication_enabled
    from core_app.communications.support import enabled as support_enabled
    communication_preview = communication_enabled()
    support_preview = communication_preview and support_enabled()
    if communication_preview and active_role in ("SELLER","QA","ERRAND","DRIVER"):
        workspace_links += (("communication_preferences","Notifications","bell"),)
    if support_preview and active_role=="ADMIN_STAFF" and "CASE_READ" in ops_permissions:
        from core_app.communications.support import staff_markets
        if staff_markets(request.user).exists():
            workspace_links += (("communication_command","Communications","comments"),)
    can_shop = "BUYER" in roles
    workspace_home = workspace_links[0][0] if workspace_links else ("buyer_dashboard" if can_shop else "profile")
    cart_count = 0
    if can_shop:
        from core_app.cart import read_cart
        cart_count = len(read_cart(request).items)
    from .lumi.config import enabled as lumi_enabled, suspended
    return {'md_rehearsal': settings.DJANGO_ENV in ('development', 'test', 'alpha'), 'show_lumi': lumi_enabled() and bool(settings.MD11_CONTEXT_KEY) and active_role in ('BUYER','SELLER','DRIVER','ERRAND','QA','ADMIN_STAFF') and not suspended(request.user.pk), 'global_markets': markets, 'cart_count': cart_count, 'workspace_links': workspace_links, 'workspace_home': workspace_home, 'active_role': active_role,
            'md7_locations_enabled': settings.DJANGO_ENV in ('development', 'test'), 'ops_permissions': ops_permissions, 'active_role_label': labels.get(active_role, 'No active workspace'), 'can_shop': can_shop,
            'finance_navigation':finance_navigation,'communication_preview':communication_preview, 'support_preview':support_preview, 'workspace_options': [(key, label) for key, label in Profile.ROLE_CHOICES if key in roles], **location}

