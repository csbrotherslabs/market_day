from .workspaces import operations
from django.urls import path
from . import views
from .watch_views import schedule

urlpatterns = [
    path("<int:market_id>/desk/<slug:desk>/", operations, name="price_desk"),
    path("<int:market_id>/schedule/", schedule, name="price_schedule"),
    path("<int:market_id>/references/", views.references, name="price_references"),
    path("<int:market_id>/preview/", views.preview, name="price_preview"),
    path("<int:market_id>/review/", views.verification, name="price_verification"),
    path("<int:market_id>/quality/", views.source_quality, name="price_monitor"),
    path("<int:market_id>/corrections/", views.corrections, name="price_corrections"),
    path("", views.markets, name="collection_markets"),
    path("<int:market_id>/", views.desk, name="price_collection"),
    path("<int:market_id>/manage/", views.manage, name="price_assignments"),
]
