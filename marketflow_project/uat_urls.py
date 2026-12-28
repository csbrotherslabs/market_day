"""Local liveness and gated tester onboarding."""
from testing_center import dashboard, views
from django.http import JsonResponse, Http404
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe


@never_cache
@require_safe
def health(request):
    if request.META.get("REMOTE_ADDR") != "127.0.0.1":
        raise Http404
    return JsonResponse({"environment": "uat", "admission": False, "providers": "mock"})


urlpatterns = [
    path("uat/founder/", dashboard.overview),
    path("uat/health/", health),
    path("uat/join/", views.join),
    path("uat/session/", views.session),
    path("uat/leave/", views.leave),
]
