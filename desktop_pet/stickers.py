"""Prepare small QQ stickers from each pet's bundled expression atlas."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps


STICKER_MOODS = ("happy", "curious", "shy", "sad", "proud", "sleepy")
STICKER_LIMIT = 192 * 1024
STICKER_SIZE = 192
_ASSETS = Path(__file__).with_name("assets")

# Cells from YunYueSama's bundled V4 frames. (atlas name, column, row)
_FISH = {
    "happy": ("dense-wave", 0, 2),
    "curious": ("work-think", 3, 0),
    "shy": ("expressions", 1, 0),
    "sad": ("actions", 0, 1),
    "proud": ("actions", 1, 0),
    "sleepy": ("inbetween-sleep", 3, 3),
}
# Cells from the GPT Pet contributors' bundled white dragon atlas.
_DRAGON = {
    "happy": (2, 3),
    "curious": (1, 6),
    "shy": (2, 8),
    "sad": (2, 5),
    "proud": (5, 8),
    "sleepy": (2, 0),
}


def sticker_for(host: str, mood: str) -> bytes | None:
    """Return a PNG for an allowed host and mood, or None if unavailable."""
    if host not in ("deepseekharness", "codex") or mood not in STICKER_MOODS:
        return None
    return _sticker_png(host, mood)


@lru_cache(maxsize=12)
def _sticker_png(host: str, mood: str) -> bytes | None:
    if host == "deepseekharness":
        sheet, column, row = _FISH[mood]
        path = _ASSETS / "dafeiyu" / "v4" / f"{sheet}-192.webp"
        frame_height = STICKER_SIZE
    else:
        column, row = _DRAGON[mood]
        path = _ASSETS / "bailong" / "spritesheet.webp"
        frame_height = 208
    left, top = column * STICKER_SIZE, row * frame_height
    right, bottom = left + STICKER_SIZE, top + frame_height
    try:
        with Image.open(path) as atlas:
            if atlas.format != "WEBP" or atlas.width < right or atlas.height < bottom:
                return None
            frame = atlas.crop((left, top, right, bottom)).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    bounds = frame.getchannel("A").getbbox()
    if not bounds:
        return None
    art = ImageOps.contain(frame.crop(bounds), (172, 172), Image.Resampling.LANCZOS)
    sticker = Image.new("RGBA", (STICKER_SIZE, STICKER_SIZE))
    sticker.alpha_composite(art, ((STICKER_SIZE - art.width) // 2, (STICKER_SIZE - art.height) // 2))
    output = BytesIO()
    sticker.save(output, format="PNG", optimize=True)
    payload = output.getvalue()
    return payload if len(payload) <= STICKER_LIMIT else None
