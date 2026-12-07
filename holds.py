"""Pure functions over holds and images: numbering, cleanup, and drawing numbered holds for the models."""

import base64
import io
import math

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from schemas import Hold, SpottedHold

MAX_SIDE = 1600  # longest image side sent to the model; the page resizes before upload too
MIN_GAP = 12  # two spotted holds closer than this (0-1000 units) are the same hold
MAX_HOLDS = 60


class BadImage(ValueError):
    pass


def prepare_image(data: bytes) -> tuple[bytes, int, int]:
    """Any uploaded photo -> an upright RGB JPEG at most MAX_SIDE on its longest side."""
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        raise BadImage("That file is not a photo we can read. Try a JPEG or PNG.") from e
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue(), im.width, im.height


def image_input(jpeg: bytes) -> dict:
    """An image as an Agents SDK input content part."""
    return {
        "type": "input_image",
        "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
        "detail": "high",
    }


def clamp(v: int) -> int:
    return max(0, min(1000, int(v)))


def number_holds(spotted: list[SpottedHold]) -> list[Hold]:
    """Drop duplicates, then number holds from the bottom of the wall up (left to right on ties).

    These ids are what the climber sees and edits, and what every beta step refers to, so they are fixed
    here and never renumbered later.
    """
    kept: list[SpottedHold] = []
    for h in spotted:
        h = h.model_copy(update={"x": clamp(h.x), "y": clamp(h.y)})
        if all(math.dist((h.x, h.y), (k.x, k.y)) >= MIN_GAP for k in kept):
            kept.append(h)
    kept.sort(key=lambda h: (-h.y, h.x))
    return [Hold(id=i, x=h.x, y=h.y, type=h.type, role=h.role) for i, h in enumerate(kept[:MAX_HOLDS], 1)]


ROLE_COLORS = {"start": (52, 211, 153), "top": (248, 113, 113), "foot": (125, 211, 252), "hand": (255, 255, 255)}


def render_numbered(jpeg: bytes, holds: list[Hold]) -> bytes:
    """The photo with every hold circled and numbered, so the models can refer to holds by id.

    Marking the image this way (set-of-mark prompting) lets a vision model name holds it sees instead of
    matching coordinates in its head.
    """
    im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    draw = ImageDraw.Draw(im)
    side = max(im.size)
    r = max(9, round(side * 0.011))
    font = ImageFont.load_default(size=max(16, round(side * 0.019)))
    for h in holds:
        cx, cy = h.x / 1000 * im.width, h.y / 1000 * im.height
        color = ROLE_COLORS[h.role]
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(0, 0, 0), width=max(5, r // 2))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=max(3, r // 3))
        label = str(h.id) + {"start": "S", "top": "T", "foot": "F"}.get(h.role, "")
        draw.text((cx + r + 3, cy - r), label, fill=color, font=font, stroke_width=3, stroke_fill=(0, 0, 0))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def holds_table(holds: list[Hold]) -> str:
    """Holds as compact text lines for prompts."""
    return "\n".join(f"#{h.id}: x={h.x} y={h.y} {h.type} ({h.role})" for h in holds)
