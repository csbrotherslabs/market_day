"""One DB-backed UTC-day synthetic reservation cap shared by C and D."""
from datetime import datetime, timezone as utc
from django.conf import settings
from django.utils import timezone
from django.utils.crypto import salted_hmac
from core_app.auth_security import _consume
from core_app.models import AuthThrottle

# Preserve C's counter namespace, including reservations before this upgrade.
ACTION, SCOPE, VALUE = "otp-delivery", "daily", "all"


def reserve_daily_attempt():
    config = settings.MD8_COMMUNICATION
    if settings.DJANGO_ENV not in ("development", "test") or config.mode != "mock" or settings.DEBUG:
        return False
    return _consume(ACTION, SCOPE, VALUE, 86400, config.daily_attempt_limit)


def current_usage():
    key = salted_hmac("marketday.auth.throttle", f"{ACTION}:{SCOPE}:{VALUE}", algorithm="sha256").hexdigest()
    now = timezone.now()
    start = datetime.fromtimestamp(int(now.timestamp())//86400*86400, tz=utc.utc)
    count = AuthThrottle.objects.filter(key=key, window=start).values_list("count", flat=True).first() or 0
    limit = settings.MD8_COMMUNICATION.daily_attempt_limit
    return start, count, limit, bool(limit and count*100 >= limit*settings.MD8_COMMUNICATION.alert_percent)
