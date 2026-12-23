from django.urls import path
from . import views, api, personnel_views, staff_mfa_views, identity_views

urlpatterns = [
    path("accounts/access/", identity_views.account_access, name="account_access"),
    path("accounts/security/governance/", identity_views.staff_governance, name="staff_governance"),
    path("accounts/security/staff-mfa/", staff_mfa_views.security, name="staff_mfa"),
    path("accounts/personnel/", personnel_views.applications, name="personnel_applications"),
    path("accounts/personnel/<int:app_id>/action/", personnel_views.candidate_action, name="personnel_candidate_action"),
    path("personnel/review/", personnel_views.review_queue, name="personnel_review"),
    path("personnel/review/<int:app_id>/action/", personnel_views.reviewer_action, name="personnel_reviewer_action"),
    path('api/v1/countries/', api.country_reference, name='api_country_reference'),
    path('products/compare/<int:catalog_id>/', views.compare_products, name='compare_products'),
    path('markets/', views.market_directory, name='market_directory'),
    path('products/<str:collection>/', views.product_collection, name='product_collection'),
    path('shops/<int:store_id>/', views.public_storefront, name='public_storefront'),
    path('categories/<int:category_id>/', views.category_products, name='category_products'),
    path('markets/<int:market_id>/', views.market_detail, name='market_detail'),
    path('location/update/', views.location_update, name='location_update'),
    path('location/manual-update/', views.manual_location_update, name='manual_location_update'),
]

