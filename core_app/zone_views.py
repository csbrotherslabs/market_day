from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from core_app.delivery_zones import enabled, save_zone
from core_app.geo import Coordinate
from core_app.location_service import writable_markets
from core_app.models import DeliveryZone


class ZoneForm(forms.Form):
    label = forms.CharField(max_length=100)
    market_id = forms.TypedChoiceField(coerce=int, label="Market")
    latitude = forms.CharField(max_length=40)
    longitude = forms.CharField(max_length=40)
    radius_m = forms.IntegerField(min_value=100,max_value=100000,label="Radius in meters")
    max_accuracy_m = forms.IntegerField(min_value=1,max_value=1000,initial=100,label="Maximum GPS uncertainty (meters)")
    active = forms.BooleanField(required=False,initial=True)
    revision = forms.IntegerField(required=False,min_value=1,widget=forms.HiddenInput)

    def __init__(self, actor, *args, zone=None, **kwargs):
        super().__init__(*args,**kwargs)
        self.fields["market_id"].choices = list(writable_markets(actor).filter(country_ref_id="GH").values_list("pk","name"))
        if zone:
            self.initial.update({key:getattr(zone,key) for key in self.fields})
            self.fields["market_id"].disabled = True

    def clean(self):
        data = super().clean()
        if "latitude" in data and "longitude" in data:
            data["coordinate"] = Coordinate(data.pop("latitude"),data.pop("longitude"))
        return data


@never_cache
@login_required
@require_http_methods(["GET","POST"])
def zones(request, zone_id=None):
    if not enabled():
        raise PermissionDenied
    markets = writable_markets(request.user).filter(country_ref_id="GH")
    if not markets.exists():
        raise PermissionDenied
    scope = DeliveryZone.objects.filter(market__in=markets).select_related("market")
    zone = get_object_or_404(scope,pk=zone_id) if zone_id is not None else None
    form = ZoneForm(request.user,request.POST if request.method=="POST" else None,zone=zone)
    if request.method=="POST" and form.is_valid():
        try:
            save_zone(request.user,zone_id=zone_id,**form.cleaned_data)
            return redirect("delivery_zones")
        except ValidationError as exc:
            form.add_error(None,exc)
    page = Paginator(scope.order_by("market__name","label","pk"),25).get_page(request.GET.get("page"))
    return render(request,"locations/zones.html",{"page":page,"form":form,"zone":zone})
