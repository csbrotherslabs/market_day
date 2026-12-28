import os
from django.core.asgi import get_asgi_application
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'marketflow_project.settings')
application = get_asgi_application()


# HTTP remains standard Django; MD7 read-only private WebSocket route is opt-in.
django_application = application

async def application(scope, receive, send):
    if scope["type"] == "websocket":
        from django.conf import settings
        if (settings.DJANGO_ENV == "alpha" or settings.MD13_EMERGENCY_STOP
                or getattr(settings, "MD14_UAT", False)):
            await send({"type": "websocket.close", "code": 4403})
            return
        from core_app.tracking_socket import websocket
        await websocket(scope, receive, send)
    else:
        await django_application(scope, receive, send)
