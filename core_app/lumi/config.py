"""No credential, live endpoint or provider import path is accepted."""

from django.core.exceptions import ImproperlyConfigured


def load(environment, values):
    mode = values.get("MD11_LUMI_MODE", "disabled")
    stop = values.get("MD11_LUMI_STOP", "1")
    if mode not in ("disabled", "mock") or stop not in ("0", "1"):
        raise ImproperlyConfigured("Invalid Lumi configuration")
    if mode == "mock" and environment not in ("test", "development"):
        raise ImproperlyConfigured("Lumi rehearsal is restricted to local environments")
    return mode, stop == "1"


def enabled():
    from django.conf import settings

    return (
        settings.DJANGO_ENV in ("development", "test")
        and getattr(settings, "MD11_LUMI_MODE", None) == "mock"
        and getattr(settings, "MD11_LUMI_STOP", True) is False
    )
