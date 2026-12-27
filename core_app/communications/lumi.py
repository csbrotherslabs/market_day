"""Synthetic signed inbound metadata only. No LLM, account access or action execution."""
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone as utc
from uuid import UUID
from django.contrib.auth.models import User
from django.db import transaction, IntegrityError
from django.http import HttpResponse, Http404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_POST
from core_app.auth_security import _consume
from core_app.models import LumiInboundIntent, PhoneIdentity
from .gateway import enabled
from .phone_identity import eligible
from .webhook import _signature, _unique_pairs
from .mock import CommunicationDenied

# Domain separation from delivery receipt signature; not real Meta protocol.
INTENTS=("ORDER_STATUS","MARKET_PRICES","SUPPORT","OTHER")


EXTENDED=("PRODUCT_SEARCH","SHOPPING_LIST","SELLER_BRIEFING")


def extended_digest(event,claim,intent):
    # Bind the normalized signed metadata to the existing OTHER disposition.
    return hashlib.sha256(f"md12.intent.v1/{event}/{claim}/{intent}".encode()).hexdigest()


def extended_enabled():
    from django.conf import settings
    from django.db import connection
    from core_app.lumi.config import enabled as assistant_enabled
    return (assistant_enabled() and settings.MD12_SYNTHETIC is True and connection.vendor=="postgresql"
            and type(settings.MD12_SUSPEND) is tuple
            and not {"handoff","whatsapp"}.intersection(settings.MD12_SUSPEND))


def metadata_allowed(user,intent):
    if intent!="SELLER_BRIEFING":
        return eligible(user)
    # A seller may leave an inert pointer only. No login, messaging or account rights.
    from core_app.grants import grants_for
    return (extended_enabled() and user.is_active and not user.is_staff and not user.is_superuser
            and grants_for(user,"SELLER").filter(scope="OWNED").exists()
            and not user.role_grants.exclude(role__in=("SELLER","BUYER")).exists())


@transaction.atomic
def record(event_key,claim_id,intent,signed_at,digest):
    if (not enabled() or intent not in INTENTS+EXTENDED or not isinstance(event_key,UUID) or not isinstance(claim_id,UUID)
            or not isinstance(signed_at,datetime) or signed_at.utcoffset() is None
            or not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest)
            or abs((timezone.now()-signed_at).total_seconds())>300):
        raise CommunicationDenied("Mock intent unavailable")
    snapshot=PhoneIdentity.objects.filter(pk=claim_id,method="MOCK_OTP",revoked_at__isnull=True).values("user_id").first()
    if not snapshot:raise CommunicationDenied("Mock intent unavailable")
    user=User.objects.select_for_update().get(pk=snapshot["user_id"])
    claim=PhoneIdentity.objects.filter(pk=claim_id,user=user,method="MOCK_OTP",revoked_at__isnull=True).first()
    if not claim or not metadata_allowed(user,intent):
        raise CommunicationDenied("Mock intent unavailable")
    if intent in EXTENDED:
        if not extended_enabled():
            raise CommunicationDenied("Mock intent unavailable")
        digest=extended_digest(event_key,claim_id,intent)
        intent="OTHER"
    prior=LumiInboundIntent.objects.filter(pk=event_key).first()
    if prior:
        if (prior.claim_id,prior.intent,prior.payload_digest)!=(claim.pk,intent,digest):
            raise CommunicationDenied("Conflicting mock intent")
        return False
    if not _consume("lumi-inbound","claim",str(claim.pk),900,20) or not _consume("lumi-inbound","global","all",900,500):
        return False
    LumiInboundIntent.objects.create(event_key=event_key,claim=claim,intent=intent,payload_digest=digest,
        signed_at=signed_at,received_at=timezone.now())
    return True


@csrf_exempt
@require_POST
@never_cache
@sensitive_variables()
def mock_inbound(request):
    if not enabled():raise Http404
    ts=request.headers.get("X-MD8-Timestamp","")
    sig=request.headers.get("X-MD8-Signature","")
    if (not re.fullmatch(r"[0-9]{1,12}",ts) or not re.fullmatch(r"[0-9a-f]{64}",sig)
            or abs(int(timezone.now().timestamp())-int(ts))>300):
        return HttpResponse(status=403)
    if request.content_type!="application/json":return HttpResponse(status=415)
    length=request.META.get("CONTENT_LENGTH","")
    if not re.fullmatch(r"[0-9]{1,4}",length) or not 0<int(length)<=1024:return HttpResponse(status=413)
    body=request.body
    if len(body)!=int(length):return HttpResponse(status=413)
    if not hmac.compare_digest(_signature("mock_lumi_inbound",ts,body),sig):return HttpResponse(status=403)
    try:
        p=json.loads(body.decode("utf-8"),object_pairs_hook=_unique_pairs)
        if type(p) is not dict or set(p)!={"event_key","claim_id","intent"} or any(type(v) is not str or len(v)>36 for v in p.values()):
            raise ValueError
        record(UUID(p["event_key"]),UUID(p["claim_id"]),p["intent"],datetime.fromtimestamp(int(ts),tz=utc.utc),
            hashlib.sha256(body).hexdigest())
    except (ValueError,UnicodeError,RecursionError,CommunicationDenied,IntegrityError):
        return HttpResponse(status=400)
    # No customer data, conversation, auth session, external send or business action.
    return HttpResponse(status=204)
