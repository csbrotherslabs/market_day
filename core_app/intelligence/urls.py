from django.urls import path
from . import views

urlpatterns = [
    path("<int:market_id>/review/", views.verification, name="price_verification"),
    path("<int:market_id>/quality/", views.source_quality, name="price_monitor"),
    path("<int:market_id>/corrections/", views.corrections, name="price_corrections"),
    path("", views.markets, name="collection_markets"),
    path("<int:market_id>/", views.desk, name="price_collection"),
    path("<int:market_id>/manage/", views.manage, name="price_assignments"),
]
