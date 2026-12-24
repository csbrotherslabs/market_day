"""Private MD7 location pages and local reference lookup; no external geocoder."""
from functools import wraps
from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods
from core_app.geo import Coordinate, distance_m, normalized_text
from core_app.grants import actor_role, shopper_grants
from core_app.location_service import (_enabled, scoped_locations, writable_markets,
    writable_stores, can_edit, confirm_location, address_action)
from core_app.models import Country, GeoLocation, Market
from core_app.staff_mfa import approved_staff, mfa_satisfied


def private(view):
    @never_cache
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        _enabled()
        role = actor_role(request.user)
        if not ((role == "BUYER" and shopper_grants(request.user).exists()) or
                (role == "SELLER" and writable_stores(request.user).exists()) or
                (role == "ADMIN_STAFF" and mfa_satisfied(request.user) and
                 approved_staff(request.user, "ADMIN_STAFF").filter(source="APPROVED", scope="MARKET",
                    capabilities__code="MARKET_READ").exists())):
            raise PermissionDenied
        response = view(request, *args, **kwargs)
        # Native same-origin POST forms need a valid Origin/Referer for Django CSRF.
        # same-origin still prevents any cross-origin referrer disclosure.
        response["Referrer-Policy"] = "same-origin" if response.get("Content-Type","").startswith("text/html") else "no-referrer"
        return response
    return wrapped


class LocationForm(forms.Form):
    kind = forms.ChoiceField(choices=GeoLocation.Kind.choices)
    store_id = forms.TypedChoiceField(coerce=int, required=False, empty_value=None)
    market_id = forms.TypedChoiceField(coerce=int, required=False, empty_value=None)
    country_code = forms.ChoiceField(label="Country")
    label = forms.CharField(max_length=100, label="Address or location name")
    region = forms.CharField(max_length=120, required=False)
    district = forms.CharField(max_length=120, required=False)
    city = forms.CharField(max_length=120, required=False, label="Town or city")
    community = forms.CharField(max_length=120, required=False)
    address = forms.CharField(max_length=255, required=False, label="Street / house address")
    landmark = forms.CharField(max_length=255, required=False)
    digital_address = forms.CharField(max_length=40, required=False, label="GhanaPost GPS / digital address")
    instructions = forms.CharField(max_length=500, required=False, widget=forms.Textarea(attrs={"rows": 3}))
    latitude = forms.CharField(max_length=40)
    longitude = forms.CharField(max_length=40)
    source = forms.ChoiceField(choices=GeoLocation.Source.choices, widget=forms.HiddenInput, initial="PIN")
    accuracy_m = forms.DecimalField(max_digits=10, decimal_places=2, required=False, min_value=0, widget=forms.HiddenInput)
    revision = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)
    make_default = forms.BooleanField(required=False, label="Make this my default address")
    confirmed = forms.BooleanField(label="I confirm the selected point and address details")

    def __init__(self, actor, *args, location=None, **kwargs):
        super().__init__(*args, **kwargs)
        role = actor_role(actor)
        self.fields["country_code"].choices = list(Country.objects.filter(active=True).order_by("name").values_list("code", "name"))
        self.fields["kind"].choices = [(k, v) for k, v in GeoLocation.Kind.choices if k in (
            ("BUYER",) if role == "BUYER" else ("STORE",) if role == "SELLER" else ("MARKET", "COLLECTION", "QA", "HUB"))]
        self.fields["store_id"].choices = [("", "Choose store")] + list(writable_stores(actor).order_by("name").values_list("pk", "name"))
        self.fields["market_id"].choices = [("", "Choose market")] + list(writable_markets(actor).order_by("name").values_list("pk", "name"))
        if role != "SELLER":
            self.fields["store_id"].widget = forms.HiddenInput()
        if role != "ADMIN_STAFF":
            self.fields["market_id"].widget = forms.HiddenInput()
        if role != "BUYER":
            self.fields["make_default"].widget = forms.HiddenInput()
        if role in ("BUYER", "SELLER"):
            self.fields["kind"].initial = role if role == "BUYER" else "STORE"
            self.fields["kind"].widget = forms.HiddenInput()
        self.fields["country_code"].initial = "GH"
        if location:
            for field in ("kind", "store_id", "market_id"):
                self.fields[field].disabled = True
            self.initial.update({name: getattr(location, name) for name in self.fields
                if hasattr(location, name) and name not in ("confirmed",)})
            self.initial.update(country_code=location.country_id, make_default=location.is_default)

    def clean(self):
        data = super().clean()
        if "latitude" in data and "longitude" in data:
            data["coordinate"] = Coordinate(data.pop("latitude"), data.pop("longitude"))
        return data


