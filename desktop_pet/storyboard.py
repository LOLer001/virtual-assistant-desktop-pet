"""Read actual sampled frames from Bilibili's public player storyboard."""

from __future__ import annotations

from collections.abc import Sequence
from http.client import HTTPException
from io import BytesIO
import json
import re
import struct
import sys
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from PIL import Image, ImageDraw, ImageOps

from .connectors import _NoRedirect
from .workflows import private_input, source_text


_STORYBOARD_API = "https://api.bilibili.com/x/player/videoshot"
_ARCHIVE_ID = re.compile(r"BV[A-Za-z0-9]{10}")
_OCR_WORD = re.compile(r"[\u3400-\u9fff]{2,}|[A-Za-z]{2,}")
_IMAGE_HOSTS = {"bimp.hdslb.com", "i0.hdslb.com", "i1.hdslb.com", "i2.hdslb.com"}
_INDEX_HOSTS = {"boss.hdslb.com", "i0.hdslb.com", "i1.hdslb.com", "i2.hdslb.com"}
_CDN_PATH = r"/(?:bfs/videoshot|videoshotpvhdboss)/"
_METADATA_LIMIT = 256 * 1024
_INDEX_LIMIT = 64 * 1024
_IMAGE_LIMIT = 3 * 1024 * 1024
_PIXEL_LIMIT = 16_000_000
_FRAME_SIZE = (384, 216)
_LABEL_HEIGHT = 21
_HTTP_TIMEOUT = 7
_TOTAL_TIMEOUT = 17


def _resource_url(value: object, hosts: set[str], cid: int, extension: str) -> str | None:
    if not isinstance(value, str) or len(value) > 512 or not value.isascii() or any(
        ord(char) <= 32 or ord(char) == 127 for char in value
    ):
        return None
    absolute = f"https:{value}" if value.startswith("//") else value
    url = urlsplit(absolute)
    if url.scheme != "https" or url.netloc not in hosts or url.query or url.fragment:
        return None
    if not re.fullmatch(rf"{_CDN_PATH}{cid}(?:[A-Za-z_-][A-Za-z0-9_-]*)?\.{extension}", url.path):
        return None
    return absolute


def _download(url: str, limit: int, deadline: float) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Storyboard deadline exceeded")
    request = Request(url, headers={"Referer": "https://www.bilibili.com/", "User-Agent": "Mozilla/5.0"})
    opener = build_opener(_NoRedirect())
    with opener.open(request, timeout=min(remaining, _HTTP_TIMEOUT)) as response:
        if response.status != 200:
            raise ValueError("Unexpected storyboard response status")
        chunks = bytearray()
        while block := response.read1(min(64 * 1024, limit + 1 - len(chunks))):
            chunks.extend(block)
            if len(chunks) > limit or time.monotonic() >= deadline:
                raise ValueError("Storyboard transfer exceeded its bounds")
    return bytes(chunks)


def _time_index(story: dict, cid: int, deadline: float) -> Sequence[int]:
    index = story.get("index")
    if isinstance(index, list) and index:
        return index
    binary = _resource_url(story.get("pvdata"), _INDEX_HOSTS, cid, "bin")
    if binary is None:
        return ()
    payload = _download(binary, _INDEX_LIMIT, deadline)
    # Bilibili's player uses big-endian uint16 seconds, one per storyboard tile.
    return tuple(item[0] for item in struct.iter_unpack(">H", payload)) if len(payload) % 2 == 0 else ()


def _sample_positions(index: Sequence[int], tile_count: int, duration: int) -> list[tuple[int, int]]:
    if not index or len(index) > tile_count or any(type(second) is not int or second < 0 for second in index):
        return []
    if any(earlier > later for earlier, later in zip(index, index[1:])):
        return []
    by_time: dict[int, int] = {}
    for tile, second in enumerate(index):
        if second <= duration:
            by_time[second] = tile
    picks = []
    for fraction in (0.09, 0.35, 0.63, 0.89):
        if not by_time:
            break
        second = min(by_time, key=lambda item: abs(item - duration * fraction))
        picks.append((second, by_time.pop(second)))
    return sorted(picks)


