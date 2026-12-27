from datetime import datetime, timedelta
from django import forms
from django.conf import settings
from django.db.models import Count, Min
from .access import scoped_duties
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect, Http404
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from core_app.catalog_policy import eligible_catalog
from core_app.grants import actor_role
from core_app.location_service import scoped_locations
from core_app.models import CollectionAssignment, Market
from .collection import (
    ACCRA,
    SCALES,
    assign,
    authorize,
    collectors,
    sample_offers,
    sellers,
    submit,
    today,
)


class Quote(forms.Form):
    task = forms.UUIDField(widget=forms.HiddenInput)
    count = forms.IntegerField(
        min_value=1, max_value=100000, label="Quantity", initial=1
    )
    unit = forms.ChoiceField(label="Measure")
    total = forms.DecimalField(
        min_value=None,
        max_digits=10,
        decimal_places=2,
        label="Total quoted (GHS)",
        widget=forms.NumberInput(
            attrs={"inputmode": "decimal", "min": "0.01", "step": "0.01"}
        ),
    )
    clock = forms.TimeField(
        label="Observed today (Ghana time)",
        input_formats=["%H:%M"],
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    attested = forms.BooleanField(
        label="I heard or saw this public retail price. It excludes private costs and negotiated rates."
    )


class Allocation(forms.Form):
    collector = forms.IntegerField(min_value=1)
    seller = forms.IntegerField(min_value=1)
    catalog = forms.IntegerField(min_value=1)


def page(request, market_id, management):
    actor = request.user
    if actor_role(actor) != "ADMIN_STAFF":
        raise PermissionDenied
    authorize(actor, market_id, "PRICE_ADMIN" if management else "PRICE_COLLECT")
    market = Market.objects.get(pk=market_id)
    day = today()
    tasks = (
        CollectionAssignment.objects.filter(market=market, day=day)
        .select_related("seller", "catalog", "receipt")
        .order_by("recorded_at", "pk")
    )
    data = {"market": market, "day": day, "management": management}
    if management:
        if request.method == "POST":
            form = Allocation(request.POST)
            if form.is_valid():
                fields = form.cleaned_data
                try:
                    assign(
                        actor,
                        market_id,
                        fields["collector"],
                        fields["seller"],
                        fields["catalog"],
                    )
                    return HttpResponseRedirect(request.path)
                except (ValueError, ObjectDoesNotExist):
                    pass
            data["error"] = (
                "Check eligibility, the daily limit and existing assignments."
            )
        search = request.GET.get("stall", "").strip()[:60]
        data.update(
            collectors=collectors(market_id)
            .select_related("user")
            .order_by("user_id")[:100],
            catalogs=eligible_catalog().order_by("name")[:200],
            sellers=sellers(market_id)
            .filter(stall_name__icontains=search)
            .order_by("stall_name", "pk")[:100],
            search=search,
        )
    else:
        tasks = tasks.filter(collector=actor)
        data["landmark"] = (
            scoped_locations(actor)
            .filter(kind="MARKET", market_id=market_id)
            .values_list("landmark", flat=True)
            .first()
        )
        if request.method == "POST" and request.POST.get("action") == "offers":
            sample_offers(actor, market_id)
            return HttpResponseRedirect(request.path + "?sampled=1")
        key = (
            request.POST.get("task")
            if request.method == "POST"
            else request.GET.get("task")
        )
        if key or request.method == "POST":
            try:
                pk = forms.UUIDField(required=True).clean(key)
                task = tasks.get(pk=pk)
            except (forms.ValidationError, ObjectDoesNotExist):
                raise Http404
            form = Quote(
                request.POST if request.method == "POST" else None,
                initial={
                    "task": task.pk,
                    "clock": timezone.now()
                    .astimezone(ACCRA)
                    .time()
                    .replace(second=0, microsecond=0),
                },
            )
            form.fields["unit"].choices = [(u, u) for u in SCALES[task.unit]]
            if request.method == "POST" and form.is_valid():
                fields = form.cleaned_data
                clock = fields.pop("clock")
                fields.pop("task")
                try:
                    submit(
                        actor,
                        market_id,
                        pk,
                        observed_at=datetime.combine(day, clock, ACCRA),
                        **fields
                    )
                    if request.headers.get("X-Quote-Request") == "1":
                        return HttpResponse(status=204)
                    return HttpResponseRedirect(request.path + "?saved=" + str(pk))
                except (ValueError, ObjectDoesNotExist):
                    form.add_error(
                        None,
                        "Check the time, quantity increment and exact unit price. A saved quote cannot be overwritten.",
                    )
            if (
                request.method == "POST"
                and request.headers.get("X-Quote-Request") == "1"
            ):
                return HttpResponse(status=422)
            data.update(task=task, form=form)
        data["saved"] = str(request.GET.get("saved", "")) in {
            str(pk)
            for pk in tasks.filter(receipt__isnull=False).values_list("pk", flat=True)[
                :60
            ]
        }
        data["sampled"] = request.GET.get("sampled") == "1"
    data.update(
        total=tasks.count(),
        done=tasks.filter(receipt__isnull=False).count(),
        queue=Paginator(tasks, 20).get_page(request.GET.get("page")),
    )
    response = render(request, "intelligence/collection.html", data)
    response["Referrer-Policy"] = "same-origin"
    return response


def private(view):
    return never_cache(
        login_required(
            require_http_methods(["GET", "POST"])(
                csrf_protect(transaction.atomic(view))
            )
        )
    )


@private
def desk(request, market_id):
    return page(request, market_id, False)


@private
def manage(request, market_id):
    return page(request, market_id, True)


@private
def markets(request):
    """Expose only a staff member's own current collection workspaces."""
    if (
        settings.DJANGO_ENV not in ("development", "test")
        or actor_role(request.user) != "ADMIN_STAFF"
    ):
        raise PermissionDenied
    duties = (
        scoped_duties(request.user)
        .values("market_id")
        .annotate(
            n=Count("capabilities__code", distinct=True), duty=Min("capabilities__code")
        )
        .filter(
            n=1,
            duty__in=("PRICE_ADMIN", "PRICE_COLLECT", "PRICE_VERIFY", "PRICE_PUBLISH"),
        )
        .order_by("market_id")
    )
    page_obj = Paginator(duties, 50).get_page(request.GET.get("page"))
    codes = {item["market_id"]: item["duty"] for item in page_obj}
    if not codes:
        raise PermissionDenied
    destinations = {
        "PRICE_ADMIN": "price_assignments",
        "PRICE_COLLECT": "price_collection",
        "PRICE_VERIFY": "price_verification",
        "PRICE_PUBLISH": "price_preview",
    }
    links = [
        (market, destinations[codes[market.pk]])
        for market in Market.objects.filter(pk__in=codes).order_by("pk")
    ]
    return render(
        request, "intelligence/markets.html", {"links": links, "queue": page_obj}
    )


def quality_context(request, market_id, duty):
    if actor_role(request.user) != "ADMIN_STAFF":
        raise PermissionDenied
    authorize(request.user, market_id, duty)
    return {"market": Market.objects.get(pk=market_id), "day": today()}


@private
def source_quality(request, market_id):
    from .quality import monitor

    data = quality_context(request, market_id, "PRICE_ADMIN")
    data.update(
        summary=monitor(request.user, market_id),
        title="Source quality",
        management=True,
    )
    return render(request, "intelligence/quality.html", data)


def selected(request, rows):
    key = (
        request.POST.get("item")
        if request.method == "POST"
        else request.GET.get("item")
    )
    if key is None and request.method == "GET":
        return None
    try:
        return rows.get(pk=forms.UUIDField().clean(key))
    except (forms.ValidationError, ObjectDoesNotExist):
        raise Http404


@private
def verification(request, market_id):
    from core_app.models import PriceObservation
    from .quality import independent, screen
    from .verification import review

    data = quality_context(request, market_id, "PRICE_VERIFY")
    held = request.GET.get("queue") == "held"
    rows = (
        PriceObservation.objects.filter(market_id=market_id, replacement__isnull=True)
        .select_related("catalog", "review__quality")
        .order_by("-recorded_at", "pk")
    )
    if held:
        rows = rows.filter(review__outcome__in=("outlier", "rejected"))
    else:
        rows = rows.filter(review__isnull=True)
    row = selected(request, rows)
    if row:
        independent(request.user, row)
        if request.method == "POST":
            if held:
                raise Http404
            reason = request.POST.get("reason", "")
            outcome = {"confirmed": "verified", "quarantine": "outlier"}.get(
                reason, "rejected"
            )
            try:
                review(request.user, market_id, row.pk, outcome, reason=reason)
                return HttpResponseRedirect(request.path)
            except ValueError:
                data["error"] = (
                    "Decision unavailable. Check the current evidence and choose a permitted outcome."
                )
        if not held:
            finding = screen(row)
            data.update(
                finding=finding,
                can_return=row.source == "field"
                and not row.corrects_id
                and finding.code in ("clear", "limited", "anomaly"),
            )
    data.update(
        title="Held evidence" if held else "Independent review",
        held=held,
        row=row,
        queue=Paginator(rows, 20).get_page(request.GET.get("page")),
    )
    return render(request, "intelligence/quality.html", data)


@private
def corrections(request, market_id):
    from core_app.models import PriceObservation
    from .observations import correct

    data = quality_context(request, market_id, "PRICE_COLLECT")
    rows = (
        PriceObservation.objects.filter(
            market_id=market_id,
            actor=request.user,
            source="field",
            replacement__isnull=True,
            observed_at__gte=timezone.now() - timedelta(hours=24),
            review__outcome="rejected",
            review__quality__reason="wrong_price",
        )
        .select_related("catalog", "receipt")
        .order_by("-observed_at", "pk")
    )
    row = selected(request, rows)
    if request.method == "POST":
        try:
            if request.POST.get("attest") != "yes":
                raise ValueError
            correct(
                request.user, market_id, row.pk, price=request.POST.get("amount", "")
            )
            return HttpResponseRedirect(request.path)
        except (ObjectDoesNotExist, ValueError):
            data["error"] = (
                "Confirm a changed public total with an exact unit price. Expired quotes require a new visit."
            )
    data.update(
        title="Requested corrections",
        correction=True,
        row=row,
        queue=Paginator(rows, 20).get_page(request.GET.get("page")),
    )
    return render(request, "intelligence/quality.html", data)


@private
def references(request, market_id):
    from core_app.models import ReferenceSnapshot
    from .references import capture, _eligible, Suppressed
    from .reports import current, history, availability, category_change, compare

    data = quality_context(request, market_id, "PRICE_ADMIN")
    data.update(
        title="Reference prices", products=eligible_catalog().order_by("name")[:200]
    )
    source = request.GET.get("source", "field")
    if source not in ("field", "offer"):
        raise Http404
    data["source"] = source
    if "product" in request.GET or request.method == "POST":
        try:
            product = eligible_catalog().get(
                pk=forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(
                    request.GET.get("product")
                )
            )
        except (forms.ValidationError, ObjectDoesNotExist):
            raise Http404
        data["product"] = product
        try:
            if request.method == "POST":
                groups = {
                    int(k[6:]): int(v)
                    for k, v in request.POST.items()
                    if k.startswith("group_")
                }
                capture(
                    request.user,
                    market_id,
                    product.pk,
                    source,
                    groups=groups,
                    standard_retail=request.POST.get("attested") == "yes",
                )
                return HttpResponseRedirect(request.get_full_path())
            data["point"] = current(request.user, market_id, product.pk, source)
            if not ReferenceSnapshot.objects.filter(
                market_id=market_id, catalog=product, source=source, day=today()
            ).exists():
                rows = _eligible(market_id, product, source, timezone.now())
                data["sellers"] = sorted({r.seller_id for r in rows})
        except (Suppressed, ValueError):
            data["error"] = (
                "No eligible reference. Check group independence, retail comparability and observation quality."
            )
        data["history"] = history(request.user, market_id, product.pk, source)
        others = (
            Market.objects.filter(
                pk__in=scoped_duties(request.user)
                .filter(capabilities__code="PRICE_ADMIN")
                .values("market_id")
            )
            .exclude(pk=market_id)
            .order_by("name")[:50]
        )
        data["others"] = others
        if request.method == "GET" and request.GET.get("details") == "category":
            try:
                matrix = availability(
                    request.user, market_id, product.category_id, source
                )
                data["available"] = sum(p is not None for p in matrix.values())
                data["catalog_size"] = len(matrix)
                data["movement"] = category_change(
                    request.user, market_id, product.category_id, source
                )
            except Suppressed:
                data["error"] = "Category unavailable."
        if request.method == "GET" and request.GET.get("other"):
            try:
                other = forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(
                    request.GET["other"]
                )
                pair = compare(request.user, [market_id, other], product.pk, source)
            except (forms.ValidationError, ValueError):
                raise Http404
            if pair:
                data.update(
                    other_market=Market.objects.get(pk=other),
                    peer=pair[1][0],
                    difference=pair[1][1],
                    change=pair[1][2],
                )
            else:
                data["error"] = "Comparable current samples are unavailable."

    return render(request, "intelligence/references.html", data)


@private
def preview(request, market_id):
    from core_app.models import ReferenceSnapshot
    from .publication import decide

    data = quality_context(request, market_id, "PRICE_PUBLISH")
    from .notifications import enabled
    from core_app.models import MorningEdition

    if enabled():
        data["briefings"] = True
        data["edition"] = MorningEdition.objects.filter(
            market_id=market_id, day=today()
        ).first()
        if request.GET.get("schedule") == "unavailable":
            data["error"] = "Check the morning window and your approved snapshots."
    rows = (
        ReferenceSnapshot.objects.filter(market_id=market_id)
        .exclude(dispositions__action="withdraw")
        .select_related("catalog")
        .order_by("-day", "pk")
    )
    row = selected(request, rows)
    if row:
        if request.method == "POST":
            try:
                decide(
                    request.user,
                    market_id,
                    row.pk,
                    request.POST.get("action"),
                    checked=request.POST.get("checked") == "yes",
                )
                return HttpResponseRedirect(request.path)
            except ValueError:
                data["error"] = (
                    "This snapshot cannot be approved. Check its age, membership and review status."
                )
        data["mapping"] = (
            row.members.order_by("group_number", "observation__seller_id")
            .values_list("observation__seller_id", "group_number")
            .distinct()
        )
        data["can_preview"] = row.day == today() and not row.dispositions.exists()
    data.update(
        publisher=True,
        title="Preview controls",
        snapshot=row,
        queue=Paginator(rows, 20).get_page(request.GET.get("page")),
    )
    return render(request, "intelligence/references.html", data)
