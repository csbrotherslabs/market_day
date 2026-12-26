from django.urls import path
from . import views

urlpatterns = [
    path('dashboard/', views.dashboard, name='admin_dashboard'),
    path('orders/', views.order_list, name='admin_order_list'),
    path('orders/<int:order_id>/qa-photo/', views.qa_photo, name='admin_qa_photo'),
    path('orders/<int:order_id>/delivery-proof/', views.delivery_proof, name='admin_delivery_proof'),
    path('orders/<int:order_id>/', views.order_detail, name='admin_order_detail'),
    path('marketplace/', views.marketplace, name='admin_marketplace'),
    path('catalog/<int:catalog_id>/', views.catalog_detail, name='admin_catalog_detail'),
    path('catalog/<int:catalog_id>/preview/', views.catalog_preview, name='admin_catalog_preview'),
    path('audit/', views.audit_log, name='admin_audit'),
    path('users/<int:user_id>/', views.user_detail, name='admin_user_detail'),
    path('disputes/<int:dispute_id>/', views.dispute_detail, name='admin_dispute_detail'),
    path('users/', views.user_list, name='admin_user_list'),
    path('disputes/', views.dispute_list, name='admin_disputes'),
]