def _render(story: dict, cid: int, duration: int, deadline: float) -> tuple[bytes, tuple[int, ...]] | None:
    gx, gy, tile_w, tile_h = (story.get(key) for key in ("img_x_len", "img_y_len", "img_x_size", "img_y_size"))
    if any(type(number) is not int or not 1 <= number <= 1024 for number in (gx, gy, tile_w, tile_h)):
        return None
    sheet_w, sheet_h = gx * tile_w, gy * tile_h
    if gx > 32 or gy > 32 or sheet_w * sheet_h > _PIXEL_LIMIT:
        return None
    resources = story.get("image")
    if not isinstance(resources, list) or not 1 <= len(resources) <= 128:
        return None
    tiles_per_sheet = gx * gy
    picks = _sample_positions(_time_index(story, cid, deadline), len(resources) * tiles_per_sheet, duration)
    if not picks:
        return None

    fw, fh = _FRAME_SIZE
    cell_h = fh + _LABEL_HEIGHT
    columns = min(len(picks), 2)
    contact = Image.new("RGB", (fw * columns, cell_h * ((len(picks) + columns - 1) // columns)), "#171717")
    draw = ImageDraw.Draw(contact)
    sheet_number = -1
    sheet: Image.Image | None = None
    for slot, (second, tile) in enumerate(picks):
        number, offset = divmod(tile, tiles_per_sheet)
        if number != sheet_number:
            source = _resource_url(resources[number], _IMAGE_HOSTS, cid, "jpg")
            if source is None:
                return None
            with Image.open(BytesIO(_download(source, _IMAGE_LIMIT, deadline)), formats=("JPEG",)) as original:
                if not tile_w <= original.width <= sheet_w or not tile_h <= original.height <= sheet_h:
                    return None
                sheet = original.convert("RGB")
            sheet_number = number
        if sheet is None:
            return None
        row, col = divmod(offset, gx)
        left, top = col * tile_w, row * tile_h
        if left + tile_w > sheet.width or top + tile_h > sheet.height:
            return None
        crop = sheet.crop((left, top, left + tile_w, top + tile_h))
        frame = ImageOps.contain(crop, _FRAME_SIZE, Image.Resampling.LANCZOS)
        x, y = slot % columns * fw, slot // columns * cell_h
        contact.paste(frame, (x + (fw - frame.width) // 2, y + (fh - frame.height) // 2))
        draw.text((x + 8, y + fh + 4), f"{second // 60:02}:{second % 60:02}", fill="white")
    output = BytesIO()
    contact.save(output, "JPEG", quality=84, optimize=True)
    return output.getvalue(), tuple(second for second, _ in picks)


def fetch_frame_sheet(bvid: str, cid: int, duration_seconds: int) -> tuple[bytes, tuple[int, ...]] | None:
    """Return a small JPEG of actual public storyboard frames and their offsets in seconds."""
    if not isinstance(bvid, str) or not _ARCHIVE_ID.fullmatch(bvid):
        return None
    if (type(cid) is not int or not 0 < cid < 2**63
            or type(duration_seconds) is not int or not 0 < duration_seconds < 2**31):
        return None
    try:
        deadline = time.monotonic() + _TOTAL_TIMEOUT
        query = urlencode({"bvid": bvid, "cid": cid, "index": 1})
        result = json.loads(_download(f"{_STORYBOARD_API}?{query}", _METADATA_LIMIT, deadline))
        if not isinstance(result, dict) or result.get("code") != 0 or not isinstance(result.get("data"), dict):
            return None
        return _render(result["data"], cid, duration_seconds, deadline)
    except (OSError, HTTPException, ValueError, TypeError, RecursionError, struct.error, Image.DecompressionBombError):
        return None


def _linux_lines(montage: Image.Image):
    lines = _tesseract(montage)
    # Large titles become much taller than a normal OCR line after the 2x
    # subtitle pass. Re-read just once at a size closer to ordinary print.
    if any(line.height * montage.height >= 56 for line in lines):
        smaller = montage.resize((round(montage.width * 3 / 8), round(montage.height * 3 / 8)),
                                 Image.Resampling.LANCZOS)
        candidates = _tesseract(smaller)
        for i, line in enumerate(lines):
            if line.height * montage.height < 56:
                continue
            matches = [alt for alt in candidates if abs((line.y + line.height / 2) - (alt.y + alt.height / 2))
                       < line.height / 3 and alt.x < line.x + line.width and line.x < alt.x + alt.width]
            for alt in matches:
                if len(alt.text) > len(line.text) and line.text in alt.text:
                    lines[i] = alt
                    break
    return lines


def _tesseract(montage: Image.Image):
    """Local, bounded OCR of public Bilibili frames only. Never pass provider credentials."""
    import subprocess
    from .desktop_screensense import VisualLine

    stream = BytesIO()
    montage.save(stream, "PNG")
    try:
        run = subprocess.run(
            ["/usr/bin/tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "11", "tsv"],
            input=stream.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if run.returncode or len(run.stdout) > 1024 * 1024:
        return []
    groups = {}
    for row in run.stdout.decode("utf-8", errors="replace").splitlines()[:6000]:
        cells = row.split("\t", 11)
        if len(cells) != 12 or cells[0] != "5" or not cells[-1].strip():
            continue
        try:
            x, y, w, h = map(int, cells[6:10])
            if (not 55 <= float(cells[10]) <= 100 or not 0 <= x < x + w <= montage.width
                    or not 0 <= y < y + h <= montage.height):
                continue
        except ValueError:
            continue
        groups.setdefault(tuple(cells[1:5]), []).append((x, y, x + w, y + h, cells[-1].strip()))
    lines = []
    for tokens in groups.values():
        text = " ".join(item[-1] for item in tokens)
        text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", text)
        x, y = min(t[0] for t in tokens), min(t[1] for t in tokens)
        w, h = max(t[2] for t in tokens) - x, max(t[3] for t in tokens) - y
        lines.append(VisualLine(text, x / montage.width, y / montage.height, w / montage.width, h / montage.height))
    return lines


def read_frame_text(image: bytes, timestamps: Sequence[int]) -> str:
    """Read visible text from storyboard samples using Windows OCR or local Linux Tesseract."""
    if (sys.platform not in ("win32", "linux") or not isinstance(image, bytes) or not 4 <= len(image) <= _IMAGE_LIMIT
            or not isinstance(timestamps, (tuple, list)) or not 1 <= len(timestamps) <= 4
            or any(type(second) is not int or not 0 <= second <= 86400 for second in timestamps)
            or any(earlier >= later for earlier, later in zip(timestamps, timestamps[1:]))):
        return ""

    width, height = _FRAME_SIZE
    columns = min(len(timestamps), 2)
    cell_height = height + _LABEL_HEIGHT
    rows = (len(timestamps) + columns - 1) // columns
    # Stack only the image cells, leaving generated timestamps and empty cells out of OCR.
    scaled = (width * 2, height * 2)
    row_stride = scaled[1] + 20
    montage = Image.new("RGB", (scaled[0], row_stride * len(timestamps) - 20), "white")
    try:
        with Image.open(BytesIO(image), formats=("JPEG",)) as sheet:
            if sheet.size != (columns * width, rows * cell_height):
                return ""
            for index in range(len(timestamps)):
                x, y = index % columns * width, index // columns * cell_height
                tile = sheet.crop((x, y, x + width, y + height)).convert("RGB")
                montage.paste(tile.resize(scaled, Image.Resampling.LANCZOS), (0, index * row_stride))

        if sys.platform == "linux":
            recognized = _linux_lines(montage)
        else:
            from .desktop_screensense import _recognize_visual
            recognized = _recognize_visual(montage)
    except (ImportError, OSError, ValueError, struct.error, Image.DecompressionBombError):
        return ""

    evidence = []
    for index, second in enumerate(timestamps):
        top = index * row_stride
        bottom = top + scaled[1]
        lines = [private_input(source_text(line.text, 400)) for line in recognized
                 if top <= round(line.y * montage.height)
                 < round((line.y + line.height) * montage.height) <= bottom]
        readable = (line for line in lines if _OCR_WORD.search(line.replace("[已隐藏]", "")))
        text = " / ".join(dict.fromkeys(readable))[:130]
        if text:
            evidence.append(f"{second // 60:02d}:{second % 60:02d} 画面文字：{text}")
    return "\n".join(evidence)
