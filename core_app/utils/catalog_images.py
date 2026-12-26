"""Validate bounded catalog WebP candidates before approval."""
from io import BytesIO
from PIL import Image

def candidate_bytes(product):
    if not product.image:
        raise ValueError("No candidate image is recorded.")
    try:
        with product.image.open("rb") as file:
            content = file.read(40001)
        if len(content) > 40000:
            raise ValueError("Candidate exceeds the 40 KB catalog limit.")
        with Image.open(BytesIO(content)) as decoded:
            if decoded.format != "WEBP" or decoded.size != (320,320) or getattr(decoded,"is_animated",False):
                raise ValueError("Candidate must be a static 320 × 320 WebP.")
            decoded.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Candidate image cannot be read or validated.") from exc
    return content

