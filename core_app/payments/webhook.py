"""Strict signed synthetic webhook; live PSP signatures intentionally unimplemented."""
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone as utc
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .checkout import apply_callback, enabled
from .mock import PaymentDenied


def signature(key, timestamp, body):
    return hmac.new(bytes.fromhex(key), b"md9-mock:" + timestamp.encode("ascii") + b":" + body,
                    hashlib.sha256).hexdigest()


def unique_pairs(pairs):
    out = {}
    for k,v in pairs:
        if k in out:
            raise ValueError("Duplicate callback field")
        out[k] = v
    return out


@csrf_exempt
@never_cache
@require_POST
def mock_payment_webhook(request):
    key = settings.MD9_WEBHOOK_KEY
    if not enabled() or not re.fullmatch(r"[0-9a-f]{64}",key):
        raise Http404
    timestamp = request.headers.get("X-MD9-Timestamp","")
    signed = request.headers.get("X-MD9-Signature","")
    if (not re.fullmatch(r"[0-9]{1,12}",timestamp) or not re.fullmatch(r"[0-9a-f]{64}",signed)
            or abs(int(timezone.now().timestamp())-int(timestamp))>300):
        return HttpResponse(status=403)
    if request.content_type != "application/json":
        return HttpResponse(status=415)
    length=request.META.get("CONTENT_LENGTH","")
    if not re.fullmatch(r"[0-9]{1,6}",length) or not 0<int(length)<=4096:
        return HttpResponse(status=413)
    body=request.body
    if len(body)!=int(length) or not hmac.compare_digest(signature(key,timestamp,body),signed):
        return HttpResponse(status=403)
    try:
        payload=json.loads(body.decode("utf-8"),object_pairs_hook=unique_pairs)
        if (type(payload) is not dict or set(payload)!={"event_key","intent_id","reference","status","amount_minor","currency"}
           or type(payload["amount_minor"]) is not int
           or any(type(payload[k]) is not str or len(payload[k])>64 for k in payload if k!="amount_minor")):
            raise ValueError
        event_key=UUID(payload["event_key"])
        intent_id=UUID(payload["intent_id"])
        if event_key.int==0 or intent_id.int==0:
            raise ValueError
        apply_callback(event_key=event_key,intent_id=intent_id,reference=payload["reference"],
            status=payload["status"],amount_minor=payload["amount_minor"],currency=payload["currency"],
            digest=hashlib.sha256(body).hexdigest(),signed_at=datetime.fromtimestamp(int(timestamp),tz=utc.utc))
    except (ValueError,UnicodeError,RecursionError,PaymentDenied,IntegrityError):
        return HttpResponse(status=400)
    return HttpResponse(status=204)
