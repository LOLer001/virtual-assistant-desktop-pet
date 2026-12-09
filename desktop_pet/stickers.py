"""Local reaction stickers for the desktop and QQ."""

import os
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from random import choice

from PIL import Image, ImageDraw, ImageFont, ImageOps


STICKER_MOODS = (
    "happy", "curious", "shy", "sad", "proud", "sleepy",
    "amused", "surprised", "annoyed", "love", "wave", "comfort",
)
STICKER_LIMIT = 192 * 1024
STICKER_SIZE = 192
_ASSETS = Path(__file__).with_name("assets")

# Two cells for each mood from YunYueSama's bundled V4 frames.
_FISH = {
    "happy": (("dense-wave", 0, 2), ("dense-dance", 1, 2)),
    "curious": (("work-think", 3, 0), ("work-feedback", 1, 0)),
    "shy": (("expressions", 1, 0), ("expressions", 2, 0)),
    "sad": (("actions", 0, 1), ("expressions", 3, 1)),
    "proud": (("actions", 1, 0), ("work-feedback", 2, 2)),
    "sleepy": (("inbetween-sleep", 3, 3), ("inbetween-sleep", 2, 2)),
    "amused": (("dense-dance", 2, 1), ("story-hum", 2, 3)),
    "surprised": (("actions", 1, 1), ("expressions", 1, 1)),
    "annoyed": (("actions", 3, 0), ("expressions", 2, 1)),
    "love": (("dense-wave", 2, 2), ("expressions", 0, 1)),
    "wave": (("dense-wave", 2, 1), ("dense-wave", 3, 2)),
    "comfort": (("expressions", 0, 0), ("idle-front", 0, 0)),
}
# Cells from the GPT Pet contributors' bundled white dragon atlas.
_DRAGON = {
    "happy": ((2, 3), (2, 4)),
    "curious": ((1, 6), (2, 9)),
    "shy": ((2, 8), (4, 8)),
    "sad": ((2, 5), (4, 5)),
    "proud": ((5, 8), (3, 8)),
    "sleepy": ((2, 0), (5, 6)),
    "amused": ((1, 4), (3, 4)),
    "surprised": ((4, 4), (1, 5)),
    "annoyed": ((3, 5), (6, 5)),
    "love": ((2, 6), (1, 3)),
    "wave": ((1, 3), (3, 3)),
    "comfort": ((3, 6), (4, 6)),
}

_CAPTIONS = {
    "happy": ("好耶！", "乐一下"),
    "curious": ("咦？", "让我瞧瞧"),
    "shy": ("悄悄脸红", "别看啦"),
    "sad": ("有点委屈", "呜……"),
    "proud": ("小小得意", "有点本事"),
    "sleepy": ("眯一会儿", "梦里聊"),
    "amused": ("绷不住啦", "忍笑失败"),
    "surprised": ("等等欸！", "突然愣住"),
    "annoyed": ("小小抗议", "哼一声"),
    "love": ("贴一下", "送你颗心"),
    "wave": ("嗨呀！", "我来啦"),
    "comfort": ("给你抱抱", "慢慢来呀"),
}

# Unmodified original GIFs by 可以叫我云大人 / 雾雪. See the asset notice.
_DUO_GIFS = {
    "happy": "duo-sparklers", "curious": "duo-doubt",
    "love": "duo-heart", "comfort": "duo-heart",
}
_FISH_GIFS = {
    "proud": "fish-stamp", "surprised": "fish-surprised", "shy": "fish-bashful",
}
_MOOD_WORDS = {
    "wave": "打招呼|挥手|招手", "comfort": "安慰|抱抱|摸摸头", "love": "比心|贴贴|爱心",
    "annoyed": "生气|无语|抗议|嫌弃", "amused": "大笑|好笑|绷不住|笑哭",
    "surprised": "震惊|惊讶|吓一跳", "sleepy": "困|晚安|睡觉|打盹",
    "proud": "得意|骄傲|点赞", "sad": "伤心|委屈|难过", "shy": "害羞|脸红",
    "curious": "好奇|疑惑|问号", "happy": "开心|高兴",
}


def sticker_mood(text: str) -> str | None:
    return next((mood for mood, cues in _MOOD_WORDS.items() if re.search(cues, text)), None)


def sticker_for(host: str, mood: str, *, variant: int = 0) -> bytes | None:
    """Return a PNG for an allowed host and mood, or None if unavailable."""
    if host not in ("deepseekharness", "codex") or mood not in STICKER_MOODS or variant not in (0, 1):
        return None
    return _sticker_png(host, mood, variant)


