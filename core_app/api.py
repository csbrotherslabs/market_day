from django.http import JsonResponse
from django.views.decorators.http import require_GET
from core_app.models import Country

@require_GET
def country_reference(request):
    rows = Country.objects.filter(active=True).select_related("currency").order_by("code")
    response = JsonResponse({"data": [
        {"code": row.code, "name": row.name, "timezone": row.timezone,
         "currency": {"code": row.currency_id, "minor_units": row.currency.minor_units}}
        for row in rows
    ], "meta": {"version": "v1"}})
    return response
