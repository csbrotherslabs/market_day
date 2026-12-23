"""Navigation responses contain session/location context even for guests."""
from django.utils.cache import add_never_cache_headers


class PrivateNavigationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # The one self-contained anonymous offline document is deliberately
        # cacheable by the service worker after its explicit header check.
        if (response.get("Content-Type", "").split(";", 1)[0] == "text/html"
                and response.get("X-Market-Day-Public") != "offline-v1"):
            add_never_cache_headers(response)
        return response


class AuthGenerationMiddleware:
    """Invalidate all old sessions on the next request after a security event."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.contrib.auth import logout
        from core_app.auth_security import SESSION_KEY
        if request.user.is_authenticated:
            profile = getattr(request.user, "profile", None)
            if profile is None or request.session.get(SESSION_KEY) != profile.session_generation:
                logout(request)
        return self.get_response(request)
