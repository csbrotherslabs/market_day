"""Private market watch and explicit publisher scheduling."""

from django import forms
from django.core.exceptions import PermissionDenied, ObjectDoesNotExist
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST
from core_app.catalog_policy import eligible_catalog, ghana_markets
from core_app.communications.phone_identity import eligible
from core_app.grants import actor_role
from core_app.models import MarketBriefingPreference, PriceWatch
from .notifications import enabled, fanout, seller_insights, watch
from .views import private, quality_context


@private
def watches(request):
    if not enabled():
        raise Http404
    user = request.user
    role = actor_role(user)
    if role == "SELLER" and request.method == "GET":
        return render(
            request,
            "intelligence/watches.html",
            dict(seller=True, lines=seller_insights(user)),
        )
    if role != "BUYER" or not eligible(user):
        raise PermissionDenied
    selected = (
        MarketBriefingPreference.objects.filter(user=user, market__in=ghana_markets())
        .select_related("market")
        .first()
    )
    data = {"selection": selected}
    if request.method == "POST":
        if not selected:
            raise PermissionDenied
        try:
            identity = forms.IntegerField(min_value=1, max_value=2**63 - 1)
            if identity.clean(request.POST.get("market")) != selected.market_id:
                raise ValueError
            active = request.POST.get("action") == "save"
            if not active and request.POST.get("action") != "stop":
                raise ValueError
            watch(
                user,
                selected.market_id,
                identity.clean(request.POST.get("product")),
                source=request.POST.get("source", "field"),
                threshold=forms.IntegerField(min_value=1, max_value=100).clean(
                    request.POST.get("threshold", "5")
                ),
                alerts_only=request.POST.get("only") == "yes",
                active=active,
            )
            return HttpResponseRedirect(request.path)
        except (forms.ValidationError, ValueError, ObjectDoesNotExist):
            data["error"] = (
                "Check the market, product and threshold. Up to ten products can be watched per market."
            )
    if selected:
        data.update(
            products=eligible_catalog().order_by("name")[:200],
            watches=PriceWatch.objects.filter(
                user=user, market_id=selected.market_id, active=True
            )
            .select_related("catalog")
            .order_by("catalog__name")[:10],
        )
    return render(request, "intelligence/watches.html", data)


@private
@require_POST
def schedule(request, market_id):
    quality_context(request, market_id, "PRICE_PUBLISH")
    if not enabled():
        raise Http404
    try:
        hour = forms.IntegerField(min_value=6, max_value=11).clean(
            request.POST.get("hour")
        )
        if request.POST.get("confirmed") != "yes":
            raise ValueError
        fanout(request.user, market_id, hour=hour)
    except (forms.ValidationError, ValueError):
        return HttpResponseRedirect(
            reverse("price_preview", args=[market_id]) + "?schedule=unavailable"
        )
    return HttpResponseRedirect(reverse("price_preview", args=[market_id]))
