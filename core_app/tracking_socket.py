"""Read-only, same-origin ASGI WebSocket. HTTP fallback uses same projection.
No group broadcasts, unauthenticated subscriptions, query-string credentials or
client mutations. Revalidate DB session + grant + custody before every frame.
"""
import asyncio
import json
import re
from urllib.parse import urlsplit
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user
from django.core.exceptions import PermissionDenied, DisallowedHost
from django.db import close_old_connections
from django.http import HttpRequest
from django.http.cookie import parse_cookie
from django.contrib.sessions.middleware import SessionMiddleware
from core_app.auth_security import SESSION_KEY
from core_app.grants import WORKSPACE_SESSION_KEY, WORKSPACE_ROLES
from core_app import delivery_tracking as tracking

PATH = re.compile(r"/ws/delivery-tracking/([1-9][0-9]{0,17})/\Z")


def request_for(scope):
    headers = scope.get("headers", [])
    def one(name):
        values = [v.decode("latin1") for k, v in headers if k == name]
        if len(values) != 1:
            raise PermissionDenied
        return values[0]
    req = HttpRequest()
    host = one(b"host")
    req.META["HTTP_HOST"] = host
    req.get_host()  # Django ALLOWED_HOSTS
    origin = urlsplit(one(b"origin"))
    expected = "https" if scope.get("scheme") == "wss" else "http"
    if (origin.scheme != expected or origin.netloc.lower() != host.lower()
            or origin.path or origin.query or origin.fragment or origin.username or origin.password):
        raise PermissionDenied
    req.COOKIES = parse_cookie(one(b"cookie"))
    return req


@sync_to_async(thread_sensitive=True)
def read_frame(scope, order_id):
    close_old_connections()
    try:
        req = request_for(scope)
        SessionMiddleware(lambda r: None).process_request(req)
        user = get_user(req)
        if (not user.is_authenticated or not user.is_active or not hasattr(user, "profile") or
                req.session.get(SESSION_KEY) != getattr(getattr(user, "profile", None), "session_generation", None)):
            raise PermissionDenied
        selected = req.session.get(WORKSPACE_SESSION_KEY)
        if selected in WORKSPACE_ROLES:
            user._workspace_context = selected
        return tracking.buyer_update(user, order_id)
    finally:
        close_old_connections()


async def websocket(scope, receive, send):
    event = await receive()
    match = PATH.fullmatch(scope.get("path", ""))
    if (event["type"] != "websocket.connect" or not match or scope.get("query_string")
            or not tracking.enabled()):
        await send({"type": "websocket.close", "code": 4403})
        return
    order_id = int(match.group(1))
    try:
        frame = await read_frame(scope, order_id)
    except (PermissionDenied, DisallowedHost, ValueError):
        await send({"type": "websocket.close", "code": 4403})
        return
    except tracking.TrackingUnavailable:
        await send({"type": "websocket.close", "code": 1013})
        return
    await send({"type": "websocket.accept"})
    # One bounded stream, refresh on the same fixed cadence as fallback.
    for index in range(12):
        if index:
            try:
                frame = await read_frame(scope, order_id)
            except (PermissionDenied, DisallowedHost, ValueError):
                await send({"type": "websocket.close", "code": 4403})
                return
            except tracking.TrackingUnavailable:
                await send({"type": "websocket.close", "code": 1013})
                return
        await send({"type": "websocket.send", "text": json.dumps(frame)})
        try:
            incoming = await asyncio.wait_for(receive(), timeout=10)
        except asyncio.TimeoutError:
            continue
        if incoming["type"] == "websocket.disconnect":
            return
        await send({"type": "websocket.close", "code": 1008})
        return
    await send({"type": "websocket.close", "code": 1000})
