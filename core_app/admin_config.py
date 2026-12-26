from django.contrib.admin.apps import AdminConfig


class MarketDayAdminConfig(AdminConfig):
    default_site = "core_app.admin_site.GrantedAdminSite"
