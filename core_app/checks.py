"""Deployment-only checks: never disclose staff credential material."""
from django.conf import settings
from django.core.checks import Error, Tags, register
from django.core.exceptions import ValidationError


@register(Tags.security, deploy=True)
def staff_authenticator_configuration(app_configs, **kwargs):
    if settings.DJANGO_ENV != "production":
        return []
    from core_app.staff_mfa import cipher
    try:
        cipher()
    except ValidationError:
        return [Error("Configure a dedicated valid STAFF_MFA_KEY for production.",
                      id="core_app.E002")]
    return []
