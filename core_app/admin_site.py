"""Technical Django admin is separate from the marketplace operations role."""
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from core_app.grants import grants_for


class GrantedAdminLoginForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not grants_for(user, "DJANGO_ADMIN").filter(scope="TECHNICAL").exists():
            raise ValidationError("Technical administration access is not granted.", code="invalid_login")


class GrantedAdminSite(AdminSite):
    login_form = GrantedAdminLoginForm

    def has_permission(self, request):
        return (super().has_permission(request) and
                grants_for(request.user, "DJANGO_ADMIN").filter(scope="TECHNICAL").exists())

