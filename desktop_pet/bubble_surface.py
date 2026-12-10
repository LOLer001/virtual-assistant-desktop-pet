"""Draw the translucent edges of a bubble behind its normal Tk controls."""

from __future__ import annotations

import sys

from PIL import Image, ImageDraw

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    import win32api
    import win32con
    import win32gui


BUBBLE_INSET = 8
_CORNER_RADIUS = 18
_SUPERSAMPLE = 6


def _panel_image(width: int, height: int, fill: str, border: str) -> Image.Image:
    scale = _SUPERSAMPLE
    ink = Image.new("RGBA", (width * scale, height * scale))
    radius = min(_CORNER_RADIUS, width // 2, height // 2)
    ImageDraw.Draw(ink).rounded_rectangle(
        (0, 0, ink.width - 1, ink.height - 1), radius=radius * scale,
        fill=fill, outline=border, width=scale * 3 // 2,
    )
    # Average coverage directly in premultiplied colors to keep both edges of the stroke smooth.
    return ink.convert("RGBa").resize((width, height), Image.Resampling.BOX)


if sys.platform == "win32":
    class _BitmapHeader(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("width", wintypes.LONG),
            ("height", wintypes.LONG),
            ("planes", wintypes.WORD),
            ("bits", wintypes.WORD),
            ("compression", wintypes.DWORD),
            ("size_image", wintypes.DWORD),
            ("x_density", wintypes.LONG),
            ("y_density", wintypes.LONG),
            ("colors_used", wintypes.DWORD),
            ("colors_important", wintypes.DWORD),
        ]

    _create_dib_section = ctypes.WinDLL("gdi32", use_last_error=True).CreateDIBSection
    _create_dib_section.argtypes = (
        wintypes.HDC, ctypes.POINTER(_BitmapHeader), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    )
    _create_dib_section.restype = wintypes.HBITMAP


def _upload(hwnd: int, image: Image.Image, x: int, y: int) -> None:
    width, height = image.size
    dc = win32gui.CreateCompatibleDC(0)
    header = _BitmapHeader(ctypes.sizeof(_BitmapHeader), width, -height, 1, 32, win32con.BI_RGB)
    pixels = ctypes.c_void_p()
    bitmap = None
    previous = None
    try:
        bitmap = _create_dib_section(dc, ctypes.byref(header), win32con.DIB_RGB_COLORS,
                                     ctypes.byref(pixels), None, 0)
        if not bitmap or not pixels.value:
            raise ctypes.WinError(ctypes.get_last_error())
        data = image.tobytes("raw", "BGRa")
        ctypes.memmove(pixels, data, len(data))
        previous = win32gui.SelectObject(dc, bitmap)
        win32gui.UpdateLayeredWindow(hwnd, 0, (x, y), (width, height), dc, (0, 0), 0,
                                     (win32con.AC_SRC_OVER, 0, 255, win32con.AC_SRC_ALPHA), win32con.ULW_ALPHA)
    finally:
        if previous:
            win32gui.SelectObject(dc, previous)
        if bitmap:
            win32gui.DeleteObject(bitmap)
        win32gui.DeleteDC(dc)


class BubbleSurface:
    """A click-through Win32 backdrop positioned just below the Tk bubble."""

    def __init__(self, front_hwnd: int, fill: str, border: str) -> None:
        self.front_hwnd = front_hwnd
        self.fill = fill
        self.border = border
        self.hwnd = 0
        self._size = (0, 0)

    def show(self) -> None:
        if sys.platform != "win32":
            raise OSError("Layered bubbles require Win32")

        left, top, right, bottom = win32gui.GetWindowRect(self.front_hwnd)
        x, y = left - BUBBLE_INSET, top - BUBBLE_INSET
        width, height = right - left + 2 * BUBBLE_INSET, bottom - top + 2 * BUBBLE_INSET
        if not self.hwnd:
            styles = (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_NOACTIVATE
                      | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TOPMOST)
            self.hwnd = win32gui.CreateWindowEx(styles, "Static", None,
                                                win32con.WS_POPUP | win32con.WS_DISABLED,
                                                x, y, width, height, 0, 0, win32api.GetModuleHandle(None), None)
        try:
            if self._size != (width, height):
                _upload(self.hwnd, _panel_image(width, height, self.fill, self.border), x, y)
                self._size = (width, height)
            win32gui.SetWindowPos(self.hwnd, self.front_hwnd, x, y, 0, 0,
                                  win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        hwnd, self.hwnd = self.hwnd, 0
        self._size = (0, 0)
        if hwnd and win32gui.IsWindow(hwnd):
            win32gui.DestroyWindow(hwnd)
