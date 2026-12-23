from django.urls import path
from . import views, api

urlpatterns = [
    path('api/v1/countries/', api.country_reference, name='api_country_reference'),
    path('products/<str:collection>/', views.product_collection, name='product_collection'),
    path('shops/<int:store_id>/', views.public_storefront, name='public_storefront'),
    path('categories/<int:category_id>/', views.category_products, name='category_products'),
    path('markets/<int:market_id>/', views.market_detail, name='market_detail'),
    path('location/update/', views.location_update, name='location_update'),
    path('location/manual-update/', views.manual_location_update, name='manual_location_update'),
]
