"""Desktop overlay for the assistant's local status feed."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from itertools import accumulate
from pathlib import Path
from random import choice, random, uniform
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
import json
import logging
import math
import os
import sqlite3
import sys
import time
try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:  # The headless panel uses read_status without a display toolkit.
    tk = ttk = None
import webbrowser

from . import cloud_link, desktop_dialogue, desktop_screensense
from .continuity import WINDOW_ASIDE
from .bubble_surface import BUBBLE_INSET, BubbleSurface
from .desktop_attention import RHYTHMS, RHYTHM_NAMES, page_id
from .desktop_reactions import Reaction
from .launcher import start_child
from .pet_visibility import Visibility, home_position, raise_overlay
from .qq_status import BINDING, LABELS, NEEDS_USER

if TYPE_CHECKING:
    from .desktop_interaction import DesktopNudge
    from .desktop_screensense import WindowTarget


_log = logging.getLogger(__name__)
_ASSETS = Path(__file__).with_name("assets")
_CLEAR = "#ff01fd"
_PANEL = "#182132"
_PANEL_EDGE = "#374459"
_BUBBLE_BORDER = "#7185a1"
_TEXT = "#f4f7fb"
_MUTED = "#bac7d9"
_FONT = "Microsoft YaHei UI" if sys.platform == "win32" else "TkDefaultFont"

_PETS = {
    "bailong": ("白龙娘", "#b0d7ff"),
    "dafeiyu": ("大肥鱼", "#ffcb92"),
}

_ACTIVITY = {
    "idle": ("待机", "#a7e8cd"),
    "focus": ("专注中", "#c6b9ff"),
    "sleeping": ("休息中", "#aebbf0"),
    "thinking": ("思考中", "#dcc4ff"),
    "chatting": ("正在聊天", "#ace2ff"),
    "browsing": ("浏览 B 站", "#ffc4db"),
    "watching": ("正在看视频", "#ffc4db"),
    "commenting": ("正在评论", "#ffd3a3"),
    "sharing": ("正在分享", "#adebd2"),
    "news": ("正在整理新闻", "#bfd9ff"),
    "starting": ("正在启动", "#d8dfed"),
    "waiting_configuration": ("等待配置", "#c2cbdc"),
    "offline": ("等待连接", "#c2cbdc"),
    "stopped": ("后台已停止", "#c2cbdc"),
    "error": ("需要查看", "#ffc3bd"),
    "unknown": ("状态待确认", "#c2cbdc"),
}

_DETAIL_LABELS = {
    ("waiting_configuration", "请先配置连接到 OneBot 的 QQ 号和配对私聊 QQ 号"):
        "请填写机器人 QQ 号和接收私聊的 QQ 号。",
    ("offline", "QQ 尚未连接，等待 OneBot"): "正在等待 QQ 接入。",
    ("news", "正在收集 RSS 新闻并整理表格"): "正在收集新闻并整理表格。",
}

_ALIASES = {
    "sleep": "sleeping",
    "think": "thinking",
    "chat": "chatting",
    "qq": "chatting",
    "replying": "chatting",
    "browse": "browsing",
    "bilibili": "browsing",
    "reading": "watching",
    "watch": "watching",
    "comment": "commenting",
    "share": "sharing",
    "collecting_news": "news",
    "digest": "news",
    "startup": "starting",
    "working": "thinking",
    "listening": "idle",
}

_GLYPHS = {
    "sleeping": "休",
    "thinking": "···",
    "watching": "▶",
    "commenting": "✎",
    "sharing": "↗",
    "news": "≡",
    "error": "!",
}

# Codex desktop's v1 rows are also the first nine rows of the v2 atlas.
_ATLAS_ROWS = {
    "idle": (280, 110, 110, 140, 140, 320),
    "running-right": (120,) * 7 + (220,),
    "running-left": (120,) * 7 + (220,),
    "waving": (140,) * 3 + (280,),
    "jumping": (140,) * 4 + (280,),
    "failed": (140,) * 7 + (240,),
    "waiting": (150,) * 5 + (260,),
    "running": (120,) * 5 + (220,),
    "review": (150,) * 5 + (280,),
}
_ACTIVITY_ANIMATION = {
    "sleeping": "waiting", "starting": "waiting", "waiting_configuration": "waiting",
    "offline": "waiting", "stopped": "waiting", "thinking": "running", "chatting": "waving",
    "browsing": "waiting", "watching": "waiting", "commenting": "running",
    "news": "running", "error": "failed",
}
_NATIVE_ACTIVITY_ANIMATION = {
    "sleeping": "sleep", "thinking": "think", "browsing": "dictionary", "watching": "peek",
    "commenting": "recheck", "news": "dictionary", "error": "shock",
}
_NATIVE_MOVES = {
    "日常": {
        "eat": "吃白饭", "meal-break": "坐下来吃饭", "satisfied": "吃饱啦", "hungry": "肚子饿了",
        "sleep": "打盹", "wake": "睡醒", "stretch": "伸懒腰", "tail-sway": "甩甩尾巴",
        "hum": "哼歌", "dance": "跳舞", "jump": "原地跳一下", "token-game": "玩筹码",
        "sneak": "踮脚", "shift": "换个站姿",
    },
    "表情": {
        "proud": "得意", "protest": "抗议", "sad": "伤心", "surprise": "惊讶",
        "peek": "探头看看", "shock": "吓一跳", "pout": "嘟嘴", "sorry": "抱歉",
    },
    "专注": {
        "think": "思考", "dictionary": "翻资料", "waiting": "等一下",
        "understood": "懂啦", "recheck": "再检查一下",
    },
}
_RICE_POSES = ("native-eat", "native-meal-break")
_NATIVE_IDLE_MOVES = ("stretch", "tail-sway", "hum", "peek", "dance", "shift",
                      "satisfied", "happy", "token-game")
_IDLE_THOUGHTS = {
    "gentle": (("歇一小会儿吧。今天还有时间，慢慢来。", "sleepy"),
               ("刚才静静待了会儿，心情突然很好。", "happy"), ("想在你旁边待片刻。", "shy")),
    "playful": (("我正在认真摸鱼。认真可是重点。", "proud"),
                ("灵感还没来，尾巴倒是先坐不住了。", "curious"), ("嘘，再给我半分钟发呆。", "shy")),
    "dry": (("这桌面挺安静。难得休息还没被排进待办。", "proud"),
            ("我就说，发呆也是正事。", "happy"), ("这种安静，倒省下了找耳机的功夫。", "curious")),
    "quiet": (("在呢。我在旁边待一会儿。", "shy"), ("今天这点安静，挺喜欢的。", "happy"),
              ("想歇歇眼睛。", "sleepy")),
    "cool": (("安静点也好。省心。", "proud"), ("我在。你先忙。", "shy"), ("歇会儿，有事再叫我。", "sleepy")),
    "dafeiyu": (("有点想找点新鲜的东西看看。", "curious"), ("尾巴闲不住，先晃两下。", "happy"),
                ("再给我偷偷眯一会儿。", "sleepy")),
    "bailong": (("歇会儿也好，待会儿再找点有意思的。", "sleepy"),
                ("有一点好奇心没用完，再留一会儿。", "curious"), ("我就安安静静在这里待会儿。", "shy")),
}
_TRAVEL_SPEED = {"walk": 60, "run": 110}


@dataclass(frozen=True)
class _Gait:
    anchors: tuple[float, ...]
    key_times: tuple[float, ...]
    airborne: tuple[int, ...]
    cycle_seconds: float
    settle_seconds: float

    def _position(self, phase: float) -> float:
        right = bisect_right(self.key_times, phase)
        left = right - 1
        fraction = (phase - self.key_times[left]) / (self.key_times[right] - self.key_times[left])
        return self.anchors[left] + (self.anchors[right] - self.anchors[left]) * fraction

    def distance(self, seconds: float) -> float:
        cycles, phase = divmod(seconds, self.cycle_seconds)
        return self.anchors[-1] * cycles + self._position(phase) - self._position(0.0)

    def stop_after(self, requested: float, available: float) -> float | None:
        half_cycle = self.cycle_seconds / 2
        half_stride = self.anchors[-1] / 2
        steps = max(1, round((min(requested, available) - self.distance(self.settle_seconds)) / half_stride))
        while steps >= 1:
            stop = steps * half_cycle + self.settle_seconds
            if self.distance(stop) <= available:
                return stop
            steps -= 1
        return None

    def sprite_shift(self, frame: int, seconds: float) -> float:
        if frame in self.airborne:
            return 0.0
        # Preserve most of the ground contact while letting the heel roll during a held drawing.
        progress = self._position(seconds % self.cycle_seconds)
        return (self.anchors[frame + 1] - progress) * 0.65


class _IdleBlink:
    """The fish's six idle cells have one closed-eye frame at index four."""

    def __init__(self, now: float) -> None:
        self.next_at = now + uniform(5.0, 9.0)
        self.open_at = now

    def frame(self, now: float) -> int:
        if now >= self.next_at:
            # A slow tick or a long walk must not replay a backlog of blinks.
            self.open_at = now + 0.125
            self.next_at = now + uniform(5.0, 9.0)
        return 4 if now < self.open_at else 0


@dataclass(frozen=True)
class _Animation:
    frames: tuple
    ends_ms: tuple[float, ...]
    loop: bool = True
    hold: bool = False
    gait: _Gait | None = None

    def index(self, elapsed: float, playback_rate: float) -> int:
        played = elapsed * playback_rate * 1000
        if self.loop:
            played %= self.ends_ms[-1]
        return min(bisect_right(self.ends_ms, played), len(self.frames) - 1)


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    clean = " ".join(value.split())
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


def _link(value: object) -> str:
    if not isinstance(value, str) or len(value) > 2048 or any(char.isspace() for char in value):
        return ""
    try:
        url = urlsplit(value)
    except ValueError:
        return ""
    return value if url.scheme == "https" and url.hostname and not url.username and not url.password else ""


def _thought_link(value: object) -> str:
    from .workflows import PUBLIC_WORK

    return value if isinstance(value, str) and PUBLIC_WORK.fullmatch(value) else ""


def _idle_thought(pet: str, identity: dict, previous: str) -> tuple[str, str]:
    markers = (
        ("gentle", ("温柔", "暖心", "gentle", "warm")),
        ("dry", ("毒舌", "吐槽", "sarcastic", "dry")),
        ("playful", ("俏皮", "活泼", "傲娇", "幽默", "playful", "witty")),
        ("cool", ("冷淡", "高冷", "cool")),
        ("quiet", ("安静", "冷静", "寡言", "quiet", "calm", "reserved")),
    )
    values = (str(identity.get(key) or "").lower() for key in ("tone_preset", "personality", "tone"))
    group = next((preset for style in values for preset, keywords in markers
                  if any(word in style for word in keywords)), pet)
    return choice([thought for thought in _IDLE_THOUGHTS[group] if thought[0] != previous])