@private
@require_http_methods(["GET"])
def locations(request):
    role = actor_role(request.user)
    page = Paginator(scoped_locations(request.user).select_related("country", "store", "market")
        .order_by("-is_default", "label", "pk"), 25).get_page(request.GET.get("page"))
    return render(request, "locations/list.html", {
        "page": page, "rows": [(loc, can_edit(request.user, loc)) for loc in page],
        "buyer": role == "BUYER", "can_create": role != "ADMIN_STAFF" or writable_markets(request.user).exists()})


@private
@require_http_methods(["GET", "POST"])
def edit(request, location_id=None):
    location = get_object_or_404(scoped_locations(request.user), pk=location_id) if location_id is not None else None
    if (location and not can_edit(request.user, location)) or (not location and actor_role(request.user) == "ADMIN_STAFF" and not writable_markets(request.user).exists()):
        raise PermissionDenied
    form = LocationForm(request.user, request.POST if request.method == "POST" else None, location=location)
    if request.method == "POST" and form.is_valid():
        try:
            confirm_location(request.user, location_id=location_id, **form.cleaned_data)
            return redirect("geo_locations")
        except ValidationError as exc:
            form.add_error(None, exc)
    return render(request, "locations/edit.html", {"form": form, "location": location,
        "local_tiles": getattr(settings, "MD7_LOCAL_MAP_TILES", False),
        "tile_attribution": getattr(settings, "MD7_LOCAL_MAP_ATTRIBUTION", "")})


@private
@require_POST
def mutate(request, location_id):
    try:
        revision = int(request.POST.get("revision", ""))
        address_action(request.user, location_id, revision, request.POST.get("action"))
    except (ValueError, ValidationError):
        return render(request, "locations/conflict.html", status=409)
    return redirect("geo_locations")


@private
@require_POST
def lookup(request):
    # Development/test process-local quota; no search strings or coordinates in keys.
    from time import time
    key = f"md7-location-lookup:{request.user.pk}:{int(time() // 60)}"
    cache.add(key, 0, timeout=90)
    try:
        if cache.incr(key) > 30:
            return JsonResponse({"error": "Lookup temporarily limited."}, status=429)
    except ValueError:
        return JsonResponse({"error": "Lookup temporarily unavailable."}, status=503)
    # No buyer, store or facility coordinates returned. Only existing public market
    # references; not an authoritative gazetteer. Bound result and candidate scans.
    country = request.POST.get("country", "")
    qs = Market.objects.filter(active=True, country_ref__active=True, country_ref_id=country,
                               latitude__isnull=False, longitude__isnull=False)
    try:
        if request.POST.get("mode") == "reverse":
            point = Coordinate(request.POST.get("latitude"), request.POST.get("longitude"))
            # Conservative small window for Ghana's latitude; exact great-circle check below.
            from decimal import Decimal
            span = Decimal("0.04")
            candidates = qs.filter(latitude__range=(point.latitude-span, point.latitude+span),
                                   longitude__range=(point.longitude-span, point.longitude+span)).order_by("pk")[:100]
        else:
            query = normalized_text(request.POST.get("query", ""), 120, required=True)
            if len(query) < 2:
                raise ValidationError("Enter at least two characters.")
            point = None
            candidates = qs.filter(Q(name__icontains=query) | Q(city__icontains=query) |
                                   Q(region__icontains=query)).order_by("name", "pk")[:10]
        results = []
        for market in candidates:
            try:
                coord = Coordinate(market.latitude, market.longitude)
            except ValidationError:
                continue
            metres = distance_m(point, coord) if point else 0
            if point and metres > 2000:
                continue
            results.append((metres, {"label": f"{market.name}, {market.city}, {market.region}",
                "latitude": str(coord.latitude), "longitude": str(coord.longitude), "city": market.city, "region": market.region}))
        results.sort(key=lambda x: x[0])
        return JsonResponse({"results": [row for _, row in results[:5]], "source": "local_market_reference"})
    except ValidationError:
        return JsonResponse({"error": "Enter valid search text or coordinates."}, status=400)
