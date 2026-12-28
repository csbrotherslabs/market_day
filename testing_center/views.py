from functools import wraps
import secrets

from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .access import current, record, redeem, locked
from .models import Gate


def local(view=None, *, operator=False, tester_file=False):
    if view is None:
        return lambda fn: local(fn, operator=operator, tester_file=tester_file)

    @wraps(view)
    @never_cache
    def wrapped(request, *args, **kwargs):
        if getattr(settings, "FIELD_WINDOW", None):
            from .field import authorize
            if operator and not tester_file:
                raise Http404
            with transaction.atomic():
                authorize(request)
                return view(request, *args, **kwargs)
        if (
            request.session.get("field")
            or request.META.get("REMOTE_ADDR") != "127.0.0.1"
            or request.get_host() != "127.0.0.1:8014"
            or any(
                k.startswith(("HTTP_FORWARDED", "HTTP_X_FORWARDED", "HTTP_X_REAL_IP"))
                for k in request.META
            )
            or settings.MD13_EMERGENCY_STOP
            or (not operator and not Gate.objects.filter(pk=1, opened=True).exists())
        ):
            raise Http404
        return view(request, *args, **kwargs)

    return wrapped


def page(request, template="access", **context):
    nonce = secrets.token_urlsafe(20)
    response = render(
        request, f"testing_center/{template}.html", {"nonce": nonce, "field": hasattr(request, "field_campaign"), **context}
    )
    response["Content-Security-Policy"] = (
        f"default-src 'none'; img-src 'self' data: blob:; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    response["Referrer-Policy"] = "same-origin"
    return response


@local
@require_http_methods(["GET", "POST"])
def join(request):
    if request.method == "GET":
        return page(request)
    if redeem(request):
        rotate_token(request)
        return redirect("/uat/session/")
    response = page(request, denied=True)
    response.status_code = 403
    return response


@local
@require_http_methods(["GET"])
@transaction.atomic
def session(request):
    member = current(request)
    if not member:
        request.session.flush()
        raise Http404
    from .workspace import home

    return home(request, member)


@local
@require_POST
@transaction.atomic
def leave(request):
    member = current(request)
    if member:
        record(locked(), "logout", member, member.tester.alias)
    request.session.flush()
    rotate_token(request)
    return redirect("/uat/join/")

@local
@require_POST
@transaction.atomic
def withdraw(request):
    from .access import operate
    member = current(request)
    if not member or not hasattr(request, "field_campaign"):
        raise Http404
    operate("suspend", member.tester.alias)
    record(locked(), "withdraw", member, member.tester.alias)
    request.session.flush()
    rotate_token(request)
    return redirect("/uat/join/")