def _time_label(value: object) -> str:
    try:
        if isinstance(value, str):
            timestamp = datetime.fromisoformat(value)
        elif type(value) in (int, float):
            timestamp = datetime.fromtimestamp(value).astimezone()
        else:
            return ""
        return timestamp.astimezone().strftime("%H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return ""


def _frame_image(frame, art: int, image_module):
    frame = frame.convert("RGBA")
    frame.thumbnail((art, art), image_module.Resampling.LANCZOS)
    # A color-keyed Tk window on Windows cannot display partial alpha cleanly.
    frame.putalpha(frame.getchannel("A").point(lambda alpha: 255 if alpha >= 113 else 0))
    return frame


def _desktop_animations(folder: Path, art: int, image_module) -> dict[str, _Animation]:
    manifest = _read_json(folder / "pet.json")
    version = manifest.get("spriteVersionNumber", 1)
    filename = manifest.get("spritesheetPath")
    if type(version) is not int or version not in (1, 2) or not isinstance(filename, str):
        return {}
    if not filename or filename in (".", "..") or any(char in filename for char in "/\\:\x00"):
        return {}
    sheet_path = folder / filename
    if sheet_path.suffix.lower() not in (".png", ".webp"):
        return {}
    try:
        if sheet_path.resolve().parent != folder.resolve():
            return {}
        with image_module.open(sheet_path) as source:
            height = 208 * (9 if version == 1 else 11)
            if (source.format not in ("PNG", "WEBP") or source.size != (192 * 8, height)
                    or getattr(source, "n_frames", 1) != 1):
                return {}
            sheet = source.convert("RGBA")
    except (OSError, RuntimeError, ValueError, image_module.DecompressionBombError):
        return {}

    animations = {}
    for row, (name, durations) in enumerate(_ATLAS_ROWS.items()):
        tiles = (sheet.crop((192 * col, 208 * row, 192 * (col + 1), 208 * (row + 1)))
                 for col in range(len(durations)))
        frames, times = [], []
        for tile, duration in zip(tiles, durations):
            if tile.getchannel("A").getbbox():
                frames.append(_frame_image(tile, art, image_module))
                times.append(duration)
        if frames:
            animations[name] = _Animation(tuple(frames), tuple(accumulate(times)))

    if version == 2:
        for index in range(16):
            x, y = 192 * (index % 8), 208 * (9 + index // 8)
            frame = sheet.crop((x, y, x + 192, y + 208))
            if frame.getchannel("A").getbbox():
                animations[f"look-{index}"] = _Animation((_frame_image(frame, art, image_module),), (1000,))
    return animations if "idle" in animations else {}


def _native_animations(folder: Path, art: int, image_module) -> dict[str, _Animation]:
    manifest = _read_json(folder / "manifest.v4.json")
    atlases, clips = manifest.get("atlases"), manifest.get("clips")
    if manifest.get("version") != 4 or not isinstance(atlases, dict) or not isinstance(clips, dict):
        return {}
    native = {}
    for name, atlas in atlases.items():
        if not isinstance(atlas, dict) or not name or not all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in name):
            continue
        columns, numbers = atlas.get("columns"), atlas.get("frames")
        if type(columns) is not int or not 1 <= columns <= 8 or not isinstance(numbers, list) or not 1 <= len(numbers) <= 64:
            continue
        if any(type(number) is not int or number < 0 for number in numbers):
            continue
        path = folder / f"{name}-192.webp"
        try:
            if path.resolve().parent != folder.resolve():
                continue
            with image_module.open(path) as source:
                rows = (len(numbers) + columns - 1) // columns
                if (source.format != "WEBP" or source.size != (192 * columns, 192 * rows)
                        or getattr(source, "n_frames", 1) != 1):
                    continue
                for index, number in enumerate(numbers):
                    x, y = 192 * (index % columns), 192 * (index // columns)
                    frame = image_module.new("RGBA", (192, 208))
                    frame.paste(source.crop((x, y, x + 192, y + 192)), (0, 16))
                    native[name, number] = _frame_image(frame, art, image_module)
        except (OSError, RuntimeError, ValueError, EOFError, image_module.DecompressionBombError):
            continue

    animations = {}
    for name, clip in clips.items():
        if not isinstance(clip, dict):
            continue
        refs, times = clip.get("frames"), clip.get("times")
        if (not isinstance(refs, list) or not isinstance(times, list) or not 1 <= len(refs) <= 64
                or len(refs) != len(times) or any(type(t) not in (int, float) or not 0 < t <= 5000 for t in times)):
            continue
        try:
            frames = tuple(native[tuple(ref)] for ref in refs)
        except (KeyError, TypeError):
            continue
        if name == "left":
            frames = tuple(frame.transpose(image_module.Transpose.FLIP_LEFT_RIGHT) for frame in frames)
        key = f"walk-{name}" if name in ("left", "right") else f"native-{name}"
        animations[key] = _Animation(frames, tuple(accumulate(times)), clip.get("loop") is True, clip.get("hold") is True)
    return animations


def _walk_cycle(folder: Path, art: int, image_module, *, running: bool = False) -> dict[str, _Animation]:
    pace = "running" if running else "walk"
    motion = _read_json(folder / "gait.json").get(pace, {})
    try:
        filename = "run-cycle.webp" if running else "walk-cycle.webp"
        with image_module.open(folder / filename) as sheet:
            if sheet.size != (192 * 8, 208) or sheet.format != "WEBP" or getattr(sheet, "n_frames", 1) != 1:
                return {}
            frames = [sheet.crop((x, 0, x + 192, 208)).convert("RGBA") for x in range(0, sheet.width, 192)]
    except (OSError, ValueError, image_module.DecompressionBombError):
        return {}
    if any(not frame.getchannel("A").getbbox() for frame in frames):
        return {}
    frame_ms = 90 if running else 110
    times = tuple(accumulate((frame_ms,) * 8))
    gait = None
    if isinstance(motion, dict):
        durations = motion.get("durations_ms", [])
        anchors = motion.get("root_x", [])
        soles = motion.get("sole_y", [])
        scales = motion.get("body_scale_y", [])
        airborne = motion.get("airborne", [])
        if (isinstance(durations, list) and len(durations) == 4
                and all(type(value) is int and 50 <= value <= 300 for value in durations)
                and isinstance(anchors, list) and len(anchors) == 9
                and all(type(value) is int and 0 <= value <= 192 for value in anchors)
                and anchors[0] == 0 and all(a < b for a, b in zip(anchors, anchors[1:]))
                and isinstance(soles, list) and len(soles) == 8
                and all(type(value) is int and 150 <= value < 208 for value in soles)
                and isinstance(scales, list) and len(scales) == 8
                and all(type(value) in (int, float) and 0.90 <= value <= 1.10 for value in scales)
                and isinstance(airborne, list) and all(type(index) is int and 0 <= index < 8 for index in airborne)):
            times = tuple(accumulate(durations * 2))
            # Each stance is pinned to the measured sole. The lift occurs only on the frame with no support leg.
            for index, (frame, sole, scale) in enumerate(zip(frames, soles, scales)):
                resized = frame.resize((192, round(208 * scale)), image_module.Resampling.LANCZOS)
                target_sole = 175 if index in airborne else 193
                grounded = image_module.new("RGBA", frame.size)
                grounded.paste(resized, (0, round(target_sole - sole * resized.height / frame.height)))
                frames[index] = grounded
            centers = tuple((start + end) / 2000 for start, end in zip((0, *times), times))
            cycle = times[-1] / 1000
            # Add the adjacent poses on either side so position interpolates across the loop seam.
            travel_x = tuple(value * art / 208 for value in (anchors[-2] - anchors[-1], *anchors))
            travel_at = (centers[-1] - cycle, *centers, centers[0] + cycle)
            gait = _Gait(travel_x, travel_at, tuple(airborne), cycle, centers[1])
    right = tuple(_frame_image(frame, art, image_module) for frame in frames)
    left = tuple(frame.transpose(image_module.Transpose.FLIP_LEFT_RIGHT) for frame in right)
    return {f"{pace}-right": _Animation(right, times, gait=gait), f"{pace}-left": _Animation(left, times, gait=gait)}


def _look_direction(dx: int, dy: int) -> int | None:
    if not 18 <= math.hypot(dx, dy) <= 260:
        return None
    return math.floor(math.atan2(dx, -dy) * 8 / math.pi + 0.5) % 16


def _advance_walk(delta: int, distance: float, remainder: float) -> tuple[int, float]:
    # Adapted from YunYueSama/codex-deepseek-pet, packages/core/walk.cjs.
    total = min(abs(delta), max(0.0, distance) + remainder)
    pixels = math.floor(total)
    return (-pixels if delta < 0 else pixels), total - pixels


def _process_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259
    finally:
        kernel.CloseHandle(handle)


@dataclass(frozen=True)
class Status:
    pet: str
    name: str
    activity: str
    caption: str
    detail: str = ""
    url: str = ""
    updated: str = ""
    qq_link: str = ""

    @property
    def color(self) -> str:
        return _ACTIVITY.get(self.activity, _ACTIVITY["idle"])[1]


def read_status(home: Path) -> Status:
    state = _read_json(home / "status.json")
    host = _text(state.get("host"), 32) or home.name
    pet = _text(state.get("pet"), 32)
    if pet not in _PETS:
        pet = "dafeiyu" if host in ("deepseekharness", "deepseek", "dsh") else "bailong"
    name = _text(state.get("name"), 30) or _PETS[pet][0]
    if not state:
        return Status(pet, name, "offline", _ACTIVITY["offline"][0], "启动后台后会在这里显示正在进行的活动。")

    action = _text(state.get("activity"), 32)
    activity = _ALIASES.get(action.casefold(), action.casefold()) or "idle"
    if activity in _ACTIVITY:
        caption = _ACTIVITY[activity][0]
    else:
        activity = "unknown"
        caption = action if any("\u3400" <= char <= "\u9fff" for char in action) else _ACTIVITY[activity][0]
    pid = state.get("service_pid", state.get("pid"))
    if type(pid) is int and 0 < pid <= 0xFFFFFFFF and not _process_alive(pid):
        return Status(pet, name, "stopped", _ACTIVITY["stopped"][0], "启动后台即可恢复活动状态。")
    detail = _text(state.get("detail"), 220)
    if activity == "waiting_configuration" and detail.startswith("缺少模型密钥"):
        detail = "请先配置模型密钥。"
    else:
        detail = _DETAIL_LABELS.get((activity, detail), detail)
    link_state = _text(state.get("qq_link"), 30)
    if activity == "offline" and link_state in LABELS and link_state != "online":
        caption, detail = LABELS[link_state]
    return Status(
        pet, name, activity, caption,
        detail,
        _link(state.get("url")),
        _time_label(state.get("updated_at")),
        link_state,
    )


def _work_area(widget: tk.Misc, x: int, y: int) -> tuple[int, int, int, int]:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.WinDLL("user32")
        user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 2)
        info = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            area = info.rcWork
            return area.left, area.top, area.right, area.bottom
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


def _place(window: tk.Tk | tk.Toplevel, x: int, y: int) -> None:
    # Tk treats minus signs as offsets from the far edge. Use desktop coordinates
    # directly on Windows so the pet can sit on a monitor left of the primary.
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetParent.argtypes = (wintypes.HWND,)
        user32.GetParent.restype = wintypes.HWND
        user32.SetWindowPos.argtypes = (
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        )
        inner = window.winfo_id()
        wrapper = user32.GetParent(inner) or inner
        user32.SetWindowPos(wrapper, None, x, y, 0, 0, 0x0015)
    else:
        window.geometry(f"+{max(0, x)}+{max(0, y)}")


def _avoid_activation(window: tk.Toplevel) -> None:
    from win32con import GWL_EXSTYLE, WS_EX_NOACTIVATE
    from win32gui import GetParent, GetWindowLong, SetWindowLong

    window.update_idletasks()
    wrapper = GetParent(window.winfo_id()) or window.winfo_id()
    SetWindowLong(wrapper, GWL_EXSTYLE, GetWindowLong(wrapper, GWL_EXSTYLE) | WS_EX_NOACTIVATE)


def _show_bubble_at(window: tk.Toplevel, width: int, height: int, x: int, y: int) -> None:
    # The Tk window contains live controls. Its separate surface supplies only the rim and corners.
    window.geometry(f"{width}x{height}")
    window.update_idletasks()
    inset = BUBBLE_INSET if sys.platform == "win32" else 0
    position = x + inset, y + inset
    if not window.winfo_ismapped():
        _place(window, *position)
        window.deiconify()
        window.update_idletasks()
    _place(window, *position)
    if sys.platform != "win32" or getattr(window, "_bubble_border_fallback", False):
        return

    import pywintypes
    from win32gui import GetParent

    surface = getattr(window, "_bubble_surface", None)
    try:
        if surface is None:
            wrapper = GetParent(window.winfo_id()) or window.winfo_id()
            surface = BubbleSurface(wrapper, _PANEL, _BUBBLE_BORDER)
            window._bubble_surface = surface
            window.bind("<Destroy>", lambda event: surface.close() if event.widget is window else None, add="+")
        surface.show()
    except (OSError, pywintypes.error):
        if surface is not None:
            surface.close()
        window._bubble_border_fallback = True
        window.configure(highlightthickness=1, highlightbackground=_BUBBLE_BORDER, highlightcolor=_BUBBLE_BORDER)


def _preserve_observation_focus(root: tk.Tk, canvas: tk.Canvas):
    """A tap, drag or context menu must not leave the pet as the foreground app."""
    import ctypes
    from ctypes import wintypes

    from win32con import MA_NOACTIVATE, WM_LBUTTONDOWN, WM_MOUSEACTIVATE, WM_NCDESTROY, WM_RBUTTONDOWN
    from win32gui import GetParent

    comctl = ctypes.WinDLL("comctl32")
    pointer = ctypes.c_size_t
    result = ctypes.c_ssize_t
    procedure = ctypes.WINFUNCTYPE(result, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                  wintypes.LPARAM, pointer, pointer)
    install, remove, default = comctl.SetWindowSubclass, comctl.RemoveWindowSubclass, comctl.DefSubclassProc
    install.argtypes = (wintypes.HWND, procedure, pointer, pointer)
    install.restype = wintypes.BOOL
    remove.argtypes = (wintypes.HWND, procedure, pointer)
    remove.restype = wintypes.BOOL
    default.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    default.restype = result

    @procedure
    def preserve(window, message, wparam, lparam, subclass_id, _reference):
        if message == WM_MOUSEACTIVATE:
            button = (lparam >> 16) & 0xffff
            if button in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
                return MA_NOACTIVATE
        if message == WM_NCDESTROY:
            remove(window, preserve, subclass_id)
        return default(window, message, wparam, lparam)

    inner = root.winfo_id()
    for window in {canvas.winfo_id(), inner, GetParent(inner)} - {0}:
        install(window, preserve, 1, 0)
    # The native callback must stay alive until all these windows are destroyed.
    return preserve


def _bubble_text(text: str, measure, width: int = 236) -> str:
    """Balance short Chinese lines, keeping punctuation and numbers attached."""
    if measure(text) <= width:
        return text
    ends = "？！。，、；：…！？」』）】.,?!%％"
    starts = "「『（【"
    sizes = {char: measure(char) for char in set(text)}
    n = len(text)
    best = [math.inf] * n + [0.0]
    cut = [n] * n
    for i in range(n - 1, -1, -1):
        length = 0
        for j in range(i + 1, n + 1):
            length += sizes[text[j - 1]]
            if length > width and j > i + 1:
                break
            cost = best[j] + (1 - length / width) ** 2 + 0.38
            if j < n:
                a, b = text[j - 1], text[j]
                if a in starts or b in ends or (a.isascii() and a.isalnum() and b.isascii() and b.isalnum()):
                    cost += 4
                if a in ends or a.isspace():
                    cost -= 0.22
                if b.isspace():
                    cost += 0.4
            if cost < best[i]:
                best[i], cut[i] = cost, j
    result, index = [], 0
    while index < n:
        result.append(text[index:cut[index]].strip())
        index = cut[index]
    return "\n".join(result)


def _pointer_over(widget: tk.Toplevel) -> bool:
    x, y = widget.winfo_pointerxy()
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return left <= x < left + widget.winfo_width() and top <= y < top + widget.winfo_height()


class PetOverlay:
    WIDTH = 208
    HEIGHT = 226
    ART = 172

    def __init__(self, root: tk.Tk, home: Path, image_module, photo_module, desktop_host: str | None = None) -> None:
        self.root = root
        self.home = home
        self.image_module = image_module
        self.photo_module = photo_module
        self.status = read_status(home)
        self.host = desktop_host or ("codex" if self.status.pet == "bailong" else "deepseekharness")
        self._focus_until = 0.0
        self._focus_modified = None
        self._qq_notice_shown = set()
        self._poll_failed = False
        self._missing_updates = 0
        self._launch_error = ""
        self._pending_windows = {}
        self._visibility = Visibility(home)
        self._visibility_failed = False
        self.portrait = None
        self.photo = None
        self.animations: dict[str, _Animation] = {}
        self.photo_cache: dict[tuple[str, int], object] = {}
        self.last_sprite: tuple[str, int] | None = None
        self.animation_started = monotonic()
        self.last_tick = self.animation_started
        self._idle_blink = _IdleBlink(self.last_tick)
        self.next_roam = self.last_tick + 4
        self.next_pace = "walk"
        self.travel_target: int | None = None
        self.travel_direction = "left"
        self.travel_pace = "walk"
        self.travel_remainder = 0.0
        self.travel_phase = 0.0
        self.travel_stop_phase = 0.0
        self.manual_travel = False
        self.hovered = False
        self.preview: tuple[str, float] | None = None
        self.idle_motion: tuple[str, float] | None = None
        self.last_idle_motion = ""
        self.next_idle_motion = self.last_tick + 8
        self.roam_enabled = tk.BooleanVar(master=root, value=True)
        self.bubble: tk.Toplevel | None = None
        self.dismiss_status_at = 0.0
        self.drag = None
        self.dragged = False
        self.tap = 0.0

        root.title("虚拟助手桌宠")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=_CLEAR)
        if sys.platform == "win32":
            root.attributes("-toolwindow", True)
            root.attributes("-transparentcolor", _CLEAR)
        root.geometry(f"{self.WIDTH}x{self.HEIGHT}")

        self.canvas = tk.Canvas(root, width=self.WIDTH, height=self.HEIGHT,
                                highlightthickness=0, borderwidth=0, bg=_CLEAR, cursor="hand2")
        self.canvas.pack()
        self.sprite = self.canvas.create_image(self.WIDTH / 2, 94)
        self.fallback = self.canvas.create_text(self.WIDTH / 2, 107, text="", width=150,
                                                fill=_TEXT, font=(_FONT, 12, "bold"))
        self.glyph = self.canvas.create_text(162, 37, text="", font=(_FONT, 15, "bold"))
        self.pill = self.canvas.create_polygon(8, 0, smooth=True, splinesteps=12,
                                               fill=_PANEL, outline=_PANEL_EDGE)
        self.lamp = self.canvas.create_oval(0, 0, 0, 0, outline="")
        self.caption = self.canvas.create_text(self.WIDTH / 2 + 5, 205, text="", fill=_TEXT,
                                               font=(_FONT, 9))

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", self._menu_at)
        self.canvas.bind("<Enter>", lambda _event: self._hover(True))
        self.canvas.bind("<Leave>", lambda _event: self._hover(False))
        root.bind("<Escape>", lambda _event: self._dismiss_bubbles())
        root.bind("<Alt-F4>", lambda _event: root.destroy())

        self.menu = tk.Menu(root, tearoff=False, bg=_PANEL, fg=_TEXT,
                            activebackground=_PANEL_EDGE, activeforeground=_TEXT, font=(_FONT, 10))
        self.menu.add_command(label="查看当前活动", command=self._show_bubble)
        self.menu.add_command(label="打开桌宠手记", command=self._open_panel)
        self.menu.add_command(label="专注 25 分钟", command=self._toggle_focus)
        self.menu.add_checkbutton(label="在桌面自由走动", variable=self.roam_enabled)
        if (self.home / BINDING).is_file() or cloud_link.linked(self.home):
            self.menu.add_command(label="QQ 登录与重连", command=self._open_qq_login)
        self.motion_menu = tk.Menu(self.menu, tearoff=False, bg=_PANEL, fg=_TEXT,
                                   activebackground=_PANEL_EDGE, activeforeground=_TEXT, font=(_FONT, 10))
        self.motion_menu.add_command(label="走几步", command=lambda: self._start_travel("walk", manual=True))
        self.motion_menu.add_command(label="跑几步", command=lambda: self._start_travel("run", manual=True))
        self.motion_menu.add_separator()
        self.motion_menu.add_command(label="挥手", command=lambda: self._preview_animation("waving"))
        self.motion_menu.add_command(label="开心", command=lambda: self._preview_animation(self._happy_pose()))
        self.motion_menu.add_command(label="委屈", command=lambda: self._preview_animation(self._sad_pose()))
        self.extra_motion_menus: list[tk.Menu] = []
        self.menu.add_cascade(label="试试动作", menu=self.motion_menu)
        self.desktop = _DesktopOverlay(self, desktop_host) if desktop_host and sys.platform == "win32" else None
        self.menu.add_separator()
        self.menu.add_command(label="关闭桌宠", command=root.destroy)
        self._load_portrait()
        self._draw_status()
        root.update_idletasks()
        if self.desktop is not None:
            self._context_menu_focus = _preserve_observation_focus(root, self.canvas)
        point = _read_json(home / "pet-position.json")
        x, y = point.get("x"), point.get("y")
        if type(x) is not int or type(y) is not int:
            _, _, right, bottom = _work_area(root, 0, 0)
            x, y = right - self.WIDTH - 22, bottom - self.HEIGHT - 16
        left, top, right, bottom = _work_area(root, x, y)
        _place(root, max(left, min(x, right - self.WIDTH)), max(top, min(y, bottom - self.HEIGHT)))
        self._poll_status()
        self._animate()

    def _load_portrait(self) -> None:
        self._finish_travel(monotonic())
        self.preview = None
        self.idle_motion = None
        self.last_sprite = None
        folder = _ASSETS / self.status.pet
        self.animations = _desktop_animations(folder, self.ART, self.image_module)
        if self.animations and self.status.pet == "dafeiyu":
            self.animations.update(_native_animations(folder / "v4", self.ART, self.image_module))
            self.animations.update(_walk_cycle(folder, self.ART, self.image_module))
            self.animations.update(_walk_cycle(folder, self.ART, self.image_module, running=True))
        self.photo_cache.clear()
        mobile = "running-left" in self.animations and "running-right" in self.animations
        self.menu.entryconfigure("在桌面自由走动", state="normal" if mobile else "disabled")
        for index in (0, 1):
            self.motion_menu.entryconfigure(index, state="normal" if mobile else "disabled")
        for index, pose in enumerate(("waving", self._happy_pose(), self._sad_pose()), start=3):
            self.motion_menu.entryconfigure(index, state="normal" if pose in self.animations else "disabled")
        self._rebuild_action_menus()
        if "idle" in self.animations:
            self.portrait = None
            self.canvas.itemconfigure(self.fallback, text="")
            return
        try:
            with self.image_module.open(_ASSETS / f"{self.status.pet}.png") as source:
                portrait = source.convert("RGBA")
            bounds = portrait.getchannel("A").point(lambda alpha: 255 if alpha >= 120 else 0).getbbox()
            if not bounds:
                raise ValueError("Sprite is empty")
            portrait = portrait.crop(bounds)
            portrait.thumbnail((self.ART, self.ART), self.image_module.Resampling.LANCZOS)
        except (ValueError, OSError):
            self.portrait = None
            self.canvas.itemconfigure(self.fallback, text=self.status.name, fill=_PETS[self.status.pet][1])
            self.canvas.itemconfigure(self.sprite, image="")
            return
        self.portrait = portrait
        self.canvas.itemconfigure(self.fallback, text="")

    def _rebuild_action_menus(self) -> None:
        if self.extra_motion_menus:
            self.motion_menu.delete(6, "end")
            for menu in self.extra_motion_menus:
                menu.destroy()
            self.extra_motion_menus.clear()
        if self.status.pet == "bailong":
            groups = {"其他动作": {"jumping": "微笑招手", "waiting": "等回应", "running": "敲键盘"}}
        else:
            groups = {label: {f"native-{name}": title for name, title in actions.items()}
                      for label, actions in _NATIVE_MOVES.items()}
        for label, actions in groups.items():
            available = [(pose, title) for pose, title in actions.items() if pose in self.animations]
            if not available:
                continue
            menu = tk.Menu(self.motion_menu, tearoff=False, bg=_PANEL, fg=_TEXT,
                           activebackground=_PANEL_EDGE, activeforeground=_TEXT, font=(_FONT, 10))
            for pose, title in available:
                menu.add_command(label=title, command=lambda action=pose: self._preview_animation(action))
            self.motion_menu.add_cascade(label=label, menu=menu)
            self.extra_motion_menus.append(menu)

    def _draw_status(self) -> None:
        scanning = self.desktop is not None and self.desktop.scanning
        glance = self.desktop is not None and self.desktop.glancing
        caption = _text("探头看看" if glance else "正在看" if scanning else self.status.caption, 14)
        self.canvas.itemconfigure(self.caption, text=caption)
        left, _, right, _ = self.canvas.bbox(self.caption)
        left -= 25
        right += 11
        top, bottom, radius = 192, 219, 12
        self.canvas.coords(self.pill, left, top + radius, left, top, left + radius, top,
                           right - radius, top, right, top, right, top + radius,
                           right, bottom - radius, right, bottom, right - radius, bottom,
                           left + radius, bottom, left, bottom, left, bottom - radius)
        self.canvas.coords(self.lamp, left + 11, 202, left + 17, 208)
        self.canvas.itemconfigure(self.lamp, fill=self.status.color)
        self.canvas.itemconfigure(self.glyph, fill=self.status.color,
                                  text=_GLYPHS.get(self.status.activity, ""))

    def _return_to_work_area(self, x: int, y: int) -> None:
        self._finish_travel(monotonic())
        self.next_roam = monotonic() + 12
        self.drag = None
        self.dragged = False
        _place(self.root, x, y)
        raise_overlay(self.root)
        if self.bubble is not None:
            self._update_bubble()

    def _recall(self) -> None:
        from .settings import write_json

        self._dismiss_bubbles()
        if not self.root.winfo_ismapped():
            self.root.deiconify()
        self.root.update_idletasks()
        x, y = home_position(_work_area(self.root, 0, 0), self.WIDTH, self.HEIGHT)
        self._return_to_work_area(x, y)
        self._preview_animation("waving")
        try:
            write_json(self.home / "pet-position.json", {"x": x, "y": y})
        except OSError:
            pass

    def _poll_status(self) -> None:
        guard = getattr(self, "_visibility", None)
        if guard is not None:
            try:
                guard.tick(self)
                self._visibility_failed = False
            except Exception as exc:
                if not self._visibility_failed:
                    _log.warning("桌宠显示检查失败，稍后重试 (%s)", type(exc).__name__)
                self._visibility_failed = True
        try:
            self._refresh_status()
            if self.desktop is not None:
                self._dismiss_unattended_status(monotonic())
        except Exception as exc:
            # Exceptions in a Tk callback otherwise permanently cancel its next tick.
            # Avoid writing status text or the operator's paths to the diagnostic log.
            if not self._poll_failed:
                _log.warning("桌宠状态刷新失败，稍后重试 (%s)", type(exc).__name__)
            self._poll_failed = True
        else:
            self._poll_failed = False
        finally:
            try:
                self.root.after(1000 if self._poll_failed else 500, self._poll_status)
            except tk.TclError:
                pass  # The window has already been destroyed.

    def _refresh_status(self) -> None:
        self._read_focus()
        status = read_status(self.home)
        # A short sharing violation while the service replaces status.json is
        # not a QQ disconnect. Real offline events have a timestamp or link state.
        if (status.activity == "offline" and not status.updated and not status.qq_link
                and self.status.updated and self._missing_updates < 2):
            self._missing_updates += 1
            return
        self._missing_updates = 0
        if self._focus_until > time.time() and status.activity != "focus":
            end = datetime.fromtimestamp(self._focus_until)
            status = Status(status.pet, status.name, "focus", "专注中", f"专注到 {end:%H:%M}，暂时收起主动互动。")
        if self._poll_failed or status != self.status:
            previous = self.status
            self.status = status
            if self.status.pet != previous.pet or self.status.name != previous.name:
                self._load_portrait()
            self._draw_status()
            if self.bubble is not None:
                self._update_bubble()
        self._notify_qq_login()

    def _notify_qq_login(self) -> None:
        if self.status.qq_link == "online":
            self._qq_notice_shown.clear()
        elif (self.status.activity == "offline" and self.status.qq_link in NEEDS_USER
              and self.status.qq_link not in self._qq_notice_shown
              and self._focus_until <= time.time()):
            self._show_bubble()
            self._qq_notice_shown.add(self.status.qq_link)

    def _read_focus(self) -> None:
        from contextlib import closing

        db_path = self.home / "state.sqlite3"
        try:
            modified = db_path.stat().st_mtime_ns
            if modified == self._focus_modified:
                return
            with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.02)) as db:
                row = db.execute("SELECT value FROM setting WHERE key='focus_until'").fetchone()
            self._focus_until = float(row[0]) if row else 0.0
            self._focus_modified = modified
            if self._focus_until > time.time() and self.status.activity != "focus":
                self._finish_travel(monotonic())
                if self.desktop is not None:
                    self.desktop.cancel()
        except (OSError, ValueError, sqlite3.Error):
            pass

    def _toggle_focus(self) -> None:
        from .core import Store
        from .desk import focus_until, set_focus

        if cloud_link.linked(self.home):
            if getattr(self, "_focus_pending", False):
                return
            self._focus_pending = True
            self._hide_bubble()
            value = 0 if self._focus_until > time.time() else 25
            pool = ThreadPoolExecutor(max_workers=1)
            future = pool.submit(cloud_link.request, self.home, self.host, "action", {"action": "focus", "value": value})
            pool.shutdown(wait=False)

            def done():
                if not future.done():
                    self.root.after(160, done)
                    return
                self._focus_pending = False
                try:
                    self._launch_error = future.result()["message"]
                except Exception:
                    self._launch_error = "云端没有确认专注设置，请在手记里核对。"
                self._show_bubble()
            self.root.after(160, done)
            return
        store = Store(self.home / "state.sqlite3")
        try:
            self._focus_until = set_focus(store, 0 if focus_until(store) else 25)
        finally:
            store.close()
        self._hide_bubble()

    def _open_panel(self) -> None:
        self._open_window("panel")

    def _open_qq_login(self) -> None:
        self._open_window("qq-login")

    def _open_window(self, command: str) -> None:
        if command in self._pending_windows:
            if self.bubble is not None:
                self._launch_error = "手记正在打开，请稍等。" if command == "panel" else "正在打开 QQ 登录窗口。"
                self._update_bubble()
            return
        self._dismiss_bubbles()
        try:
            process = start_child(self.home, self.host, command)
        except (OSError, ValueError):
            self._window_failed(command)
            return
        self._pending_windows[command] = process
        self.root.after(350, self._check_window, command, process, 0)

    def _check_window(self, command, process, checks: int) -> None:
        if self._pending_windows.get(command) is not process:
            return
        code = process.poll()
        if code is None and checks < 5:
            self.root.after(500, self._check_window, command, process, checks + 1)
            return
        self._pending_windows.pop(command, None)
        if code:
            self._window_failed(command)
        elif self.bubble is not None and self._launch_error:
            self._launch_error = ""
            self._update_bubble()

    def _window_failed(self, command: str) -> None:
        self._launch_error = ("手记没能打开。请检查默认浏览器，再点「手记」重试。"
                              if command == "panel" else "QQ 登录窗口没能打开，请检查本机登录设置后重试。")
        self._show_bubble()

    def _can_roam(self) -> bool:
        return (self.roam_enabled.get() and not self.hovered and self.status.activity == "idle"
                and "running-left" in self.animations and "running-right" in self.animations)

    def _finish_travel(self, now: float) -> None:
        if self.travel_target is not None:
            self.next_roam = now + uniform(9, 17)
        self.travel_target = None
        self.travel_remainder = 0.0
        self.manual_travel = False

    def _start_travel(self, pace: str, *, manual: bool = False) -> None:
        if "running-left" not in self.animations or "running-right" not in self.animations:
            return
        if manual:
            self._hide_bubble()
            self.preview = None
        x, y = self.root.winfo_x(), self.root.winfo_y()
        left, _, right, _ = _work_area(self.root, x + self.WIDTH // 2, y + self.HEIGHT // 2)
        max_x = max(left, right - self.WIDTH)
        distance = uniform(125, 235) if pace == "walk" else uniform(290, 440)
        destinations = []
        for direction, room, sign in (("left", x - left, -1), ("right", max_x - x, 1)):
            if room < 24:
                continue
            pose, _ = self._travel_animation(pace, direction)
            gait = self.animations[pose].gait
            if isinstance(gait, _Gait):
                stop_phase = gait.stop_after(distance, room)
                if stop_phase is None:
                    continue
                travel = round(gait.distance(stop_phase))
            else:
                stop_phase = 0.0
                travel = min(room, round(distance))
            destinations.append((direction, sign * travel, stop_phase))
        if not destinations:
            self.next_roam = monotonic() + 10
            return
        self.travel_direction, delta, self.travel_stop_phase = choice(destinations)
        self.travel_target = x + delta
        self.travel_pace = pace
        self.travel_remainder = 0.0
        self.travel_phase = 0.0
        self.manual_travel = manual

    def _travel_animation(self, pace: str, direction: str) -> tuple[str, float]:
        walk = f"walk-{direction}"
        if pace == "walk" and walk in self.animations:
            return walk, 1.0
        return f"running-{direction}", 0.78 if pace == "walk" else 1.25

    def _travel_step(self, now: float, elapsed: float) -> tuple[str, float] | None:
        if (self.drag is not None or self.bubble is not None or (self.desktop is not None and self.desktop.visible)
                or (not self.manual_travel and not self._can_roam())):
            self._finish_travel(now)
            return None
        if self.travel_target is None and now >= self.next_roam:
            if self.idle_motion and self.idle_motion[0] in _RICE_POSES and now < self.idle_motion[1]:
                return None
            self._start_travel(self.next_pace)
            self.next_pace = "run" if self.next_pace == "walk" else "walk"
        if self.travel_target is None:
            return None

        x, y = self.root.winfo_x(), self.root.winfo_y()
        delta = self.travel_target - x
        pose, rate = self._travel_animation(self.travel_pace, self.travel_direction)
        gait = self.animations[pose].gait
        if isinstance(gait, _Gait):
            previous_phase = self.travel_phase
            self.travel_phase = min(previous_phase + elapsed, self.travel_stop_phase)
            if self.travel_phase == self.travel_stop_phase:
                step = delta
                self._finish_travel(now)
            else:
                distance = gait.distance(self.travel_phase) - gait.distance(previous_phase)
                step, self.travel_remainder = _advance_walk(delta, distance, self.travel_remainder)
        else:
            distance = _TRAVEL_SPEED[self.travel_pace] * elapsed
            step, self.travel_remainder = _advance_walk(delta, distance, self.travel_remainder)
            if step == delta:
                self._finish_travel(now)
        if step:
            _place(self.root, x + step, y)
        return pose, rate

    def _hover(self, hovered: bool) -> None:
        self.hovered = hovered
        if not hovered:
            self.next_roam = max(self.next_roam, monotonic() + 1.5)
        elif (self.status.pet == "bailong" and self.status.activity == "idle"
              and self.preview is None and not self.manual_travel and self.drag is None and self.bubble is None):
            self._preview_animation("jumping")

    def _happy_pose(self) -> str:
        if "native-happy" in self.animations:
            return "native-happy"
        return "review" if self.status.pet == "bailong" else "jumping"

    def _sad_pose(self) -> str:
        return "native-sad" if "native-sad" in self.animations else "failed"

    def _preview_animation(self, pose: str) -> None:
        if pose not in self.animations:
            return
        now = monotonic()
        self._finish_travel(now)
        animation = self.animations[pose]
        self.preview = pose, now + animation.ends_ms[-1] / 1000 + (0.55 if animation.hold else 0)
        self.last_sprite = None

    def _idle_pose(self, now: float) -> str:
        if self.status.pet == "bailong":
            x, y = self.root.winfo_pointerxy()
            direction = _look_direction(x - (self.root.winfo_x() + self.WIDTH // 2),
                                        y - (self.root.winfo_y() + 66))
            pose = f"look-{direction}"
            return pose if pose in self.animations else "idle"
        if self.hovered:
            self.idle_motion = None
            return "idle"
        if self.idle_motion and now < self.idle_motion[1]:
            return self.idle_motion[0]
        if now < self.next_idle_motion:
            return "idle"
        self.next_idle_motion = now + uniform(12, 23)
        available = [f"native-{name}" for name in _NATIVE_IDLE_MOVES
                     if f"native-{name}" in self.animations and f"native-{name}" != self.last_idle_motion]
        rice = [pose for pose in _RICE_POSES if pose in self.animations and pose != self.last_idle_motion]
        if not available and not rice:
            return "idle"
        pose = choice(rice if rice and (not available or random() < 0.4) else available)
        self.last_idle_motion = pose
        self.idle_motion = pose, now + self.animations[pose].ends_ms[-1] / 1000
        if pose in _RICE_POSES and self.desktop is not None:
            self.desktop.record_rice()
        return pose

    def _activity_pose(self, elapsed: float, now: float) -> tuple[str, float]:
        travel = self._travel_step(now, elapsed)
        activity = self.status.activity
        if travel:
            self.idle_motion = None
            return travel
        if activity == "idle" and self.drag is None and self.bubble is None:
            return self._idle_pose(now), 1.0
        self.idle_motion = None
        if activity == "sharing":
            return self._happy_pose(), 1.0
        native = f"native-{_NATIVE_ACTIVITY_ANIMATION.get(activity, '')}"
        return (native if native in self.animations else _ACTIVITY_ANIMATION.get(activity, "idle")), 1.0

    def _display_animation(self, pose: str, now: float, rate: float) -> None:
        if pose not in self.animations:
            pose = "idle"
        animation = self.animations.get(pose)
        if animation is None:
            return
        if self.last_sprite is None or self.last_sprite[0] != pose:
            self.animation_started = now
        if pose == "idle" and self.status.pet == "dafeiyu" and len(animation.frames) == 6:
            frame = self._idle_blink.frame(now)
        elif animation.gait is None:
            frame = animation.index(now - self.animation_started, rate)
        else:
            frame = animation.index(self.travel_phase, 1.0)
            direction = -1 if pose.endswith("-left") else 1
            shift = animation.gait.sprite_shift(frame, self.travel_phase)
            self.canvas.coords(self.sprite, self.WIDTH / 2 + direction * shift, 94)
        sprite = (pose, frame)
        if sprite == self.last_sprite:
            return
        if sprite not in self.photo_cache:
            self.photo_cache[sprite] = self.photo_module.PhotoImage(animation.frames[frame], master=self.root)
        self.canvas.itemconfigure(self.sprite, image=self.photo_cache[sprite])
        if animation.gait is None:
            self.canvas.coords(self.sprite, self.WIDTH / 2, 94)
        self.last_sprite = sprite

    def _animate(self) -> None:
        now = monotonic()
        elapsed = min(0.1, now - self.last_tick)
        self.last_tick = now
        if now - self.tap < 0.45 and "waving" in self.animations and self.preview is None:
            self._preview_animation("waving")
            self.tap = 0.0
        if self.preview and self.preview[1] <= now:
            self.preview = None

        if self.animations:
            if self.preview:
                pose, rate = self.preview[0], 1.0
            else:
                pose, rate = self._activity_pose(elapsed, now)
            self._display_animation(pose, now, rate)
        if self.portrait is not None:
            self._animate_portrait(now)
        self.canvas.coords(self.glyph, 164, 38 + math.sin(now * 2.5) * 2)
        self.root.after(33 if self.animations else 100, self._animate)

    def _animate_portrait(self, now: float) -> None:
        phase = now * 2.5
        activity = self.status.activity
        tilt, squash, bounce = 0.0, 1.0, math.sin(phase) * 2.5
        if activity in ("sleeping", "waiting_configuration", "offline", "stopped"):
            tilt, squash, bounce = -5, 0.91 + math.sin(phase / 2) * 0.02, math.sin(phase / 2)
        elif activity == "thinking":
            tilt = math.sin(phase) * 5
        elif activity in ("chatting", "commenting"):
            squash = 0.98 + math.sin(phase * 2) * 0.035
        elif activity == "watching":
            tilt = 3 + math.sin(phase) * 1.4
        elif activity in ("news", "sharing"):
            bounce = -abs(math.sin(phase)) * 7
        if (since_tap := now - self.tap) < 0.45:
            bounce -= math.sin(since_tap / 0.45 * math.pi) * 10

        method = self.image_module.Resampling.BICUBIC
        portrait = self.portrait
        if squash != 1:
            portrait = portrait.resize((portrait.width, round(portrait.height * squash)), method)
        if tilt:
            portrait = portrait.rotate(tilt, method, expand=True)
        self.photo = self.photo_module.PhotoImage(_frame_image(portrait, self.ART, self.image_module), master=self.root)
        self.canvas.itemconfigure(self.sprite, image=self.photo)
        self.canvas.coords(self.sprite, self.WIDTH / 2, 94 + bounce)

    def _press(self, event) -> None:
        if self.desktop is not None:
            self.desktop.cancel()
        self.drag = (event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y())
        self.dragged = False

    def _move(self, event) -> None:
        if self.drag is None:
            return
        start_x, start_y, window_x, window_y = self.drag
        dx, dy = event.x_root - start_x, event.y_root - start_y
        if not self.dragged and abs(dx) + abs(dy) < 6:
            return
        self.dragged = True
        self._hide_bubble()
        left, top, right, bottom = _work_area(self.root, event.x_root, event.y_root)
        x = max(left, min(right - self.WIDTH, window_x + dx))
        y = max(top, min(bottom - self.HEIGHT, window_y + dy))
        _place(self.root, x, y)

    def _release(self, _event) -> None:
        self.drag = None
        if self.dragged:
            from .settings import write_json
            try:
                write_json(self.home / "pet-position.json", {"x": self.root.winfo_x(), "y": self.root.winfo_y()})
            except OSError:
                pass
            return
        self.tap = monotonic()
        if self.bubble is not None:
            self._hide_bubble()
        elif self.desktop is not None and self.desktop.retry_observation:
            self.desktop.observe_now(retry=True)
        else:
            self._show_bubble()

    def _menu_at(self, event) -> None:
        self.menu.entryconfigure(2, label="结束专注" if self._focus_until > time.time() else "专注 25 分钟")
        if self.desktop is not None:
            self.desktop.prepare_menu()
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _dismiss_unattended_status(self, now: float) -> None:
        if self.bubble is None or now < self.dismiss_status_at:
            return
        if _pointer_over(self.bubble) or self.root.grab_current() is not None:
            self.dismiss_status_at = now + 4
        else:
            self._hide_bubble()

    def _show_bubble(self) -> None:
        self.dismiss_status_at = monotonic() + 18
        if self.desktop is not None:
            self.desktop.cancel()
        if self.bubble is None:
            bubble = tk.Toplevel(self.root, bg=_PANEL, highlightthickness=0, borderwidth=0)
            bubble.withdraw()
            bubble.overrideredirect(True)
            bubble.attributes("-topmost", True)
            if sys.platform == "win32":
                bubble.attributes("-toolwindow", True)
                try:
                    _avoid_activation(bubble)
                except Exception:
                    # Keep controls usable if native styling is unavailable.
                    pass
            bubble.bind("<Escape>", lambda _event: self._hide_bubble())
            self.bubble = bubble

            body = tk.Frame(bubble, bg=_PANEL, padx=11, pady=7)
            body.pack(fill="both", expand=True)
            heading = tk.Frame(body, bg=_PANEL)
            heading.pack(fill="x", pady=(0, 9))
            self.title = tk.Label(heading, bg=_PANEL, fg=_TEXT, font=(_FONT, 12, "bold"),
                                  anchor="w")
            self.title.pack(side="left", expand=True, fill="x")
            tk.Button(heading, text="×", command=self._hide_bubble, bg=_PANEL, fg=_MUTED,
                      activebackground=_PANEL_EDGE, activeforeground=_TEXT, relief="flat",
                      borderwidth=0, padx=6, cursor="hand2", font=(_FONT, 12)).pack(side="right")
            self.state_label = tk.Label(body, bg=_PANEL, fg=_TEXT, font=(_FONT, 10, "bold"),
                                        anchor="w")
            self.state_label.pack(anchor="w")
            self.detail_label = tk.Label(body, bg=_PANEL, fg=_TEXT, font=(_FONT, 10), anchor="w",
                                         justify="left", wraplength=274)
            self.detail_label.pack(anchor="w", pady=(5, 9))
            if self.desktop is not None:
                self.interaction_label = tk.Label(body, bg=_PANEL, fg=_MUTED, font=(_FONT, 9),
                                                  anchor="w", justify="left", wraplength=258)
                self.interaction_label.pack(anchor="w", pady=(0, 5))
            footer = tk.Frame(body, bg=_PANEL)
            footer.pack(fill="x")
            self.time_label = tk.Label(footer, bg=_PANEL, fg=_MUTED, font=(_FONT, 8), anchor="w")
            self.time_label.pack(side="left", expand=True, fill="x")
            tk.Button(footer, text="手记", command=self._open_panel, bg=_PANEL_EDGE, fg=_TEXT,
                      activebackground=_PANEL_EDGE, activeforeground=_TEXT, relief="flat", borderwidth=0,
                      font=(_FONT, 9), padx=8, pady=3, cursor="hand2").pack(side="right", padx=(6, 0))
            self.link_button = tk.Button(footer, text="打开作品 ↗", command=self._open_link,
                                         bg=_PANEL_EDGE, fg=_TEXT, activebackground=_PANEL_EDGE,
                                         activeforeground=_TEXT, relief="flat", borderwidth=0,
                                         font=(_FONT, 9), padx=8, pady=3, cursor="hand2")
            self.qq_button = tk.Button(footer, text="扫码登录", command=self._open_qq_login,
                                       bg=_PANEL_EDGE, fg=_TEXT, activebackground=_PANEL_EDGE,
                                       activeforeground=_TEXT, relief="flat", borderwidth=0,
                                       font=(_FONT, 9), padx=8, pady=3, cursor="hand2")
        self._update_bubble()

    def _update_bubble(self) -> None:
        if self.bubble is None:
            return
        self.title.configure(text=self.status.name, fg=_PETS[self.status.pet][1])
        self.state_label.configure(text=self.status.caption, fg=self.status.color)
        self.detail_label.configure(text=self._launch_error or self.status.detail)
        if self.desktop is not None:
            self.interaction_label.configure(text=self.desktop.status_line())
        self.time_label.configure(text=f"更新于 {self.status.updated}" if self.status.updated else "")
        if self.status.url:
            self.link_button.pack(side="right")
        else:
            self.link_button.pack_forget()
        if self.status.activity == "offline" and self.status.qq_link in {"scan", "manual"}:
            self.qq_button.configure(text="恢复登录" if self.status.qq_link == "manual" else "扫码登录")
            self.qq_button.pack(side="right")
        else:
            self.qq_button.pack_forget()
        self.bubble.update_idletasks()
        inset = BUBBLE_INSET if sys.platform == "win32" else 0
        content_width = 312 - 2 * inset
        content_height = self.bubble.winfo_reqheight()
        width, height = content_width + 2 * inset, content_height + 2 * inset
        pet_x, pet_y = self.root.winfo_x(), self.root.winfo_y()
        left, top, right, bottom = _work_area(self.root, pet_x + self.WIDTH // 2, pet_y + 2)
        x = max(left + 6, min(right - width - 6, pet_x + self.WIDTH // 2 - width // 2))
        y = pet_y - height - 8
        if y < top + 6:
            y = min(pet_y + self.HEIGHT + 8, bottom - height - 6)
        _show_bubble_at(self.bubble, content_width, content_height, x, y)

    def _open_link(self) -> None:
        if self.status.url:
            webbrowser.open_new_tab(self.status.url)

    def _hide_bubble(self) -> None:
        self._launch_error = ""
        if self.bubble is not None:
            self.bubble.destroy()
            self.bubble = None

    def _dismiss_bubbles(self) -> None:
        self._hide_bubble()
        if self.desktop is not None:
            self.desktop.retry_observation = False
            self.desktop.cancel()


class _DesktopOverlay:
    """Bridge a single background observation job to Tk's UI thread."""

    glancing = False
    _reading_badge = False
    _lively = False
    job: tuple[str, int, Future] | None = None
    expires_at = 0.0
    glance_ends = 0.0
    pending_reaction: tuple[DesktopNudge, float] | None = None
    after_peek: tuple[float, Reaction] | None = None
    in_focus = False
    source_page = b""
    keep_on_switch = False
    _switch_seen = False
    _tick_failed = False

    def __init__(self, pet: PetOverlay, host: str) -> None:
        from .continuity import CompanionJournal
        from .desktop_interaction import DesktopInteraction

        self.pet, self.root = pet, pet.root
        self.host = host
        self.journal = CompanionJournal(pet.home)
        self.controller = DesktopInteraction(pet.home, host, identity=self.journal.identity, wait_for_display=True)
        self.replies = 0
        self.check_page_at = 0.0
        self.max_expiry = 0.0
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pet-desktop")
        self.job = None
        self.intent: tuple[DesktopNudge, float] | None = None
        self.epoch = 0
        now = monotonic()
        self.next_check = now + 2
        self.next_notice = now
        self.next_idle_thought = now + uniform(145, 230)
        self.last_idle_thought = ""
        self._last_sticker = ""
        self.last_local_event: dict[str, float] = {}
        self.journal_writes = deque(maxlen=16)
        self.manual_at: float | None = None
        self.manual_target: WindowTarget | None = None
        self.menu_target: WindowTarget | None = None
        self.retry_observation = False
        self.manual_retry = False
        self.thought: tk.Toplevel | None = None
        self.expires_at = 0.0
        self.manager: tk.Toplevel | None = None
        self.manager_list: tk.Listbox | None = None
        self.manager_apps: list[str] = []
        self.manager_note: ttk.Label | None = None
        self.manager_mode: tk.StringVar | None = None
        self.manager_save: ttk.Button | None = None
        self.closed = False

        self.rate = tk.StringVar(master=self.root)
        self.enabled = tk.BooleanVar(master=self.root)
        self.auto_launch = tk.BooleanVar(master=self.root)
        self.window_api = tk.BooleanVar(master=self.root)
        self.model_name = "DeepSeek" if self.host == "deepseekharness" else "OpenAI"
        menu = tk.Menu(pet.menu, tearoff=False, font=(_FONT, 10), postcommand=self._read_switches)
        menu.add_command(label="观察当前窗口", command=self.observe_now)
        menu.add_checkbutton(label="主动观察当前窗口", variable=self.enabled,
                             command=lambda: self._toggle("enabled", self.enabled.get()))
        rate_menu = tk.Menu(menu, tearoff=False, font=(_FONT, 10))
        for key, label in RHYTHM_NAMES.items():
            rate_menu.add_radiobutton(label=label, value=key, variable=self.rate, command=self._set_rate)
        menu.add_cascade(label="互动频率", menu=rate_menu)
        menu.add_checkbutton(label="用云端模型写气泡", variable=self.window_api, command=self._toggle_window_api)
        self.model_item = menu.index("end")
        menu.add_command(label="本次运行不看这个窗口", command=self._ignore_window)
        self.ignore_item = menu.index("end")
        menu.add_command(label="恢复已忽略的窗口", command=lambda: self._ignore_window(restore=True))
        self.restore_item = menu.index("end")
        self.menu = menu
        menu.add_separator()
        menu.add_checkbutton(label="自动打开允许的软件", variable=self.auto_launch,
                             command=lambda: self._toggle("auto_launch", self.auto_launch.get()))
        menu.add_separator()
        menu.add_command(label="管理允许的软件", command=self._open_manager)
        pet.menu.add_cascade(label="桌面互动", menu=menu)
        self._read_switches()
        self.root.bind("<Destroy>", self._destroy, add="+")
        self.root.after(200, self._tick)

    @property
    def visible(self) -> bool:
        return self.thought is not None

    @property
    def scanning(self) -> bool:
        return self._reading_badge or (self.job is not None and self.job[:2] == ("manual", self.epoch))

    def _sync_reading(self) -> None:
        # Only a worker with real material to interpret may light the reading
        # indicator. A timer tick, unchanged pixels or an idle job cannot do so.
        active = (self.job is not None and self.job[:2] == ("observe", self.epoch)
                  and self.controller.reading.is_set() and not self.glancing
                  and self.enabled.get() and self.pet.status.activity != "focus")
        if active != self._reading_badge:
            self._reading_badge = active
            self.pet._draw_status()
            if active:
                desktop_dialogue.event("reading")

    def _read_switches(self) -> None:
        settings = self.controller.settings()
        self.enabled.set(settings["enabled"])
        self.auto_launch.set(settings["auto_launch"])
        self.rate.set(settings["interaction_rate"])
        self._lively = settings["interaction_rate"] == "lively"
        selected = self.controller.window_api(settings)
        self.window_api.set(selected)
        reader = self.controller.host_reader
        suffix = "" if reader.configured() else "（未配置）"
        if selected and not suffix and not reader.available():
            suffix = "（暂用本机）"
        self.menu.entryconfigure(self.model_item, label=f"用 {self.model_name} 写气泡{suffix}")
        can_ignore = self.menu_target is not None and not self.controller.ignored(self.menu_target)
        self.menu.entryconfigure(self.ignore_item, state="normal" if can_ignore else "disabled")
        self.menu.entryconfigure(self.restore_item, state="normal" if self.controller.has_ignored else "disabled")

    def status_line(self) -> str:
        if not self.enabled.get() or self.pet.status.activity == "focus":
            return "主动观察已暂停"
        mode = f"互动 · {RHYTHM_NAMES[self.rate.get()]}"
        reason = self.controller.observation_status
        return mode + " · " + reason if isinstance(reason, str) and reason else mode

    def _set_rate(self) -> None:
        self.cancel()
        try:
            self.controller.configure(interaction_rate=self.rate.get())
        except OSError:
            self._show_thought("设置没存上，再试一次吧。")
        self._read_switches()

    def _toggle_window_api(self) -> None:
        from tkinter import messagebox

        enabled = self.window_api.get()
        if enabled:
            self.cancel()
            if not self.controller.host_reader.configured():
                self._read_switches()
                self._show_thought(f"还没配置 {self.model_name} 密钥，暂时用本机观察。")
                return
            if not messagebox.askyesno(
                "启用云端互动气泡",
                f"主动观察和手动观察时，会将当前窗口的可见正文发给 {self.model_name} 生成和复核气泡，"
                "包括聊天消息原文。服务商按 API 用量计费。窗口标题和截图不发送。\n\n"
                "随时可以在本菜单关闭。确认启用吗？",
                icon="warning", default="no", parent=self.root,
            ):
                self._read_switches()
                return
        self._toggle("window_api", enabled)

    def _ignore_window(self, *, restore: bool = False) -> None:
        target = self.menu_target
        self.cancel()
        if restore or target is not None:
            self.controller.ignore(None if restore else target)
            self._show_thought("好，可以继续看了。" if restore else "这次运行期间，我会跳过这个窗口。")

    def _toggle(self, key: str, enabled: bool) -> None:
        self.cancel()
        try:
            self.controller.configure(**{key: enabled})
        except OSError:
            self._show_thought("设置没存上，再试一次吧。")
        self._read_switches()

    def cancel(self) -> None:
        scanning = self.scanning
        self._reading_badge = False
        self.epoch += 1
        self.controller.interrupt()
        self._clear_glance()
        self.intent = None
        self.manual_at = None
        self.manual_target = None
        self.manual_retry = False
        if self.job is not None and self.job[0] != "journal-write":
            self.job[2].cancel()
        self._hide_thought()
        if scanning:
            self.pet._draw_status()

    def prepare_menu(self) -> None:
        self.menu_target = desktop_screensense.foreground_target()
        self.cancel()

    def observe_now(self, *, retry: bool = False) -> None:
        target = desktop_screensense.foreground_target() if retry else self.menu_target
        self.cancel()
        self.pet._hide_bubble()
        self.manual_target, self.menu_target = target, None
        self.retry_observation = False
        self.manual_retry = retry
        # Let the native menu finish closing before starting the observation.
        self.manual_at = monotonic() + (0.15 if retry else 0.45)

    def _submit(self, kind: str, action, *args, **kwargs) -> None:
        self.job = kind, self.epoch, self.pool.submit(action, *args, **kwargs)
        if kind == "manual":
            self.pet._draw_status()

    def _ready(self) -> bool:
        return (self.manager is None and self.pet.bubble is None and self.pet.drag is None
                and not self.pet.manual_travel and self.root.grab_current() is None)

    def _local_event(self, kind: str, text: str, *, mood: str = "", cooldown: float) -> None:
        now = monotonic()
        if now - self.last_local_event.get(kind, -math.inf) < cooldown:
            return
        self.last_local_event[kind] = now
        self.journal_writes.append((self.journal.record, ("desktop", kind, text), {"mood": mood}))

    def record_rice(self) -> None:
        self._local_event("rice", "刚刚在桌面吃了口白饭。", mood="happy", cooldown=150)

    def _finish_launch(self, nudge: DesktopNudge) -> str:
        result = self.controller.finish(nudge)
        if result.startswith("我打开") and result.endswith("啦。"):
            app = {"calculator": "计算器", "notepad": "记事本", "paint": "画图"}.get(nudge.app_id)
            self.journal.record("desktop", "app_opened",
                                f"我在桌面打开了{app}。" if app else "我刚才打开了一个允许使用的软件。")
        return result

    def _idle_thought_ready(self, now: float) -> bool:
        return (self.enabled.get() and now >= self.next_idle_thought and not self.pet.hovered
                and self.pet.idle_motion is None
                and self.pet.status.activity in {"idle", "offline", "waiting_configuration", "stopped"})

    def _read_notice(self, suggest_idle: bool) -> tuple[dict | None, dict | None]:
        event = self.journal.next_bubble()
        return event, self.journal.identity() if suggest_idle and event is None and desktop_screensense.user_present() else None

    def _present_notice(self, event: dict | None, identity: dict | None, now: float) -> None:
        if not self._ready() or self.visible:
            return
        if event is not None:
            if self._show_thought(event["text"], url=_thought_link(event.get("url")), mood=event.get("mood", "")):
                self.journal_writes.append((self.journal.mark_bubble, (event["id"],), {}))
                self.next_idle_thought = max(self.next_idle_thought, now + 45)
        elif (identity is not None and self._idle_thought_ready(now)
              and desktop_screensense.foreground_target() is None):
            text, mood = _idle_thought(self.pet.status.pet, identity, self.last_idle_thought)
            self.next_idle_thought = now + uniform(290, 475)
            if self._show_thought(text, mood=mood):
                self.last_idle_thought = text
                self._local_event("mood", text, mood=mood, cooldown=0)

    def _perform(self, reaction: Reaction) -> None:
        from .desktop_reactions import pose_for

        if pose := pose_for(reaction, self.pet.animations):
            self.pet.idle_motion = None
            self.pet.next_idle_motion = monotonic() + uniform(9, 16)
            self.pet._preview_animation(pose)

    def _can_present(self, nudge: DesktopNudge, now: float) -> bool:
        if (self.pet.status.activity == "focus" or not self.enabled.get() or self.visible
                or now - nudge.created_at > 5):
            return False
        if nudge.hosted and not self.controller.window_api():
            return False
        target = desktop_screensense.foreground_target()
        if not desktop_screensense.user_present() or (target and self.controller.ignored(target)):
            return False
        return bool(target and page_id(target) == nudge.page) or bool(
            nudge.keep_on_switch and not nudge.app_id and self.controller.can_display_on(target))

    def _queue_reaction(self, nudge: DesktopNudge, now: float) -> None:
        # Reading in the worker may finish without a remark. Announce a peek
        # only when there is a checked bubble ready to accompany the gesture.
        if (not nudge.reaction or not nudge.reaction.text.strip() or nudge.reaction.emote_only
                or not self._can_present(nudge, now)):
            return
        # A changing page may still revoke a pending thought. Finish the worker
        # check before the user sees any promise of a bubble.
        self.pending_reaction = nudge, now + 0.2
        if nudge.impression:
            self._submit("confirm", self.controller.confirm, nudge)

    def _clear_glance(self) -> None:
        self.pending_reaction = None
        self.after_peek = None
        if self.glancing:
            self.glancing = False
            self.pet._draw_status()

    def _show_reaction(self, nudge: DesktopNudge, now: float) -> None:
        if not self._can_present(nudge, now):
            return
        reaction = nudge.reaction
        sticker = not self.replies or random() < RHYTHMS[nudge.rate].expressions
        if self._show_thought(reaction.text, mood=reaction.mood if sticker else "", reaction=reaction):
            if self.visible:
                self.glancing = True
                self.glance_ends = max(self.expires_at, now + 4.5) if nudge.rate == "lively" else now + 4.5
                self.pet._draw_status()
                desktop_dialogue.event("shown_badge", int(nudge.rate == "lively"))
                desktop_dialogue.event("peek", int(nudge.semantic))
                if (nudge.remember_caption and nudge.text == reaction.text and not reaction.emote_only
                        and self.thought.winfo_viewable()):
                    self._local_event(WINDOW_ASIDE, reaction.text, cooldown=0)
                if not self.pet.hovered:
                    self.pet._preview_animation("native-peek" if "native-peek" in self.pet.animations else "review")
                    self.after_peek = now + 1.35, reaction
            if self.visible:
                desktop_dialogue.event("displayed", int(nudge.semantic), len(reaction.text), int(sticker))
                if nudge.hosted:
                    desktop_dialogue.event("api_displayed", len(reaction.text))
            self.controller.presented(nudge)
            self.replies += 1
            self.source_page = nudge.page
            self.keep_on_switch = nudge.keep_on_switch and not nudge.app_id
            if self.keep_on_switch:
                current = desktop_screensense.foreground_target()
                if not current or page_id(current) != nudge.page:
                    self._switch_seen = True
                    desktop_dialogue.event("switched_before")
            self.check_page_at = now + 0.45
            self.next_idle_thought = now + uniform(260, 425)
            if not self.after_peek:
                self._perform(reaction)

    def _answer(self, reaction: Reaction) -> None:
        if not self.visible or not reaction.answer or self.pet.status.activity == "focus":
            return
        self.cancel()
        gesture = {"庆祝一下": "dance", "分你一口": "eat", "击个掌": "happy", "给我加油": "jump"}.get(
            reaction.button, "")
        response = Reaction(reaction.answer, reaction.answer_mood, gesture)
        if self._show_thought(response.text, mood=response.mood):
            self._perform(response)

    def _guard_thought(self, now: float) -> None:
        if self.after_peek and now >= self.after_peek[0]:
            _, expression = self.after_peek
            self.after_peek = None
            if not self.pet.hovered and now < self.glance_ends:
                self._perform(expression)
        if self.glancing and now >= self.glance_ends:
            self._clear_glance()
        if self.source_page and now >= self.check_page_at:
            self.check_page_at = now + 0.45
            current = desktop_screensense.foreground_target()
            switched = not current or page_id(current) != self.source_page
            if ((switched and (not self.keep_on_switch or not self.controller.can_display_on(current)))
                    or self.pet.status.activity == "focus" or not desktop_screensense.user_present()):
                self.cancel()
                return
            if switched and not self._switch_seen:
                self._switch_seen = True
                desktop_dialogue.event("switched_visible")
        if now >= self.expires_at:
            if self.source_page and now < self.max_expiry and _pointer_over(self.thought):
                self.expires_at = now + 1
            elif self.source_page:
                # A natural expiry is not a user cancellation. In particular a
                # finished export should not pay a second foreground dwell.
                self._clear_glance()
                self._hide_thought()
                self.next_check = now
            else:
                self.cancel()

    def _tick(self) -> None:
        if self.closed:
            return
        try:
            self._step(monotonic())
            self._sync_reading()
            self._tick_failed = False
        except Exception as exc:
            # Never let an expired Tk handle or an observation failure stop the loop.
            if not self._tick_failed:
                _log.warning("桌面互动稍后重试 (%s)", type(exc).__name__)
            self._tick_failed = True
        finally:
            if not self.closed:
                try:
                    self.root.after(800 if self._tick_failed else 200, self._tick)
                except tk.TclError:
                    pass

    def _step(self, now: float) -> None:
        if self.pet.status.activity == "focus":
            if not self.in_focus:
                self.in_focus = True
                self.controller.interrupt()
                self.next_release = now + 3
                if self.source_page or self.intent is not None or self.pending_reaction:
                    self.cancel()
            if self.job is None and self.manual_at is None and now >= self.next_release:
                self.next_release = now + 60
                self._submit("idle-reader", self.controller.reader.release_idle, after=0)
        else:
            self.in_focus = False
        if self.pending_reaction is not None:
            nudge, due = self.pending_reaction
            if not self._ready() or not self._can_present(nudge, now):
                desktop_dialogue.event("timeout" if now - nudge.created_at > 5 else "hidden")
                self._clear_glance()
            elif now >= due:
                if nudge.impression:
                    if self.job is None or not self.job[2].done():
                        return
                    kind, epoch, future = self.job
                    self.job = None
                    if (kind != "confirm" or epoch != self.epoch or future.cancelled()
                            or future.exception() is not None or not future.result()):
                        desktop_dialogue.event("cancelled")
                        self._clear_glance()
                        self.next_check = now
                        return
                self.pending_reaction = None
                try:
                    self._show_reaction(nudge, now)
                finally:
                    if not self.visible:
                        self._clear_glance()
            return
        if self.job is not None and self.job[2].done():
            kind, epoch, future = self.job
            self.job = None
            if epoch == self.epoch and not future.cancelled():
                if kind == "manual":
                    self.pet._draw_status()
                self._complete(kind, future, now)
                if self.pending_reaction is not None:
                    return
        if self.visible:
            self._guard_thought(now)
        if self.job is None and self.intent is not None and now >= self.intent[1]:
            nudge, _ = self.intent
            self.intent = None
            if self._ready():
                self._submit("finish", self._finish_launch, nudge)
            else:
                self._hide_thought()
        if self.job is None and self.intent is None and self.journal_writes:
            action, args, kwargs = self.journal_writes.popleft()
            self._submit("journal-write", action, *args, **kwargs)
        if self.job is None and self.intent is None and not self.visible:
            if self.manager is not None and self.manager_save is not None and self.manager_save.instate(["disabled"]):
                self._submit("catalog", self.controller.app_catalog)
            elif self._ready():
                if self.manual_at is not None and now >= self.manual_at:
                    self.manual_at = None
                    if self.manual_target is None:
                        self.manual_target = desktop_screensense.foreground_target()
                    if self.manual_target is not None:
                        self._submit("manual", self.controller.observe, force=True, target=self.manual_target)
                    else:
                        self._offer_observation_retry()
                elif self.pet.status.activity == "focus":
                    self.next_idle_thought = now + 45
                elif self.manual_at is None and now >= self.next_check:
                    self.next_check = now + (uniform(.8, 1.3) if self._lively else uniform(1.5, 2.5))
                    self._submit("observe", self.controller.observe)
                elif self.manual_at is None and now >= self.next_notice:
                    self.next_notice = now + 1.5
                    self._submit("journal", self._read_notice, self._idle_thought_ready(now))

    def _offer_observation_retry(self, text: str = "") -> None:
        if self.manual_retry:
            self.manual_retry = False
            self.retry_observation = False
            self._show_thought("这次也没连上前台窗口，我先收起来啦。")
            return
        self.retry_observation = True
        self._show_thought(text or "切回想让我看的窗口，再点我一下。我会接着看。")

    def _complete(self, kind: str, future: Future, now: float) -> None:
        try:
            result = future.result()
        except Exception:
            # Capture errors can contain text or paths from the observed window.
            result = None
        if kind == "observe" and self.pet.status.activity == "focus":
            return
        if kind == "manual":
            target, self.manual_target = self.manual_target, None
            if target is None or not desktop_screensense.target_is_current(target):
                result = None
        elif kind == "observe":
            self.next_check = max(self.next_check, now + (.7 if self._lively else 1.45))
            if (result is not None and result.source_window
                    and not desktop_screensense.window_is_current(result.source_window)
                    and not (getattr(result, "keep_on_switch", False) is True
                             and isinstance(result.reaction, Reaction) and not result.app_id)):
                result = None
        if kind == "catalog":
            self._populate_manager(result)
        elif kind == "journal":
            if result is not None:
                event, identity = result
                self._present_notice(event, identity, now)
        elif kind in {"journal-write", "idle-reader", "confirm"}:
            return
        elif kind == "finish":
            if result:
                self._show_thought(result)
            else:
                self._hide_thought()
        elif kind == "manual" and self._ready() and (result is None or result.retryable is True):
            self._offer_observation_retry(result.text if result else "")
        elif kind == "observe" and result is not None and isinstance(result.reaction, Reaction):
            if self._ready():
                self._queue_reaction(result, now)
        elif self._ready() and result is not None:
            wants_launch = kind == "observe" and bool(result.app_id)
            shown = self._show_thought(result.text, cancellable=wants_launch)
            if wants_launch and shown:
                self.intent = (result, now + 2.2)
        if kind == "manual":
            self.manual_retry = False

    def _show_thought(self, text: str, *, cancellable: bool = False, url: str = "", mood: str = "",
                      reaction: Reaction | None = None) -> bool:
        self._hide_thought()
        text = _text(text, 115)
        url = _thought_link(url)
        if not text:
            return False
        self.pet._finish_travel(monotonic())
        popup = tk.Toplevel(self.root, bg=_PANEL, highlightthickness=0, borderwidth=0)
        popup.withdraw()
        popup.title("桌宠 · 主动互动" if reaction else "桌宠 · 气泡")
        popup.overrideredirect(True)
        popup.attributes("-toolwindow", True)
        popup.attributes("-topmost", True)
        popup.bind("<Button-1>", lambda _event: self.cancel())
        if mood:
            self._add_thought_sticker(popup, mood)
        from tkinter.font import Font

        font = Font(root=popup, family=_FONT, size=10)
        label = tk.Label(popup, text=_bubble_text(text, font.measure), bg=_PANEL, fg=_TEXT, font=font,
                         padx=10, pady=6, justify="center" if len(text) < 40 else "left")
        label.font = font
        label.pack()
        if url:
            button = tk.Button(popup, text="打开 B 站作品 ↗", command=lambda: self._open_thought_link(url),
                               bg=_PANEL_EDGE, fg=_TEXT, activebackground=_PANEL_EDGE, activeforeground=_TEXT,
                               relief="flat", borderwidth=0, padx=8, pady=3, font=(_FONT, 9), cursor="hand2")
            button.pack(pady=(0, 8))
            # Tk's toplevel binding also receives child clicks. Keep this one for the button.
            button.bindtags(tuple(tag for tag in button.bindtags() if tag != str(popup)))
        if reaction and reaction.button and reaction.answer:
            button = tk.Button(popup, text=reaction.button, command=lambda: self._answer(reaction),
                               bg=_PANEL_EDGE, fg=_TEXT, activebackground=_PANEL_EDGE, activeforeground=_TEXT,
                               relief="flat", borderwidth=0, padx=12, pady=3, font=(_FONT, 9), cursor="hand2")
            button.pack(pady=(1, 7))
            button.bindtags(tuple(tag for tag in button.bindtags() if tag != str(popup)))
        if cancellable:
            tk.Label(popup, text="点气泡可取消", bg=_PANEL, fg=_MUTED, font=(_FONT, 8), pady=3).pack()
        try:
            _avoid_activation(popup)
        except Exception:
            popup.destroy()
            return False
        content_width, content_height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        width, height = content_width + 2 * BUBBLE_INSET, content_height + 2 * BUBBLE_INSET
        pet_x, pet_y = self.root.winfo_x(), self.root.winfo_y()
        center_x = pet_x + self.pet.WIDTH // 2
        left, top, right, bottom = _work_area(self.root, center_x, pet_y)
        x = max(left + 4, min(right - width - 4, center_x - width // 2))
        y = pet_y + 5 - height
        if y < top + 4:
            y = max(top + 4, min(bottom - height - 4, pet_y + self.pet.HEIGHT + 4))
        _show_bubble_at(popup, content_width, content_height, x, y)
        self.thought = popup
        duration = 10 if url else 8 if cancellable else 6
        if reaction:
            if self.rate.get() == "lively":
                duration = max(14 if reaction.button else 11, min(17, len(text) / 4 + 5))
            else:
                duration = max(10 if reaction.button else 7, min(14, len(text) / 4 + 3))
        self.expires_at = monotonic() + duration
        self.max_expiry = self.expires_at + 14
        return True

    def _add_thought_sticker(self, popup: tk.Toplevel, mood: str) -> None:
        from PIL import ImageSequence
        from .stickers import choose_sticker

        selected = choose_sticker(self.host, mood, previous=self._last_sticker, animated=True)
        if not selected:
            return
        image_id, data = selected
        frames = []
        try:
            with self.pet.image_module.open(BytesIO(data)) as sticker:
                if sticker.width > 384 or sticker.height > 384 or getattr(sticker, "n_frames", 1) > 60:
                    return
                for source in ImageSequence.Iterator(sticker):
                    frame = source.convert("RGBA")
                    frame.thumbnail((118, 118), self.pet.image_module.Resampling.LANCZOS)
                    photo = self.pet.photo_module.PhotoImage(frame, master=popup)
                    delay = max(40, min(500, source.info.get("duration", 100)))
                    frames.append((photo, delay))
        except (OSError, ValueError):
            return
        self._last_sticker = image_id
        label = tk.Label(popup, image=frames[0][0], bg=_PANEL, borderwidth=0)
        label.frames = frames
        label.pack(padx=7, pady=(4, 0))
        if len(frames) > 1:
            token = None

            def animate(index: int) -> None:
                nonlocal token
                photo, delay = frames[index]
                label.configure(image=photo)
                token = label.after(delay, animate, (index + 1) % len(frames))

            def cancel_frame(_event) -> None:
                if token:
                    label.after_cancel(token)

            label.bind("<Destroy>", cancel_frame)
            animate(0)

    def _open_thought_link(self, url: str) -> None:
        if url := _thought_link(url):
            self.cancel()
            webbrowser.open_new_tab(url)

    def _hide_thought(self) -> None:
        self.source_page = b""
        self.keep_on_switch = self._switch_seen = False
        if self.thought is not None:
            old, self.thought = self.thought, None
            old.destroy()

    def _open_manager(self) -> None:
        if self.manager is not None:
            self.manager.lift()
            return
        self.cancel()
        settings = self.controller.settings()
        dialog = tk.Toplevel(self.root)
        dialog.title("允许桌宠打开的软件")
        dialog.geometry("390x415")
        dialog.minsize(360, 320)
        dialog.protocol("WM_DELETE_WINDOW", self._close_manager)
        dialog.bind("<Escape>", lambda _event: self._close_manager())
        body = ttk.Frame(dialog, padding=15)
        body.pack(fill="both", expand=True)
        self.manager_mode = tk.StringVar(master=dialog, value=settings["launch_mode"])
        for label, mode in (
            ("仅计算器（默认）", "calculator"), ("仅下列勾选的软件", "allowlist"), ("所有检测到的桌面软件", "all"),
        ):
            ttk.Radiobutton(body, text=label, variable=self.manager_mode, value=mode).pack(anchor="w", pady=3)
        self.manager_note = ttk.Label(body, text="正在查找本机软件…")
        self.manager_note.pack(anchor="w", pady=(10, 4))
        rows = ttk.Frame(body)
        rows.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(rows, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.manager_list = tk.Listbox(rows, selectmode="multiple", exportselection=False,
                                      font=(_FONT, 10), yscrollcommand=scroll.set)
        self.manager_list.pack(side="left", fill="both", expand=True)
        self.manager_list.bind("<<ListboxSelect>>", lambda _event: self.manager_mode.set("allowlist"))
        scroll.configure(command=self.manager_list.yview)
        self.manager_save = ttk.Button(body, text="保存", command=self._save_manager, state="disabled")
        self.manager_save.pack(anchor="e", pady=(12, 0))
        self.manager = dialog

    def _populate_manager(self, apps: dict[str, str] | None) -> None:
        if self.manager is None:
            return
        allowed = set(self.controller.settings()["allowed_apps"])
        entries = sorted((apps or {}).items(), key=lambda entry: (entry[1].casefold(), entry[0]))
        self.manager_apps = [app_id for app_id, _ in entries]
        for index, (app_id, name) in enumerate(entries):
            self.manager_list.insert("end", name)
            if app_id in allowed:
                self.manager_list.selection_set(index)
        self.manager_note.configure(text="点击软件名称可多选" if entries else "暂时没找到可选的软件")
        self.manager_save.state(["!disabled"])

    def _save_manager(self) -> None:
        selected = [self.manager_apps[int(index)] for index in self.manager_list.curselection()]
        try:
            self.controller.configure(launch_mode=self.manager_mode.get(), allowed_apps=selected)
        except OSError:
            self.manager_note.configure(text="设置没存上，请再试一次")
            return
        self._close_manager()

    def _close_manager(self) -> None:
        if self.manager is not None:
            self.manager.destroy()
            self.manager = None
            self.cancel()

    def _destroy(self, event) -> None:
        if event.widget is self.root:
            self.closed = True
            self.intent = None
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.controller.close()


def run(home: Path, host: str | None = None) -> None:
    """Show a floating local companion until the overlay is closed."""
    from PIL import Image, ImageTk

    if tk is None:
        raise RuntimeError("本机缺少 Tk 桌面组件，无界面服务器请用 run。")
    root = tk.Tk()
    PetOverlay(root, Path(home), Image, ImageTk, desktop_host=host)
    root.mainloop()