def choose_sticker(host: str, mood: str, *, previous: str = "",
                   animated: bool = False) -> tuple[str, bytes] | None:
    """Pick a sticker in the requested mood, avoiding the previous image."""
    if host not in ("deepseekharness", "codex") or mood not in STICKER_MOODS:
        return None
    options = [(f"{mood}-{variant}", sticker_for(host, mood, variant=variant)) for variant in (0, 1)]
    if animated:
        original = (_FISH_GIFS.get(mood) if host == "deepseekharness" else None) or _DUO_GIFS.get(mood)
        if original:
            options.append((original, _original_gif(original)))
    options = [(name, data) for name, data in options if data]
    if not options:
        return None
    return choice([(name, data) for name, data in options if name != previous] or options)


@lru_cache(maxsize=6)
def _original_gif(name: str) -> bytes | None:
    try:
        data = (_ASSETS / "stickers" / f"{name}.gif").read_bytes()
    except OSError:
        return None
    return data if data.startswith((b"GIF89a", b"GIF87a")) and len(data) <= 1_150_000 else None


@lru_cache(maxsize=1)
def _caption_font() -> ImageFont.FreeTypeFont | None:
    fonts = (
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyhbd.ttc",
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    )
    for path in fonts:
        try:
            return ImageFont.truetype(str(path), 16)
        except OSError:
            continue
    return None


def _heart(draw: ImageDraw.ImageDraw, x: int, y: int, color: str) -> None:
    for left in (x - 10, x):
        draw.ellipse((left, y - 7, left + 10, y + 4), fill=color)
    draw.polygon(((x - 10, y), (x + 10, y), (x, y + 11)), fill=color)


def _shine(draw: ImageDraw.ImageDraw, x: int, y: int, radius: int, color: str) -> None:
    points = ((0, -radius), (2, -2), (radius, 0), (2, 2), (0, radius), (-2, 2), (-radius, 0), (-2, -2))
    draw.polygon([(x + dx, y + dy) for dx, dy in points], fill=color)


def _decorate(image: Image.Image, host: str, mood: str, variant: int) -> None:
    draw = ImageDraw.Draw(image)
    accent, dark = ("#7eacff", "#334380") if host == "deepseekharness" else ("#cfb2fa", "#563779")
    left, right = ((25, 33), (165, 97)) if variant else ((25, 98), (163, 31))
    if mood in ("love", "shy", "comfort"):
        _heart(draw, *left, "#ffa6b7")
        _heart(draw, *right, accent)
    else:
        _shine(draw, *left, 10, accent)
        _shine(draw, *right, 12, "#ffcf76" if mood in ("happy", "proud", "amused") else accent)
    draw.ellipse((left[0] - 8, left[1] + 13, left[0] - 4, left[1] + 17), fill=accent)
    draw.ellipse((right[0] + 6, right[1] - 16, right[0] + 10, right[1] - 12), fill=accent)
    if font := _caption_font():
        caption = _CAPTIONS[mood][variant]
        width = max(64, round(draw.textlength(caption, font=font)) + 27)
        left = (STICKER_SIZE - width) // 2
        draw.rounded_rectangle((left + 1, 152, left + width + 1, 182), radius=13, fill=dark)
        draw.rounded_rectangle((left, 149, left + width, 179), radius=13, fill="#fff6fb",
                               outline=accent, width=2)
        draw.text((STICKER_SIZE // 2, 164), caption, font=font, anchor="mm", fill=dark)


@lru_cache(maxsize=48)
def _sticker_png(host: str, mood: str, variant: int) -> bytes | None:
    if host == "deepseekharness":
        sheet, column, row = _FISH[mood][variant]
        path = _ASSETS / "dafeiyu" / "v4" / f"{sheet}-192.webp"
        frame_height = STICKER_SIZE
    else:
        column, row = _DRAGON[mood][variant]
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
    art = ImageOps.contain(frame.crop(bounds), (145, 145), Image.Resampling.LANCZOS)
    sticker = Image.new("RGBA", (STICKER_SIZE, STICKER_SIZE))
    sticker.alpha_composite(art, ((STICKER_SIZE - art.width) // 2, (153 - art.height) // 2))
    _decorate(sticker, host, mood, variant)
    output = BytesIO()
    sticker.save(output, format="PNG", optimize=True)
    payload = output.getvalue()
    return payload if len(payload) <= STICKER_LIMIT else None
