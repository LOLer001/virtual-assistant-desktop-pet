"""Desktop overlay for the assistant's local status feed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
import json
import math
import os
import sys
import tkinter as tk
import webbrowser


_ASSETS = Path(__file__).with_name("assets")
_CLEAR = "#ff01fd"
_PANEL = "#182132"
_PANEL_EDGE = "#374459"
_TEXT = "#f4f7fb"
_MUTED = "#bac7d9"
_FONT = "Microsoft YaHei UI" if sys.platform == "win32" else "TkDefaultFont"

_PETS = {
    "bailong": ("白龙娘", "#b0d7ff"),
    "dafeiyu": ("大肥鱼", "#ffcb92"),
}

_ACTIVITY = {
    "idle": ("待机", "#a7e8cd"),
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
    return Status(
        pet, name, activity, caption,
        detail,
        _link(state.get("url")),
        _time_label(state.get("updated_at")),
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


class PetOverlay:
    WIDTH = 208
    HEIGHT = 226
    ART = 172

    def __init__(self, root: tk.Tk, home: Path, image_module, photo_module) -> None:
        self.root = root
        self.home = home
        self.image_module = image_module
        self.photo_module = photo_module
        self.status = read_status(home)
        self.portrait = None
        self.photo = None
        self.bubble: tk.Toplevel | None = None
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
        root.bind("<Escape>", lambda _event: self._hide_bubble())
        root.bind("<Alt-F4>", lambda _event: root.destroy())

        self.menu = tk.Menu(root, tearoff=False, bg=_PANEL, fg=_TEXT,
                            activebackground=_PANEL_EDGE, activeforeground=_TEXT, font=(_FONT, 10))
        self.menu.add_command(label="查看当前活动", command=self._show_bubble)
        self.menu.add_separator()
        self.menu.add_command(label="关闭桌宠", command=root.destroy)
        self._load_portrait()
        self._draw_status()
        root.update_idletasks()
        _, _, right, bottom = _work_area(root, 0, 0)
        _place(root, right - self.WIDTH - 22, bottom - self.HEIGHT - 16)
        self._poll_status()
        self._animate()

    def _load_portrait(self) -> None:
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

    def _draw_status(self) -> None:
        caption = _text(self.status.caption, 14)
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

    def _poll_status(self) -> None:
        status = read_status(self.home)
        if status != self.status:
            previous = self.status
            self.status = status
            if self.status.pet != previous.pet or self.status.name != previous.name:
                self._load_portrait()
            self._draw_status()
            if self.bubble is not None:
                self._update_bubble()
        self.root.after(500, self._poll_status)

    def _animate(self) -> None:
        now = monotonic()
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

        if self.portrait is not None:
            method = self.image_module.Resampling.BICUBIC
            portrait = self.portrait
            if squash != 1:
                portrait = portrait.resize((portrait.width, round(portrait.height * squash)), method)
            if tilt:
                portrait = portrait.rotate(tilt, method, expand=True)
            # A chroma-key window requires exact transparent pixels. Partial
            # alpha on the sprite otherwise leaves a visible key-color edge.
            portrait = portrait.copy()
            portrait.putalpha(portrait.getchannel("A").point(lambda alpha: 255 if alpha >= 113 else 0))
            self.photo = self.photo_module.PhotoImage(portrait, master=self.root)
            self.canvas.itemconfigure(self.sprite, image=self.photo)
            self.canvas.coords(self.sprite, self.WIDTH / 2, 94 + bounce)

        self.canvas.coords(self.glyph, 164, 38 + math.sin(phase) * 2)
        self.root.after(100, self._animate)

    def _press(self, event) -> None:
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
            return
        self.tap = monotonic()
        if self.bubble is None:
            self._show_bubble()
        else:
            self._hide_bubble()

    def _menu_at(self, event) -> None:
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _show_bubble(self) -> None:
        if self.bubble is None:
            bubble = tk.Toplevel(self.root, bg=_PANEL, highlightbackground=_PANEL_EDGE,
                                 highlightthickness=1)
            bubble.withdraw()
            bubble.overrideredirect(True)
            bubble.attributes("-topmost", True)
            if sys.platform == "win32":
                bubble.attributes("-toolwindow", True)
            bubble.bind("<Escape>", lambda _event: self._hide_bubble())
            self.bubble = bubble

            body = tk.Frame(bubble, bg=_PANEL, padx=16, pady=13)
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
                                         justify="left", wraplength=276)
            self.detail_label.pack(anchor="w", pady=(5, 9))
            footer = tk.Frame(body, bg=_PANEL)
            footer.pack(fill="x")
            self.time_label = tk.Label(footer, bg=_PANEL, fg=_MUTED, font=(_FONT, 8), anchor="w")
            self.time_label.pack(side="left", expand=True, fill="x")
            self.link_button = tk.Button(footer, text="打开作品 ↗", command=self._open_link,
                                         bg=_PANEL_EDGE, fg=_TEXT, activebackground=_PANEL_EDGE,
                                         activeforeground=_TEXT, relief="flat", borderwidth=0,
                                         font=(_FONT, 9), padx=8, pady=3, cursor="hand2")
        self._update_bubble()

    def _update_bubble(self) -> None:
        if self.bubble is None:
            return
        self.title.configure(text=self.status.name, fg=_PETS[self.status.pet][1])
        self.state_label.configure(text=self.status.caption, fg=self.status.color)
        self.detail_label.configure(text=self.status.detail)
        self.time_label.configure(text=f"更新于 {self.status.updated}" if self.status.updated else "")
        if self.status.url:
            self.link_button.pack(side="right")
        else:
            self.link_button.pack_forget()
        self.bubble.update_idletasks()
        width = 312
        height = self.bubble.winfo_reqheight()
        pet_x, pet_y = self.root.winfo_x(), self.root.winfo_y()
        left, top, right, bottom = _work_area(self.root, pet_x + self.WIDTH // 2, pet_y + 2)
        x = max(left + 6, min(right - width - 6, pet_x + self.WIDTH // 2 - width // 2))
        y = pet_y - height - 8
        if y < top + 6:
            y = min(pet_y + self.HEIGHT + 8, bottom - height - 6)
        self.bubble.geometry(f"{width}x{height}")
        self.bubble.deiconify()
        self.bubble.update_idletasks()
        _place(self.bubble, x, y)
        self.bubble.lift()

    def _open_link(self) -> None:
        if self.status.url:
            webbrowser.open_new_tab(self.status.url)

    def _hide_bubble(self) -> None:
        if self.bubble is not None:
            self.bubble.destroy()
            self.bubble = None


def run(home: Path) -> None:
    """Show a floating local companion until the overlay is closed."""
    from PIL import Image, ImageTk

    root = tk.Tk()
    PetOverlay(root, Path(home), Image, ImageTk)
    root.mainloop()
