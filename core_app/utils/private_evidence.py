"""Bounded private evidence re-encoding, without original metadata."""
from io import BytesIO
from PIL import Image, ImageOps

MAX_UPLOAD = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EVIDENCE = 1024 * 1024


def sanitize_photo(upload):
    if upload is None:
        return None
    if not 0 < upload.size <= MAX_UPLOAD:
        raise ValueError("Photo must be 5 MB or smaller.")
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
        raise ValueError("Invalid photo.") from exc

