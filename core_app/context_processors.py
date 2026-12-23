from .models import Market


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
    workspace_links = WORKSPACE_LINKS.get(request.user.profile.role, ()) if request.user.is_authenticated and hasattr(request.user, 'profile') else ()
    workspace_home = workspace_links[0][0] if workspace_links else "buyer_dashboard"
    cart = request.session.get('cart', {})
    cart_count = len(cart) if isinstance(cart, dict) else 0
    return {'global_markets': markets, 'cart_count': cart_count, 'workspace_links': workspace_links, 'workspace_home': workspace_home, **location}

