"""Local liveness and gated tester onboarding."""

from testing_center import market_views, dashboard, views, workspace
from django.http import JsonResponse, Http404
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe


@never_cache
@require_safe
def health(request):
    if request.META.get("REMOTE_ADDR") != "127.0.0.1":
        raise Http404
    # This reports the operator listener only. Field state uses the operator CLI.
    return JsonResponse({"environment": "uat", "listener": "local", "admission": False, "providers": "mock"})


urlpatterns = [
    path("uat/market/<int:pk>/", market_views.marketplace),
    path("uat/work/", workspace.workspace),
    path("uat/work/<int:pk>/", workspace.workspace),
    path("uat/evidence/<int:pk>/", workspace.evidence),
    path("uat/review/", workspace.review),
    path("uat/founder/", dashboard.overview),
    path("uat/health/", health),
    path("uat/join/", views.join),
    path("uat/session/", views.session),
    path("uat/leave/", views.leave),
]
