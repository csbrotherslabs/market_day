"""Private notification preference and scoped in-app preview. No public grant route."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core_app.catalog_policy import ghana_markets
from core_app.models import PhoneIdentity, MarketBriefingPreference, MarketPriceBriefing, OfferPriceEvent
from . import notifications as n, gateway as g
from .phone_identity import eligible
from .mock import CommunicationDenied


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def preferences(request):
    if not n.enabled():
        raise Http404
    user = request.user
    ordinary = eligible(user)
    claim = PhoneIdentity.objects.filter(user=user, method="MOCK_OTP", revoked_at__isnull=True).first() if ordinary else None
    if request.method == "POST":
        if not ordinary:
            raise PermissionDenied
        action = request.POST.get("action")
        try:
            if action == "market":
                raw = request.POST.get("market","")
                if raw and (not raw.isascii() or not raw.isdecimal() or len(raw)>18):
                    raise ValueError
                n.choose_market(user.pk,int(raw) if raw else None)
            elif action == "consent" and claim:
                g.record_consent(actor_id=user.pk, claim_id=claim.pk, channel=request.POST.get("channel"),
                    purpose=request.POST.get("purpose"), decision=request.POST.get("decision"))
            else:
                raise PermissionDenied
        except (CommunicationDenied, ValidationError, ValueError):
            return HttpResponseBadRequest("Invalid communication preference.")
        return redirect("communication_preferences")
    choices = []
    if claim:
        for purpose in g.PURPOSES:
            for channel in g.CHANNELS:
                evidence = g._latest(claim.pk, channel, purpose)
                choices.append({"purpose": purpose, "channel":channel,
                    "subscribed":bool(evidence and evidence.decision=="opt_in" and evidence.policy_version==g.POLICY_VERSION)})
    selection = MarketBriefingPreference.objects.filter(user=user).first() if ordinary else None
    notices = []
    for notice in n.visible(user):
        briefing = MarketPriceBriefing.objects.filter(pk=notice.source_id).select_related("market").first() if notice.kind=="market_briefing" else None
        price = OfferPriceEvent.objects.filter(pk=notice.source_id).first() if notice.kind=="seller_price" else None
        notices.append({"text":n.COPY[notice.kind],"date":notice.observed_at,"briefing":briefing,"price":price})
    return render(request,"core_app/communication_preferences.html",{"ordinary":ordinary,"claim":bool(claim),
        "choices":choices,"markets":ghana_markets().order_by("name","pk") if ordinary else [],
        "selection":selection,"notices":notices})
