"""Explicit tester allowlist. Never include operator or marketplace URLs."""
from django.urls import path
from testing_center import market_views, views, workspace

urlpatterns = [
    path("uat/market/<int:pk>/", market_views.marketplace),
    path("uat/join/", views.join),
    path("uat/session/", views.session),
    path("uat/leave/", views.leave),
    path("uat/withdraw/", views.withdraw),
    path("uat/work/", workspace.workspace),
    path("uat/work/<int:pk>/", workspace.workspace),
    path("uat/evidence/<int:pk>/", workspace.evidence),
]
