"""Strict synthetic webhook contract; NOT a live Meta or SMS signature implementation."""
import base64
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone as utc

from django.conf import settings
from django.db import IntegrityError
from django.http import HttpResponse, Http404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_POST

from .gateway import apply_event, enabled
from .mock import CommunicationDenied

MAX_BODY = 4096
WINDOW_SECONDS = 300


def _signature(provider, timestamp, body):
    key = base64.urlsafe_b64decode(settings.MD8_WEBHOOK_KEY)
    return hmac.new(key, b"md8-mock:" + provider.encode("ascii") + b":" + timestamp.encode("ascii") + b":" + body,
                    hashlib.sha256).hexdigest()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate callback field")
        result[key] = value
    return result


@csrf_exempt  # machine-only signed request, no cookie/session authentication
@never_cache
@require_POST
@sensitive_variables()
def mock_webhook(request, provider):
    if not enabled() or provider not in ("mock_meta", "mock_sms"):
        raise Http404
    timestamp = request.headers.get("X-MD8-Timestamp", "")
    signature = request.headers.get("X-MD8-Signature", "")
    if not re.fullmatch(r"[0-9]{1,12}", timestamp) or not re.fullmatch(r"[0-9a-f]{64}", signature):
        return HttpResponse(status=403)
    if abs(int(timezone.now().timestamp())-int(timestamp)) > WINDOW_SECONDS:
        return HttpResponse(status=403)
    if request.content_type != "application/json":
        return HttpResponse(status=415)
    length = request.META.get("CONTENT_LENGTH", "")
    if not re.fullmatch(r"[0-9]{1,8}", length) or not 0 < int(length) <= MAX_BODY:
        return HttpResponse(status=413)
    body = request.body
    if len(body) != int(length) or len(body) > MAX_BODY:
        return HttpResponse(status=413)
    if not hmac.compare_digest(_signature(provider, timestamp, body), signature):
        return HttpResponse(status=403)
    # Authenticate the exact bytes before decoding or performing database work.
    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if (type(payload) is not dict or set(payload) != {"event_key", "attempt_id", "reference", "state"}
                or any(type(v) is not str or len(v) > 64 for v in payload.values())
                or not re.fullmatch(r"mock_(meta|sms)-[0-9a-f]{32}", payload["reference"])):
            raise ValueError
        apply_event(provider=provider, event_key=payload["event_key"], attempt_id=payload["attempt_id"],
                    provider_reference=payload["reference"], state=payload["state"],
                    signed_at=datetime.fromtimestamp(int(timestamp), tz=utc.utc),
                    payload_digest=hashlib.sha256(body).hexdigest())
    except (ValueError, UnicodeError, RecursionError, CommunicationDenied, IntegrityError):
        return HttpResponse(status=400)
    return HttpResponse(status=204)
