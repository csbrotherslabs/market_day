"""QA validation. No price, reservation, refund or custody mutation."""
from decimal import Decimal
from io import BytesIO
from PIL import Image, ImageOps
from core_app.measurements import Measurement, inventory_quantity, measurement
from core_app.models import OrderItem

MAX_UPLOAD = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EVIDENCE = 1024 * 1024


def sanitize_evidence(upload):
    if upload is None:
        return None
    if not 0 < upload.size <= MAX_UPLOAD:
        raise ValueError("Inspection photo must be 5 MB or smaller.")
    try:
        with Image.open(upload) as source:
            if (source.format not in ("JPEG", "PNG", "WEBP") or
                    getattr(source, "is_animated", False) or source.width * source.height > MAX_PIXELS):
                raise ValueError("Use a static JPEG, PNG or WebP photo up to 16 megapixels.")
            source.load()
            photo = ImageOps.exif_transpose(source).convert("RGB")
            photo.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            # Construct a clean image, stripping original metadata including GPS.
            clean = Image.new("RGB", photo.size)
            clean.paste(photo)
            output = BytesIO()
            clean.save(output, "WEBP", quality=82, method=4)
            data = output.getvalue()
            if len(data) > MAX_EVIDENCE:
                raise ValueError("Photo is too complex; select a smaller image.")
            return data
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid inspection photo.") from exc


def validate_review(items, data):
    if not items:
        raise ValueError("Order has no items to inspect.")
    result = data.get("result", "")
    notes = data.get("notes", "").strip()
    if len(notes) > 2000:
        raise ValueError("Keep inspection notes within 2,000 characters.")
    values = []
    for item in items:
        unit = item.unit_snapshot
        rule = measurement(unit) if unit in ("kg", "litre", "piece") else Measurement(unit, Decimal("1"), Decimal("1"))
        amount = inventory_quantity(data.get(f"approved_{item.pk}"), rule)
        condition = data.get(f"condition_{item.pk}", "")
        if condition not in dict(OrderItem.QA_CONDITIONS):
            raise ValueError("Assess the condition of every product.")
        if amount > item.qty_requested:
            raise ValueError("Approved quantity cannot exceed requested quantity.")
        if condition in ("FAIL", "MISSING") and amount != 0:
            raise ValueError("Unacceptable or unavailable products must have zero accepted quantity.")
        if condition == "PARTIAL" and not (0 < amount < item.qty_requested):
            raise ValueError("Partly acceptable products need a positive quantity below the request.")
        if condition == "PASS" and amount <= 0:
            raise ValueError("Acceptable products must have a positive accepted quantity.")
        values.append((item, amount, condition))
    expected = ("REJECTED" if all(amount == 0 for _, amount, _ in values)
                else "APPROVED" if all(amount == item.qty_requested and condition == "PASS" for item, amount, condition in values)
                else "PARTIAL")
    if expected != result:
        raise ValueError("Decision must match accepted quantities and product conditions.")
    if result != "APPROVED" and not notes:
        raise ValueError("Explain shortages, rejected products or other exceptions in the notes.")
    return values, result, notes
