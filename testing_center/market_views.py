"""An isolated surface for the marketplace, shared by local and field listeners."""

from base64 import b64encode
from decimal import InvalidOperation

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from core_app.measurements import offer_measurement
from core_app.payments.mock import PaymentDenied
from core_app.utils.catalog_images import candidate_bytes

from . import evidence, market, operations
from .access import current, locked, record, require
from .market_seed import FINANCE, boundary
from .models import MarketTrial, Membership
from .views import local, page
from .workspace import SEATS, build, clean


def trials(member, request):
    scope = Q(pk__in=[])
    for seat in SEATS:
        if seat.split("-")[0] == member.role:
            scope |= Q(**{"round__roster__" + seat: member.pk})
    entries = MarketTrial.objects.filter(scope, round__campaign__archived=False).exclude(
        round__campaign__runs__founderdecision__verdict="hold"
    )
    if hasattr(request, "field_campaign"):
        entries = entries.filter(round__campaign_id=request.field_campaign)
    return entries.select_related("round__campaign", "market", "order", "buyer")


@local
@require_http_methods(["GET", "POST"])
@transaction.atomic
def marketplace(request, pk):
    gate = locked()
    boundary()
    member = current(request)
    if not member:
        raise Http404
    t = get_object_or_404(trials(member, request), pk=pk)
    require(t.round.build == build())
    roster = t.round.roster
    seat = next(s for s in SEATS if roster[s] == member.pk and s.split("-")[0] == member.role)
    turn, title, label = market.FLOW[t.phase]
    if request.method == "POST":
        submitted = request.POST.get("revision", "")
        if not submitted.isascii() or not submitted.isdigit() or len(submitted) > 10:
            return HttpResponse("Missing revision.", status=400)
        action = request.POST.get("action")
        # Other seats may file feedback without invalidating an in-progress order form.
        gap = t.revision - int(submitted)
        if (
            action != "critical"
            and gap
            and (
                gap < 0
                or gap
                != t.events.filter(revision__gte=int(submitted), action="feedback")
                .exclude(member=member)
                .count()
            )
        ):
            return HttpResponse("The market changed. Refresh before submitting again.", status=409)
        feedback = action in ("feedback", "critical")
        if feedback:
            note = clean(request.POST, "note")
            attachment = evidence.capture(request)
        else:
            require(turn == seat and not request.FILES)
            if turn in FINANCE:
                seats = [s for s in SEATS if s in FINANCE]
                require(
                    Membership.objects.filter(
                        pk__in=[roster[s] for s in seats],
                        joined__isnull=False,
                        tester__active=True,
                        role="finance",
                    ).count()
                    == 3
                )
            note = ""
            try:
                with transaction.atomic():
                    phase = market.execute(t, action, request.POST)
            except (
                ValueError,
                ValidationError,
                KeyError,
                InvalidOperation,
                PaymentDenied,
                ObjectDoesNotExist,
            ):
                return HttpResponse(
                    "Check your selection, quantity, stock or quote. Go back and refresh.", status=400
                )
            if action == "advance":
                action = t.phase
            t.phase = phase
        entry = t.events.create(member=member, seat=seat, action=action, revision=t.revision, note=note)
        t.revision += 1
        t.save()
        record(gate, f"market #{entry.pk}", member, "tester")
        if action == "critical":
            operations.contain("P0", f"market-{entry.pk}")
        if feedback and attachment:
            evidence.store(None, attachment, market_action=entry)
        return redirect(request.path)
    if "pulse" in request.GET:
        return JsonResponse({"revision": t.revision})
    products, lines, fee, total = [], [], None, None
    query = request.GET.get("q", "")[:60]
    if seat == turn and t.phase in ("shop", "quote", "store"):
        items = {} if seat == "seller" else market.basket(t)[1].items
        if items:
            lines, _, fee, total = market.ordering.cart_lines(items)
        products = list(market.offers(t).filter(name__icontains=query))
        for product in products:
            product.quantity = items.get(str(product.pk))
            product.rule = offer_measurement(product)
            if product.catalog.image_approved:
                try:
                    product.preview = b64encode(candidate_bytes(product.catalog)).decode("ascii")
                except ValueError:
                    pass  # No media URLs or unverified image bytes in the tester surface.
    return page(
        request,
        "market",
        trial=t,
        phase=t.phase,
        seat=seat,
        turn=turn,
        active=seat == turn,
        title=title,
        label=label,
        products=products,
        query=query,
        lines=lines,
        fee=fee,
        total=total,
        extra=market.EXTRA.get(t.phase, ()),
        reports=t.events.filter(member=member).exclude(note="").select_related("image").order_by("-pk"),
    )
