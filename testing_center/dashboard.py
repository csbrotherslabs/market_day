"""Local operator dashboard. No marketplace authority or remote enrollment."""

from base64 import b64encode
from functools import lru_cache

from django.conf import settings
from django.core import signing
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect
from django.utils.timezone import now
from django.views.decorators.http import require_http_methods

from .access import locked, operate, record
from . import field, operations
from .commercial import report
from .models import Event, Membership, Ticket
from .models import Run, Defect
from .views import local, page

SALT = "md14.founder.v1"
URL = "/uat/founder/"


def identity(gate):
    return [gate.generation, gate.operator_version]


@transaction.atomic
def issue():
    gate = locked()
    gate.operator_version += 1
    gate.save(update_fields=["operator_version"])
    record(gate, "founder-link")
    return signing.dumps(identity(gate), salt=SALT)


@lru_cache(maxsize=1)
def banner():
    path = settings.BASE_DIR / "static/images/store_templates/fresh-simple-hero.webp"
    return b64encode(path.read_bytes()).decode("ascii") if path.is_file() else ""


@local(operator=True)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def overview(request):
    gate = locked()
    action = request.POST.get("action")
    if action == "enter":
        try:
            supplied = signing.loads(
                request.POST.get("token", ""), salt=SALT, max_age=300
            )
        except signing.BadSignature:
            supplied = None
        if supplied != identity(gate):
            raise Http404
        gate.operator_version += 1
        gate.save(update_fields=["operator_version"])
        record(gate, "founder-login")
        request.session.flush()
        request.session["founder"] = identity(gate)
        request.session.set_expiry(1800)
        rotate_token(request)
        return redirect(URL)
    if request.session.get("founder") != identity(gate):
        if request.method == "POST":
            raise Http404
        return page(request, "founder", closed=True)
    if request.method == "POST":
        if action == "logout":
            record(gate, "founder-logout")
            request.session.flush()
            return redirect(URL)
        if action == "field-stop":
            if not gate.field_id or request.POST.get("window") != str(gate.field_id):
                raise Http404
            field.stop(str(gate.field_id))
            return redirect(URL)
        if action not in ("revoke", "suspend", "reactivate", "stop"):
            raise Http404
        if action == "stop":
            operate("stop")
            request.session.flush()
        else:
            alias = request.POST.get("alias")
            member = (
                Membership.objects.filter(tester__alias=alias)
                .select_related("tester")
                .first()
            )
            if not member or str(member.tester.generation) != request.POST.get(
                "version"
            ):
                raise Http404
            operate(action, alias)
        return redirect(URL)
    members = Membership.objects.select_related("tester").order_by("tester__alias")
    role = request.GET.get("role", "")
    filtered = members.filter(role=role) if role in Membership.Role.values else members
    return page(
        request,
        "founder",
        gate=gate,
        ops=operations.summary(gate),
        commercial=report(settings),
        field_live=field.live(gate),
        run_count=Run.objects.count(),
        defect_count=Defect.objects.exclude(state="closed").count(),
        total=members.count(),
        enrolled=members.filter(joined__isnull=False, tester__active=True).count(),
        suspended=members.filter(tester__active=False).count(),
        pending=Ticket.objects.filter(
            epoch=gate.generation, used=None, revoked=None, expires__gt=now()
        ).count(),
        members=Paginator(filtered, 10).get_page(request.GET.get("p")),
        roles=Membership.Role.choices,
        role=role if role in Membership.Role.values else "",
        events=Event.objects.order_by("-pk")[:10],
        banner=banner(),
    )
