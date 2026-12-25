"""Reserved MD10 integration. No MD8 capture or provider side effects."""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from .access import require


@transaction.atomic
def publish(actor, market_id):
    require(actor, market_id, "PRICE_PUBLISH")
    raise PermissionDenied("Market intelligence release disabled")
