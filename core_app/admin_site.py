"""Technical Django admin is separate from operational authority."""
from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError, PermissionDenied
from django.shortcuts import redirect
from core_app.grants import grants_for
from core_app.staff_mfa import staff_gate


class GrantedAdminLoginForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not grants_for(user, "DJANGO_ADMIN").filter(scope="TECHNICAL").exists():
            raise ValidationError("Technical administration access is not granted.", code="invalid_login")


class GrantedAdminSite(AdminSite):
    login_form = GrantedAdminLoginForm

    def has_permission(self, request):
        return (super().has_permission(request) and staff_gate(request.user, "DJANGO_ADMIN") and
                (settings.DJANGO_ENV != "production" or not request.user.is_superuser))

    def login(self, request, extra_context=None):
        if (request.user.is_authenticated and grants_for(request.user, "DJANGO_ADMIN").exists()
                and not staff_gate(request.user, "DJANGO_ADMIN")):
            return redirect("staff_mfa")
        return super().login(request, extra_context)

    def admin_view(self, view, cacheable=False):
        def guarded(request, *args, **kwargs):
            # Approved technical grants have read-only inspection; operational
            # changes use audited services, not unrestricted Django CRUD.
            if request.method not in ("GET", "HEAD", "OPTIONS") and view.__name__ != "logout":
                if (settings.DJANGO_ENV == "production" or
                        grants_for(request.user, "DJANGO_ADMIN").filter(source="APPROVED").exists()):
                    raise PermissionDenied("Technical administration is read only")
            return view(request, *args, **kwargs)
        return super().admin_view(guarded, cacheable)
