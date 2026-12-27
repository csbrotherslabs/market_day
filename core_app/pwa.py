from io import BytesIO
from pathlib import Path
from django.conf import settings
from django.http import HttpResponse, Http404
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET
from PIL import Image, ImageDraw

@require_GET
def manifest(request):
    return HttpResponse((settings.BASE_DIR / "static/pwa/manifest.webmanifest").read_text(encoding="utf-8"), content_type="application/manifest+json")

@require_GET
def worker(request):
    response = HttpResponse((settings.BASE_DIR / "static/pwa/sw.js").read_text(encoding="utf-8"), content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response

@require_GET
def offline(request):
    response = HttpResponse(render_to_string("pwa/offline.html"))
    response["X-Market-Day-Public"] = "offline-v1"
    return response

@require_GET
def icon(request, size):
    if size not in (192, 512):
        raise Http404
    image = Image.new("RGB", (size, size), "#08643d")
    draw = ImageDraw.Draw(image)
    points = [(int(x*size), int(y*size)) for x,y in [(0.23,.72),(.23,.28),(.34,.28),(.5,.49),(.66,.28),(.77,.28),(.77,.72),(.65,.72),(.65,.46),(.5,.65),(.35,.46),(.35,.72)]]
    draw.polygon(points, fill="#ffffff")
    stream = BytesIO()
    image.save(stream, format="PNG")
    response = HttpResponse(stream.getvalue(), content_type="image/png")
    response["Cache-Control"] = "public, max-age=86400"
    return response
