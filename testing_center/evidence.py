"""Accept only bounded opaque RGB planes. Never decode user image formats on the server."""

import os
from hashlib import sha256
import secrets
import struct
import zlib
from pathlib import Path

from django.conf import settings
from django.db.models import Sum
from .access import require
from .models import Evidence


def chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def capture(request):
    if not request.FILES:
        return None
    upload = request.FILES.get("pixels")
    require(
        upload
        and len(request.FILES.getlist("pixels")) == 1
        and len(request.FILES) == 1
        and request.POST.get("reviewed") == "yes"
        and 8 < upload.size <= 3145736
    )
    w, h = struct.unpack(">II", upload.read(8))
    require(0 < w <= 1600 and 0 < h <= 1600 and upload.size == 8 + 3 * w * h)
    used = (
        Evidence.objects.filter(removed=None).aggregate(total=Sum("size"))["total"] or 0
    )
    require(used + 3200000 <= 512 * 1024**2)
    scanlines = b"".join(b"\0" + upload.read(3 * w) for _ in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(scanlines, 3))
        + chunk(b"IEND", b"")
    )


def path(name):
    return Path(settings.MD14_EVIDENCE_ROOT) / name


def store(observation, data, *, market_action=None):
    name = secrets.token_hex(24) + ".png"
    item = Evidence.objects.create(
        observation=observation, market_action=market_action, filename=name, size=len(data), digest=sha256(data).hexdigest()
    )
    with open(path(name), "xb", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        stream.write(data)
    return item
