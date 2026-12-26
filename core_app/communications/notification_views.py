"""Private, role-aware notification center and explicit preferences."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core_app.catalog_policy import ghana_markets
from core_app.grants import actor_role
from core_app.models import (PhoneIdentity, MarketBriefingPreference, MarketPriceBriefing,
    OfferPriceEvent, NotificationRead, CommunicationLanguage, BusinessNotification)
from . import notifications as n, gateway as g, languages, support
from .phone_identity import eligible
from .mock import CommunicationDenied

ROLE_KINDS={
    "BUYER":("price_digest","buyer_order","buyer_delivery","buyer_coordination","market_briefing","support_update"),
    "SELLER":("seller_order","seller_price"),
    "ERRAND":("errand_assignment",),
    "QA":("qa_assignment","package_release"),
    "DRIVER":("driver_dispatch","driver_coordination"),
}
ROLE_TITLE={"BUYER":"Buyer notifications","SELLER":"Seller notifications","ERRAND":"Collection notifications",
    "QA":"Inspection & packaging notifications","DRIVER":"Delivery notifications"}
PURPOSE_LABEL={"transactional":"Order and delivery updates","support":"Support updates","market_briefing":"Morning market briefings","marketing":"Market Day news"}


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def preferences(request):
    if not n.enabled():
        raise Http404
    user=request.user
    role=actor_role(user)
    kinds=ROLE_KINDS.get(role,())
    ordinary=eligible(user)
    claim=PhoneIdentity.objects.filter(user=user,method="MOCK_OTP",revoked_at__isnull=True).first() if ordinary else None
    if request.method=="POST":
        action=request.POST.get("action")
        if action=="read":
            try:
                with transaction.atomic():
                    notice=BusinessNotification.objects.filter(pk=request.POST.get("notice"),recipient=user,
                        kind__in=kinds).exclude(outcome="suppressed").first()
                    if not notice or not n.source_allowed(notice,user):
                        raise PermissionDenied
                    NotificationRead.objects.get_or_create(notice=notice, defaults={"read_at": timezone.now()})
            except (ValueError,ValidationError):
                return HttpResponseBadRequest("Invalid notification.")
            return redirect("communication_preferences")
        if not ordinary:
            raise PermissionDenied
        try:
            if action=="market":
                raw=request.POST.get("market","")
                if raw and (not raw.isascii() or not raw.isdecimal() or len(raw)>18):
                    raise ValueError
                n.choose_market(user.pk,int(raw) if raw else None)
            elif action=="consent" and claim:
                g.record_consent(actor_id=user.pk,claim_id=claim.pk,channel=request.POST.get("channel"),
                    purpose=request.POST.get("purpose"),decision=request.POST.get("decision"))
            elif action=="language":
                languages.choose(user.pk,request.POST.get("locale"),request.POST.get("fallback")=="yes")
            else:raise PermissionDenied
        except (CommunicationDenied,ValidationError,ValueError):
            return HttpResponseBadRequest("Invalid communication preference.")
        return redirect("communication_preferences")
    choices=[]
    if claim:
        for purpose in g.PURPOSES:
            channels=[]
            for channel in g.CHANNELS:
                evidence=g._latest(claim.pk,channel,purpose)
                channels.append({"purpose":purpose,"channel":channel,"label":"WhatsApp" if channel=="whatsapp" else "SMS",
                    "subscribed":bool(evidence and evidence.decision=="opt_in" and evidence.policy_version==g.POLICY_VERSION)})
            choices.append({"label":PURPOSE_LABEL[purpose],"channels":channels})
    selection=MarketBriefingPreference.objects.filter(user=user).first() if ordinary else None
    language=CommunicationLanguage.objects.filter(user=user).first() if ordinary else None
    candidates=n.visible(user,kinds=kinds)
    reads=set(NotificationRead.objects.filter(notice_id__in=[v.pk for v in candidates]).values_list("notice_id",flat=True))
    unread=sum(v.pk not in reads for v in candidates)
    notices=[]
    only_unread=request.GET.get("filter")=="unread"
    for notice in candidates:
        if only_unread and notice.pk in reads:continue
        briefing=MarketPriceBriefing.objects.filter(pk=notice.source_id).select_related("market").first() if notice.kind=="market_briefing" else None
        price=OfferPriceEvent.objects.filter(pk=notice.source_id).first() if notice.kind=="seller_price" else None
        lines=[]
        if notice.kind=="price_digest":
            from core_app.intelligence.notifications import digest_lines
            lines=digest_lines(notice,user)
            if not lines:
                continue
        notices.append({"digest":lines,"id":notice.pk,"text":n.COPY[notice.kind],"date":notice.observed_at,"briefing":briefing,"price":price,
            "read":notice.pk in reads,"kind":notice.kind})
    from core_app.intelligence.notifications import enabled as briefing_enabled
    return render(request,"core_app/communication_preferences.html",{"watch_enabled":briefing_enabled() and (ordinary or role=="SELLER"),"ordinary":ordinary,"claim":bool(claim),"role_title":ROLE_TITLE.get(role,"Notifications"),
        "choices":choices,"markets":ghana_markets().order_by("name","pk") if ordinary else [],
        "selection":selection,"notices":notices,"unread":unread,"recent_count":len(candidates),"only_unread":only_unread,
        "language":language,"languages":languages.LANGUAGES,"support_enabled":support.enabled() and role=="BUYER"})
