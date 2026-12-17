"""Build public profile pictures using only the pet's packaged artwork."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .stickers import STICKER_LIMIT, STICKER_SIZE


STYLES: tuple[str, ...] = ("默认", "Q版", "吃饭", "开心", "挥手", "好奇", "晚安")
_ASSETS = Path(__file__).with_name("assets")
_SIZE = 512
_LIMIT = 2 * 1024 * 1024

# Portrait bounds include breathing room above the headdress and horns so
# they're still visible inside the circle used by QQ and Bilibili.
_PORTRAITS = {
    "大肥鱼": ("dafeiyu.png", (284, -32, 972, 656)),
    "白龙娘": ("bailong.png", (235, -74, 975, 666)),
}
# Sheet name and cell, then the white dragon's cell in its own atlas.
_FRAMES = {
    "Q版": ("idle-front", 0, 0, 0, 0),
    "吃饭": ("story-meal", 0, 4, 0, 5),
    "开心": ("dense-dance", 1, 2, 2, 8),
    "挥手": ("dense-wave", 1, 2, 1, 3),
    "好奇": ("expressions", 1, 0, 1, 6),
    "晚安": ("inbetween-sleep", 2, 2, 4, 5),
}


def _portrait(character: str, style: str) -> Image.Image:
    if style == "默认":
        filename, bounds = _PORTRAITS[character]
        with Image.open(_ASSETS / filename) as original:
            return original.convert("RGBA").crop(bounds)

    sheet, x, y, dx, dy = _FRAMES[style]
    if character == "大肥鱼":
        path = _ASSETS / "dafeiyu" / "v4" / f"{sheet}-192.webp"
        left, top = x * 192, y * 192
        # These two poses sit lower or lean left of the standing poses.
        bounds = {"晚安": (22, 38, 154, 170), "好奇": (19, 15, 145, 141)}.get(
            style, (30, 15, 156, 141))
    else:
        path = _ASSETS / "bailong" / "spritesheet.webp"
        left, top = dx * 192, dy * 208
        bounds = (28, 9, 164, 145)
    with Image.open(path) as atlas:
        return atlas.crop((left + bounds[0], top + bounds[1],
                           left + bounds[2], top + bounds[3])).convert("RGBA")


def _backdrop(character: str, style: str) -> Image.Image:
    colors = ("#80d4f6", "#e2fcff") if character == "大肥鱼" else ("#ac9aec", "#fddfff")
    if style == "晚安":
        colors = ("#343470", "#978dd8")
    elif style == "吃饭":
        colors = ("#ffb36f", "#fff6c7")
    elif style == "开心":
        colors = ("#ff9db9", "#ffedbf")
    gradient = Image.linear_gradient("L").resize((_SIZE, _SIZE))
    background = ImageOps.colorize(gradient, *colors)
    draw = ImageDraw.Draw(background)
    for x, y, r in ((100, 110, 20), (72, 152, 8), (418, 155, 16), (392, 98, 8)):
        a = r // 4
        draw.polygon([(x, y - r), (x + a, y - a), (x + r, y), (x + a, y + a),
                      (x, y + r), (x - a, y + a), (x - r, y), (x - a, y - a)], "#fffde9")
    return background


def _rice_ball(canvas: Image.Image) -> None:
    # The dragon atlas has a clasped-hands pose but no dedicated eating cell.
    # Fit a small onigiri between the palms without covering the mouth.
    rice = Image.new("RGBA", (72, 64))
    draw = ImageDraw.Draw(rice)
    draw.polygon([(5, 40), (23, 10), (31, 5), (41, 5), (49, 10),
                  (67, 40), (67, 53), (61, 59), (11, 59), (5, 53)],
                 fill="#fffef7", outline="#574268", width=4)
    draw.rounded_rectangle((25, 36, 47, 59), radius=3, fill="#304947")
    for x, y in ((30, 18), (39, 22), (19, 32)):
        draw.ellipse((x, y, x + 3, y + 4), fill="#e7c9b1")
    rice = rice.filter(ImageFilter.GaussianBlur(1.2))
    canvas.paste(rice, (218, 338), rice)


def _png(image: Image.Image, limit: int) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    if output.tell() > limit:
        raise ValueError("头像图片超出大小限制")
    return output.getvalue()


@lru_cache(maxsize=8)
def make_avatar(character: str, style: str = "默认") -> bytes:
    """Return a square RGB PNG. No filenames, URLs or chat text are accepted."""
    if character not in _PORTRAITS or style not in STYLES:
        raise ValueError("未找到这个角色或头像风格")
    art = _portrait(character, style).resize((_SIZE, _SIZE), Image.Resampling.LANCZOS)
    canvas = _backdrop(character, style)
    canvas.paste(art, mask=art.getchannel("A"))
    if character == "白龙娘" and style == "吃饭":
        _rice_ball(canvas)
    return _png(canvas, _LIMIT)


def preview_avatar(image: bytes) -> bytes:
    """Show the exact chosen portrait at the size accepted by send_sticker."""
    if not isinstance(image, bytes) or len(image) > _LIMIT or not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("头像图片格式或大小不对")
    try:
        with Image.open(BytesIO(image), formats=("PNG",)) as portrait:
            if portrait.size != (_SIZE, _SIZE) or portrait.mode != "RGB":
                raise ValueError("头像图片尺寸或颜色模式不对")
            thumb = portrait.resize((STICKER_SIZE, STICKER_SIZE), Image.Resampling.LANCZOS)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("头像图片已损坏") from exc
    return _png(thumb, STICKER_LIMIT)
