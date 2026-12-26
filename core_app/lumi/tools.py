"""No operational capabilities are registered in Batch A."""

from django.core.exceptions import PermissionDenied


def resolve(name):
    raise PermissionDenied("Lumi business tools are unavailable")
