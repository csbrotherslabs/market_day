from django.urls import path
from . import views

urlpatterns = [
    path("", views.markets, name="collection_markets"),
    path("<int:market_id>/", views.desk, name="price_collection"),
    path("<int:market_id>/manage/", views.manage, name="price_assignments"),
]
