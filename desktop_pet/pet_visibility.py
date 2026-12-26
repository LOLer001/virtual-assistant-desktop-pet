"""Restore a lost overlay without stealing foreground focus or starting another assistant."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys
import time

from .settings import write_json


def request_recall(home: Path) -> None:
    write_json(home / "pet-recall.json", {"at": time.time()})


def take_recall(home: Path) -> bool:
    request = home / "pet-recall.json"
    try:
        modified = request.stat().st_mtime
        request.unlink()
    except OSError:
        return False
    return -5 <= time.time() - modified <= 60


def home_position(work: tuple[int, int, int, int], width: int, height: int) -> tuple[int, int]:
    left, top, right, bottom = work
    return left + int(max(0, right - left - width) * .76), top + int(max(0, bottom - top - height) * .76)


def fit_position(rect, work) -> tuple[int, int] | None:
    x, y, right, bottom = rect
    a, b, c, d = work
    if right <= x or bottom <= y or c <= a or d <= b:
        return None
    target = (max(a, min(x, c - (right - x))), max(b, min(y, d - (bottom - y))))
    return target if target != (x, y) else None


@dataclass
class Obstruction:
    since: float | None = None
    raised: bool = False
    cooldown: float = 0.0

    def check(self, now: float, covered: bool) -> bool:
        if not covered:
            self.since = None
            self.raised = False
        elif self.since is None:
            self.since = now
        elif not self.raised and now >= self.cooldown and now - self.since >= 4:
            self.raised = True
            self.cooldown = now + 45
            return True
        return False


def _covered(hwnd, rect, monitor, gui, pid_of) -> bool:
    """Use hit tests on the centre of the sprite. No screenshots, titles or text."""
    foreground = gui.GetForegroundWindow()
    if foreground and pid_of(foreground) != os.getpid():
        fx, fy, fr, fb = gui.GetWindowRect(foreground)
        x, y, right, bottom = monitor
        if (fx <= x and fy <= y and fr >= right and fb >= bottom
                and gui.GetClassName(foreground) not in ("Progman", "WorkerW")):
            return False  # Respect full-screen presentations, games and video.
    x, y, right, bottom = rect
    for px in (42, 50, 58):
        for py in (26, 38, 49, 60):
            hit = gui.WindowFromPoint((x + (right - x) * px // 100, y + (bottom - y) * py // 100))
            if not hit or hit == hwnd or pid_of(hit) == os.getpid():
                return False
    return True


def raise_overlay(root) -> None:
    if sys.platform != "win32":
        root.lift()
        return
    import win32con as wc
    import win32gui as gui

    hwnd = gui.GetParent(root.winfo_id()) or root.winfo_id()
    gui.SetWindowPos(hwnd, wc.HWND_TOPMOST, 0, 0, 0, 0,
                     wc.SWP_NOACTIVATE | wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_SHOWWINDOW)
    gui.RedrawWindow(hwnd, None, None, wc.RDW_INVALIDATE | wc.RDW_ALLCHILDREN)


class Visibility:
    """Manual recall works even when the person is using another monitor."""
    def __init__(self, home: Path):
        self.home = home
        self.cover = Obstruction()
        self.next_check = 0.0

    def tick(self, pet) -> None:
        if take_recall(self.home):
            self.cover = Obstruction()
            pet._recall()
            return
        if sys.platform != "win32":
            return
        now = time.monotonic()
        if now < self.next_check:
            return
        self.next_check = now + 2
        root = pet.root
        if pet.drag is not None or root.grab_current() or not root.winfo_ismapped():
            self.cover.check(now, False)
            return
        import ctypes
        import win32api
        import win32gui as gui
        import win32process

        hwnd = gui.GetParent(root.winfo_id()) or root.winfo_id()
        cloaked = ctypes.c_uint()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14,
                                                    ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value or gui.IsIconic(hwnd):
            self.cover.check(now, False)
            return
        rect = gui.GetWindowRect(hwnd)
        monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
        target = fit_position(rect, monitor["Work"])
        if target is not None:
            pet._return_to_work_area(*target)
            self.cover.check(now, False)
            return
        covered = _covered(hwnd, rect, monitor["Monitor"], gui,
                           lambda handle: win32process.GetWindowThreadProcessId(handle)[1])
        if self.cover.check(now, covered):
            raise_overlay(root)
            if pet.bubble is not None:
                raise_overlay(pet.bubble)
                pet._update_bubble()
