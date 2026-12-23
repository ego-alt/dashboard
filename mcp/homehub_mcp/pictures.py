"""Pictures made small enough for a model to look at."""

from __future__ import annotations

import io

from PIL import Image, ImageOps

from .backend import AppError
from .constants import MAX_PICTURE_PIXELS, PICTURE_SIDE

FORMATS = ("JPEG", "PNG", "WEBP", "GIF")


def shrink(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """The picture as a JPEG no longer than PICTURE_SIDE a side, and its own (width, height)."""
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as picture:
            if picture.width * picture.height > MAX_PICTURE_PIXELS:
                raise AppError("That picture has too many pixels to open.")
            upright = ImageOps.exif_transpose(picture)
            size = upright.size
            upright.thumbnail((PICTURE_SIDE, PICTURE_SIDE))
            clear = upright.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise AppError("That isn't a picture this tool can open (JPG, PNG, WebP or GIF).") from None
    flat = Image.new("RGB", clear.size, "white")
    flat.paste(clear, mask=clear.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=85)
    return out.getvalue(), size
