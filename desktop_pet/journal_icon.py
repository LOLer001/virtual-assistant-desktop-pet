"""DPI-specific journal icons for the web app and its own Edge window."""

from __future__ import annotations

import ctypes
from functools import lru_cache
from io import BytesIO
import os
import struct
import time

from PIL import Image, ImageDraw, ImageFilter

from .avatar import make_avatar
from .settings import PERSONAS


SIZES = (16, 20, 24, 28, 30, 32, 36, 40, 44, 48, 56, 60, 64, 72, 80, 96, 128, 192, 256)
# The browser page keeps its original full-body portrait. Only the window and
# taskbar get the high-resolution face crop, with more emphasis at tiny sizes.
_CROPS = {
    "dafeiyu": ((89, 53, 439, 403), (60, 24, 460, 424)),
    "bailong": ((95, 79, 455, 439), (64, 42, 472, 450)),
}


@lru_cache(maxsize=4)
def _source(host: str, tiny: bool):
    pet, name = PERSONAS[host]
    with Image.open(BytesIO(make_avatar(name))) as avatar:
        image = avatar.convert("RGB").crop(_CROPS[pet][0 if tiny else 1])
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width - 1, image.height - 1),
                                           radius=round(image.width * 0.235), fill=255)
    return image, mask


@lru_cache(maxsize=56)
def png_icon(host: str, size: int) -> bytes:
    if not 12 <= size <= 256:
        raise ValueError("Invalid window icon size")
    image, mask = _source(host, size <= 32)
    resized = image.resize((size, size), Image.Resampling.LANCZOS)
    if size <= 64:
        resized = resized.filter(ImageFilter.UnsharpMask(radius=.72, percent=92, threshold=3))
    resized.putalpha(mask.resize((size, size), Image.Resampling.LANCZOS))
    buf = BytesIO()
    resized.save(buf, "PNG")
    return buf.getvalue()


@lru_cache(maxsize=2)
def favicon(host: str) -> bytes:
    # ICO directory entries can embed the individually rendered PNGs directly.
    table = bytearray(struct.pack("<HHH", 0, 1, len(SIZES)))
    data = bytearray()
    offset = 6 + 16 * len(SIZES)
    for size in SIZES:
        raw = png_icon(host, size)
        table.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                                 len(raw), offset + len(data)))
        data.extend(raw)
    return bytes(table + data)


def _user32():
    from ctypes import wintypes as w

    dll = ctypes.WinDLL("user32", use_last_error=True)
    dll.GetDpiForWindow.argtypes = (w.HWND,)
    dll.GetDpiForWindow.restype = w.UINT
    dll.GetSystemMetricsForDpi.argtypes = (ctypes.c_int, w.UINT)
    dll.GetSystemMetricsForDpi.restype = ctypes.c_int
    dll.CreateIconFromResourceEx.argtypes = (ctypes.c_char_p, w.DWORD, w.BOOL, w.DWORD,
                                             ctypes.c_int, ctypes.c_int, w.UINT)
    dll.CreateIconFromResourceEx.restype = w.HICON
    dll.SendMessageTimeoutW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT,
                                        w.UINT, ctypes.POINTER(ctypes.c_size_t))
    dll.SendMessageTimeoutW.restype = w.LPARAM
    dll.DestroyIcon.argtypes = (w.HICON,)
    dll.DestroyIcon.restype = w.BOOL
    return dll


class EdgeWindowIcon:
    """Use native icons when Edge supplies only a 16 px page icon to Windows."""

    def __init__(self, host):
        import win32gui

        self.gui = win32gui
        self.host = host
        self.title = PERSONAS[host][1] + " · 桌宠手记"
        self.api = _user32()
        self.original = self._windows()
        self.window = None
        self.limit = time.monotonic() + 25
        self.owned = {}
        self.next_check = 0.0

    def _windows(self):
        current = set()

        def collect(hwnd, _):
            if self.gui.GetClassName(hwnd) == "Chrome_WidgetWin_1":
                current.add(hwnd)

        self.gui.EnumWindows(collect, None)
        return current

    def _is_journal(self, hwnd):
        from win32com.propsys import propsys, pscon

        if (not self.gui.IsWindow(hwnd) or self.gui.GetClassName(hwnd) != "Chrome_WidgetWin_1"
                or not self.gui.GetWindowText(hwnd).startswith(self.title)):
            return False
        properties = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        app_id = properties.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
        return isinstance(app_id, str) and app_id.lower().startswith("msedge.127.0.0.1_/")

    def _message(self, message: int, kind: int, value: int) -> int:
        result = ctypes.c_size_t()
        if not self.api.SendMessageTimeoutW(self.window, message, kind, value, 2, 300,
                                             ctypes.byref(result)):
            raise OSError("The journal window did not respond")
        return result.value

    def update(self):
        now = time.monotonic()
        if now < self.next_check:
            return
        if not self.window:
            if now > self.limit:
                return
            # Only consider the new loopback Edge app after an authenticated
            # overview request. Never change an existing browser or another pet.
            candidates = [h for h in self._windows() - self.original if self._is_journal(h)]
            if len(candidates) != 1:
                return
            self.window = candidates[0]
        if not self._is_journal(self.window):
            return
        self.next_check = now + 2
        dpi = self.api.GetDpiForWindow(self.window) or 96
        for kind, metric in ((0, 49), (1, 11)):  # ICON_SMALL, ICON_BIG
            size = self.api.GetSystemMetricsForDpi(metric, dpi)
            old = self.owned.get(kind)
            current = self._message(0x7F, kind, dpi)  # WM_GETICON
            if old and old[1] == size and current == old[0]:
                continue
            raw = png_icon(self.host, size)
            icon = self.api.CreateIconFromResourceEx(raw, len(raw), True, 0x30000, size, size, 0)
            if not icon:
                raise OSError("Could not create the journal icon")
            try:
                replaced = self._message(0x80, kind, icon)  # WM_SETICON
            except OSError:
                self.api.DestroyIcon(icon)
                raise
            original = old[2] if old and replaced == old[0] else replaced
            self.owned[kind] = (icon, size, original)
            if old:
                self.api.DestroyIcon(old[0])

    def close(self):
        for kind, (icon, _, previous) in self.owned.items():
            try:
                if self.window and self._is_journal(self.window) and self._message(0x7F, kind, 0) == icon:
                    self._message(0x80, kind, previous)
            except Exception:
                pass
            finally:
                self.api.DestroyIcon(icon)
        self.owned.clear()


def watch_window(host):
    if os.name == "nt":
        try:
            return EdgeWindowIcon(host)
        except Exception:
            # Older shells can still use the multiresolution browser icon.
            pass
    return None
