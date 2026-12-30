"""ScreenSense's change detection over the active Windows client's local text and OCR."""

from __future__ import annotations

import atexit
import base64
import io
import json
import os
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from hashlib import blake2s
from pathlib import Path
from statistics import median

from PIL import Image, ImageChops, ImageOps

from .settings import SECRET_KEYS

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    import pywintypes
    import win32api
    import win32con
    import win32gui
    import win32process
    import win32service
    import win32ui

    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PRINT_WINDOW = _USER32.PrintWindow
    _PRINT_WINDOW.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
    _PRINT_WINDOW.restype = wintypes.BOOL
    _WINDOW_AFFINITY = _USER32.GetWindowDisplayAffinity
    _WINDOW_AFFINITY.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _WINDOW_AFFINITY.restype = wintypes.BOOL
    _SET_THREAD_DPI_CONTEXT = getattr(_USER32, "SetThreadDpiAwarenessContext", None)
    if _SET_THREAD_DPI_CONTEXT is not None:
        _SET_THREAD_DPI_CONTEXT.argtypes = (wintypes.HANDLE,)
        _SET_THREAD_DPI_CONTEXT.restype = wintypes.HANDLE
    _PROCESS_IMAGE = _KERNEL32.QueryFullProcessImageNameW
    _PROCESS_IMAGE.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _PROCESS_IMAGE.restype = wintypes.BOOL
    class _GUIThreadInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("active", wintypes.HWND), ("focus", wintypes.HWND),
                    ("capture", wintypes.HWND), ("menu", wintypes.HWND),
                    ("move", wintypes.HWND), ("caret", wintypes.HWND), ("rect", wintypes.RECT)]

    _GUI_INFO = _USER32.GetGUIThreadInfo
    _GUI_INFO.argtypes = (wintypes.DWORD, ctypes.POINTER(_GUIThreadInfo))
    _GUI_INFO.restype = wintypes.BOOL
    _DWM_ATTRIBUTE = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
    _DWM_ATTRIBUTE.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    _DWM_ATTRIBUTE.restype = wintypes.LONG


_PRIVATE_APPS = {"lockapp.exe", "logonui.exe", "consent.exe", "credentialuibroker.exe", "authhost.exe"}
_OWN_TITLES = {"虚拟助手桌宠", "大肥鱼桌宠", "白龙娘桌宠"}
_HAN_SPACES = re.compile(r"(?<=[\u3400-\u9fff，。！？、：]) +(?=[\u3400-\u9fff，。！？、：])")
_OCR_LIMIT = 1400
_MAX_OCR_ROWS = 360
_MAX_OCR_RESULT = 512_000
_CHAT_APPS = {"weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "qqnt.exe", "tim.exe"}
_CHANGE_THRESHOLD = 6
_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class Strip:
    """Transient proof of a full-width band. No image or text leaves the read."""
    size: tuple[int, int]
    top: int
    bottom: int
    token: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class VisualLine:
    """An OCR fragment and its normalized position within the visible client."""

    text: str = field(repr=False)
    x: float
    y: float
    width: float
    height: float
    lane: str = ""
    strip: Strip | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class WindowObservation:
    app: str
    title: str = field(repr=False)
    text: str = field(repr=False)
    window_id: int
    fingerprint: str
    text_origin: str = "ocr"
    visual_lines: tuple[VisualLine, ...] = field(default=(), repr=False)
    image: bytes | None = field(default=None, repr=False)
    stamp: bytes = field(default=b"", repr=False)
    caret: tuple[float, float] | None = field(default=None, repr=False)
    pointer: tuple[float, float] | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class WindowTarget:
    window: int
    pid: int
    app: str
    title: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _CachedObservation:
    target: WindowTarget
    probe: bytes
    observed: WindowObservation


_cache: _CachedObservation | None = None


# ScreenSense's 8×8 mean hash and Hamming-distance check, translated from the
# MIT-licensed marx-otto/dafeiyu-dsh-plugins, commit 5f0d05669fac9b7ae46ead540e6cd89fd6e4bb76.
def _mean_hash(image: Image.Image) -> str:
    values = image.resize((8, 8), Image.Resampling.BICUBIC).convert("L").tobytes()
    total = sum(values)
    bits = 0
    for value in values:
        bits = (bits << 1) | (value * len(values) >= total)
    return f"{bits:016x}"


def fingerprint_distance(first: str | None, second: str | None) -> int:
    """Compare two ScreenSense mean hashes. Treat missing hashes as a change."""
    if not first or not second or len(first) != 16 or len(second) != 16:
        return 64
    try:
        return (int(first, 16) ^ int(second, 16)).bit_count()
    except ValueError:
        return 64


def _content_probe(image: Image.Image) -> bytes:
    # A finer quantized comparison catches typed text that has little effect on the scene hash.
    sample = image.convert("L").resize((320, 192), Image.Resampling.BOX).point(lambda tone: tone // 8)
    return blake2s(sample.tobytes(), digest_size=16).digest()


def _clean_text(value: str, limit: int) -> str:
    cleaned = [" ".join(line.split()) for line in value.splitlines()]
    return _HAN_SPACES.sub("", "\n".join(line for line in cleaned if line))[:limit]


def _on_user_desktop() -> bool:
    try:
        active = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
        try:
            current = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
            return (win32service.GetUserObjectInformation(active, win32con.UOI_NAME).casefold()
                    == win32service.GetUserObjectInformation(current, win32con.UOI_NAME).casefold() == "default")
        finally:
            active.CloseDesktop()
    except (OSError, pywintypes.error):
        return False


def window_is_current(window_id: int) -> bool:
    """Reject stale results when focus moves or the interactive desktop locks."""
    if sys.platform != "win32" or not window_id or not _on_user_desktop():
        return False
    try:
        return (win32gui.GetForegroundWindow() == window_id and win32gui.IsWindowVisible(window_id)
                and not win32gui.IsIconic(window_id))
    except (OSError, pywintypes.error):
        return False


def _app_name(pid: int) -> str:
    process = win32api.OpenProcess(0x1000, False, pid)
    try:
        name = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(name))
        if not _PROCESS_IMAGE(int(process), 0, name, ctypes.byref(length)):
            return ""
        return Path(name.value).name.casefold()
    finally:
        process.Close()


def _window_target(window: int) -> WindowTarget | None:
    if not window or not win32gui.IsWindowVisible(window) or win32gui.IsIconic(window):
        return None
    try:
        _, pid = win32process.GetWindowThreadProcessId(window)
        if pid == os.getpid():
            return None
        title = _clean_text(win32gui.GetWindowText(window), 240)
        if (title in _OWN_TITLES or "桌宠手记" in title
                or win32gui.GetClassName(window) in {"Progman", "WorkerW", "Shell_TrayWnd"}):
            return None
        affinity = wintypes.DWORD()
        if _WINDOW_AFFINITY(window, ctypes.byref(affinity)) and affinity.value:
            return None
        app = _app_name(pid)
        if not app or app in _PRIVATE_APPS:
            return None
        return WindowTarget(window, pid, app, title)
    except (OSError, pywintypes.error):
        return None


def _active_target() -> WindowTarget | None:
    if not _on_user_desktop():
        return None
    try:
        window = win32gui.GetForegroundWindow()
        target = _window_target(window)
        return target if win32gui.GetForegroundWindow() == window else None
    except (OSError, pywintypes.error):
        return None


def on_switch_surface() -> bool:
    """Allow an existing bubble on the shell without ever treating it as a readable app."""
    if sys.platform != "win32" or not _on_user_desktop():
        return False
    try:
        handle = win32gui.GetForegroundWindow()
        if not handle:  # a brief foreground gap during Alt+Tab
            return True
        if win32gui.GetClassName(handle) not in {
                "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "MultitaskingViewFrame"}:
            return False
        return handle == win32gui.GetForegroundWindow()
    except (OSError, pywintypes.error):
        return False


def foreground_target() -> WindowTarget | None:
    """Remember the eligible foreground client before the pet's menu takes focus."""
    return _active_target() if sys.platform == "win32" else None


def _is_own_window(window: int) -> bool:
    return bool(window) and win32process.GetWindowThreadProcessId(window)[1] == os.getpid()


def target_is_current(target: WindowTarget) -> bool:
    """Permit the pinned client while it or the pet's own menu holds focus."""
    if sys.platform != "win32" or not _on_user_desktop():
        return False
    try:
        focused = win32gui.GetForegroundWindow()
        return (focused == target.window or _is_own_window(focused)) and _window_target(target.window) == target
    except (OSError, pywintypes.error):
        return False


def _render_gdi(window: int, width: int, height: int, paint, *, max_side: int = 1280) -> Image.Image | None:
    if width < 24 or height < 24 or width * height > 16_000_000:
        return None
    window_dc = win32gui.GetDC(window)
    try:
        screen = win32ui.CreateDCFromHandle(window_dc)
        memory = screen.CreateCompatibleDC()
        try:
            bitmap = win32ui.CreateBitmap()
            bitmap.CreateCompatibleBitmap(screen, width, height)
            try:
                previous = memory.SelectObject(bitmap)
                try:
                    memory.PatBlt((0, 0), (width, height), win32con.BLACKNESS)
                    if not paint(memory, screen):
                        return None
                    pixels = bitmap.GetBitmapBits(True)
                    frame = Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX", 0, 1)
                finally:
                    memory.SelectObject(previous)
            finally:
                win32gui.DeleteObject(bitmap.GetHandle())
        finally:
            memory.DeleteDC()
    finally:
        win32gui.ReleaseDC(window, window_dc)
    frame.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return frame if any(low != high for low, high in frame.getextrema()) else None


def _capture_client(target: WindowTarget, still_current) -> Image.Image | None:
    """Render the selected client into memory, including supported GPU-rendered clients."""
    window = target.window
    try:
        _, _, width, height = win32gui.GetClientRect(window)
        win32gui.SendMessageTimeout(window, win32con.WM_NULL, 0, 0, win32con.SMTO_ABORTIFHUNG, 180)
        if not still_current():
            return None

        def paint(memory, _screen):
            dc = memory.GetSafeHdc()
            return _PRINT_WINDOW(window, dc, 3) or _PRINT_WINDOW(window, dc, 1)

        return _render_gdi(window, width, height, paint)
    except (OSError, ValueError, RuntimeError, pywintypes.error, win32ui.error):
        return None


@contextmanager
def _physical_coordinates():
    previous_dpi = _SET_THREAD_DPI_CONTEXT(-4) if _SET_THREAD_DPI_CONTEXT is not None else None
    try:
        yield
    finally:
        if previous_dpi:
            _SET_THREAD_DPI_CONTEXT(previous_dpi)


def _client_box(window: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = win32gui.GetClientRect(window)
    left, top = win32gui.ClientToScreen(window, (x0, y0))
    right, bottom = win32gui.ClientToScreen(window, (x1, y1))
    return left, top, right, bottom


def _box_intersection(first: tuple[int, int, int, int], second: tuple[int, int, int, int]):
    left, top = max(first[0], second[0]), max(first[1], second[1])
    right, bottom = min(first[2], second[2]), min(first[3], second[3])
    return (left, top, right, bottom) if left < right and top < bottom else None


def _exclude_overlap(box: tuple[int, int, int, int], obstacle: tuple[int, int, int, int]):
    overlap = _box_intersection(box, obstacle)
    if overlap is None:
        return (box,)
    left, top, right, bottom = box
    cut_left, cut_top, cut_right, cut_bottom = overlap
    visible = ((left, top, right, cut_top), (left, cut_bottom, right, bottom),
               (left, cut_top, cut_left, cut_bottom), (cut_right, cut_top, right, cut_bottom))
    return tuple(part for part in visible if part[2] - part[0] >= 24 and part[3] - part[1] >= 24)


def _region_belongs_to(window: int, box: tuple[int, int, int, int]) -> bool:
    left, top, right, bottom = box
    points = ((left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1),
              ((left + right) // 2, (top + bottom) // 2))
    return all(win32gui.GetAncestor(win32gui.WindowFromPoint(point), win32con.GA_ROOT) == window for point in points)


def _visible_client_view(window: int):
    style = win32gui.GetWindowLong(window, win32con.GWL_EXSTYLE)
    if style & win32con.WS_EX_LAYERED:
        return None
    left, top, right, bottom = _client_box(window)
    client = left + 5, top + 5, right - 5, bottom - 5
    if client[2] <= client[0] or client[3] <= client[1]:
        return None
    regions = [part for _, _, monitor in win32api.EnumDisplayMonitors()
               if (part := _box_intersection(client, monitor))]
    covering = window
    for _ in range(160):
        if not regions or len(regions) > 64:
            return None
        covering = win32gui.GetWindow(covering, win32con.GW_HWNDPREV)
        if not covering:
            break
        if win32gui.IsWindowVisible(covering) and not win32gui.IsIconic(covering):
            cloaked = wintypes.DWORD()
            if _DWM_ATTRIBUTE(covering, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                continue
            # Trim the full covering bounds, including the invisible resize border.
            obstacle = win32gui.GetWindowRect(covering)
            regions = [part for box in regions for part in _exclude_overlap(box, obstacle)]
    else:
        return None
    visible = tuple(box for box in regions if _region_belongs_to(window, box))
    return (client, visible) if visible else None


def _capture_visible_client(target: WindowTarget, still_current) -> Image.Image | None:
    """Copy visible portions of the chosen client without sampling covering windows."""
    try:
        with _physical_coordinates():
            if not still_current() or (view := _visible_client_view(target.window)) is None:
                return None
            box, regions = view
            left, top, right, bottom = box
            width, height = right - left, bottom - top
            if width < 24 or height < 24 or width * height > 16_000_000:
                return None

            def paint(memory, screen):
                memory.PatBlt((0, 0), (width, height), win32con.WHITENESS)
                for x0, y0, x1, y1 in regions:
                    if not still_current() or not _region_belongs_to(target.window, (x0, y0, x1, y1)):
                        return False
                    memory.BitBlt((x0 - left, y0 - top), (x1 - x0, y1 - y0), screen, (x0, y0), win32con.SRCCOPY)
                return True

            shot = _render_gdi(0, width, height, paint, max_side=2000)
            if still_current() and _visible_client_view(target.window) == view:
                return shot
    except (OSError, ValueError, RuntimeError, pywintypes.error, win32ui.error):
        pass
    return None


_OCR_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Read-Result($Operation, [Type]$ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { exit 2 }
function Read-OcrFrame([string]$EncodedFrame) {
    $bytes = [Convert]::FromBase64String($EncodedFrame)
    $stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    $writer = [Windows.Storage.Streams.DataWriter]::new($stream)
    try {
        $writer.WriteBytes($bytes)
        $null = Read-Result ($writer.StoreAsync()) ([uint32])
        $null = $writer.DetachStream()
        $stream.Seek(0)
        $decoder = Read-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Read-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $result = Read-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $lines = @(foreach ($line in ($result.Lines | Select-Object -First 360)) {
                $words = @(foreach ($word in ($line.Words | Select-Object -First 80)) {
                    $rect = $word.BoundingRect
                    [pscustomobject]@{ text = $word.Text; x = $rect.X; y = $rect.Y; w = $rect.Width; h = $rect.Height }
                })
                [pscustomobject]@{ words = $words }
            })
            [Console]::WriteLine((ConvertTo-Json -InputObject $lines -Depth 4 -Compress))
        } finally { $bitmap.Dispose() }
    } finally {
        $writer.Dispose()
        $stream.Dispose()
        [Array]::Clear($bytes, 0, $bytes.Length)
    }
}
while ($null -ne ($encoded = [Console]::In.ReadLine())) {
    try { Read-OcrFrame $encoded }
    catch { [Console]::WriteLine('!') }
    finally { $encoded = $null; $Error.Clear() }
}
"""


_UIA_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace DesktopPet -Name Foreground -MemberDefinition @'
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern System.IntPtr GetForegroundWindow();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(System.IntPtr window, out uint process);
'@
$window, $process, $petProcess, $left, $top, $right, $bottom = [Console]::ReadLine().Split(' ') | ForEach-Object { [long]$_ }
function Test-Target {
    [uint32]$targetOwner = 0
    $null = [DesktopPet.Foreground]::GetWindowThreadProcessId([IntPtr]::new($window), [ref]$targetOwner)
    if ($targetOwner -ne $process) { return $false }
    $focused = [DesktopPet.Foreground]::GetForegroundWindow()
    if ($focused.ToInt64() -eq $window) { return $true }
    if ($focused -eq [IntPtr]::Zero -or !$petProcess) { return $false }
    [uint32]$focusedOwner = 0
    $null = [DesktopPet.Foreground]::GetWindowThreadProcessId($focused, [ref]$focusedOwner)
    return $focusedOwner -eq $petProcess
}
if (!(Test-Target)) { exit 2 }
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]::new($window))
$walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
$c = [System.Windows.Automation.ControlType]
$textControls = @($c::Document, $c::Text, $c::Edit, $c::Pane, $c::Custom, $c::ListItem)
$remaining = 1400
$visited = 0
$seen = [Collections.Generic.HashSet[string]]::new()
function Write-VisibleText([string]$value) {
    $value = $value.Trim()
    if ($value -and $seen.Add($value)) {
        $value = $value.Substring(0, [Math]::Min($value.Length, $script:remaining))
        [Console]::WriteLine($value)
        $script:remaining -= $value.Length
    }
}
function Test-ClientRect($rect) {
    !$rect.IsEmpty -and $rect.Right -gt $left -and $rect.Bottom -gt $top -and
        $rect.Left -lt $right -and $rect.Top -lt $bottom
}
function Read-ElementText($node, $info) {
    $type = $info.ControlType
    if ($type -eq $c::Text -or $type -eq $c::ListItem) {
        Write-VisibleText $info.Name
    }
    if ($type -notin $textControls) { return }
    $pattern = $null
    if ($node.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
        foreach ($range in $pattern.GetVisibleRanges()) {
            if (!(Test-Target)) { exit 2 }
            if ($script:remaining -le 0) { break }
            foreach ($rect in $range.GetBoundingRectangles()) {
                if (Test-ClientRect $rect) {
                    Write-VisibleText ($range.GetText($script:remaining))
                    break
                }
            }
        }
    }
}
function Read-Children($parent, [int]$depth) {
    if ($depth -gt 18) { return }
    $node = $walker.GetFirstChild($parent)
    while ($node -and $script:visited -lt 160 -and $script:remaining -gt 0) {
        if (!(Test-Target)) { exit 2 }
        $script:visited++
        $info = $node.Current
        if (!$info.IsPassword -and !$info.IsOffscreen) {
            if (Test-ClientRect $info.BoundingRectangle) {
                Read-ElementText $node $info
            }
            Read-Children $node ($depth + 1)
        }
        $node = $walker.GetNextSibling($node)
    }
}
if ($root -and !$root.Current.IsPassword) { Read-Children $root 1 }
"""


def _powershell_output(script: str, data: bytes, timeout: int) -> str | None:
    command = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    powershell = Path(win32api.GetSystemDirectory()) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        run = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if run.returncode == 0 and len(run.stdout) <= 256_000:
        return run.stdout.decode("utf-8", errors="replace")
    return None


def _fragment_bounds(words):
    return (min(word[1] for word in words), min(word[2] for word in words),
            max(word[1] + word[3] for word in words), max(word[2] + word[4] for word in words))


def _chat_lane(frame: Image.Image, box: tuple[int, int, int, int]) -> str:
    left, top, right, bottom = box
    w, h = frame.size
    mid_x, mid_y = (left + right) // 2, (top + bottom) // 2
    if top < h * .12 or left < w * .13:
        return ""
    inset = max(2, (bottom - top) // 5)
    points = ((left - inset, mid_y), (right + inset, mid_y), (mid_x, top - inset), (mid_x, bottom + inset))
    pixels = [frame.getpixel((x, y)) for x, y in points if 0 <= x < w and 0 <= y < h]
    green = sum(g - r >= 15 and g - b >= 13 for r, g, b in pixels)
    blue = sum(b - r >= 20 and b - g >= 5 and g - r >= 8 for r, g, b in pixels)
    if right >= w * .65 and mid_x > w * .40 and (green >= 2 or blue >= 3):
        return "outgoing"
    outer_y = max(0, top - (bottom - top) * 2)
    inside = [r for r, g, b in pixels if max(r, g, b) - min(r, g, b) <= 7]
    outside = frame.getpixel((mid_x, outer_y))
    if mid_x < w * .72 and len(inside) >= 3 and max(outside) - min(outside) <= 7:
        delta = abs(median(inside) - median(outside))
        if 5 <= delta <= 65:
            return "incoming"
    return ""


def _ocr_lines(payload: str, frame: Image.Image, *, chat: bool) -> tuple[VisualLine, ...]:
    try:
        records = json.loads(payload)
    except (TypeError, ValueError):
        return ()
    if not isinstance(records, list):
        return ()
    w, h = frame.size
    if chat and frame.mode != "RGB":
        frame = frame.convert("RGB")
    lines = []
    for record in records[:_MAX_OCR_ROWS]:
        if not isinstance(record, dict) or not isinstance(record.get("words"), list):
            continue
        words = []
        for word in record["words"][:80]:
            if not isinstance(word, dict) or not isinstance(word.get("text"), str):
                continue
            numbers = tuple(word.get(key) for key in ("x", "y", "w", "h"))
            if any(type(value) not in {int, float} or not 0 <= value <= max(w, h) for value in numbers):
                continue
            x, y, ww, hh = (round(value) for value in numbers)
            if x + ww <= w + 1 and y + hh <= h + 1 and ww and hh:
                words.append((word["text"], x, y, ww, hh))
        words.sort(key=lambda word: word[1])
        fragments = []
        for word in words:
            if fragments:
                prior = fragments[-1][-1]
                height = max(word[4], prior[4])
                # Word spacing is not a column boundary. A large blank gutter is.
                gap = 1.35 * height if chat else max(.018 * w, 2.25 * height)
                if word[1] - prior[1] - prior[3] > gap:
                    fragments.append([])
            if not fragments:
                fragments.append([])
            fragments[-1].append(word)
        for fragment in fragments:
            text = _clean_text(" ".join(word[0] for word in fragment), 400)
            if text:
                left, top, right, bottom = _fragment_bounds(fragment)
                lane = _chat_lane(frame, (left, top, right, bottom)) if chat else ""
                lines.append(VisualLine(text, left / w, top / h, (right - left) / w, (bottom - top) / h, lane))
    if chat:
        lines.sort(key=lambda line: (line.y, line.x))
    return tuple(lines)


class _OcrPipe:
    """Serialize WinRT recognition on a private pipe; release the helper when unused."""
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.expiry = None

    def _start(self):
        path = Path(win32api.GetSystemDirectory()) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        command = base64.b64encode(_OCR_SCRIPT.encode("utf-16-le")).decode("ascii")
        return subprocess.Popen([str(path), "-NoLogo", "-NoProfile", "-NonInteractive",
                                 "-EncodedCommand", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                                close_fds=True, env={key: val for key, val in os.environ.items()
                                                   if key.upper() not in SECRET_KEYS})

    def _stop(self) -> None:
        if self.expiry is not None:
            self.expiry.cancel()
            self.expiry = None
        process, self.process = self.process, None
        if process is not None:
            try:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                for stream in (process.stdin, process.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass

    def close(self) -> None:
        with self.lock:
            self._stop()

    def _expire(self):
        with self.lock:
            if self.expiry is threading.current_thread():
                self._stop()

    def read(self, png: bytes, timeout: float = 8) -> str | None:
        if not png or len(png) > 32 * 1024 * 1024:
            return None
        with self.lock:
            if self.expiry:
                self.expiry.cancel()
                self.expiry = None
            try:
                if self.process is None or self.process.poll() is not None:
                    self._stop()
                    self.process = self._start()
            except (OSError, ValueError, AttributeError):
                return None
            process = self.process
            answer = []

            def exchange():
                try:
                    process.stdin.write(base64.b64encode(png) + b"\n")
                    process.stdin.flush()
                    answer.append(process.stdout.readline(_MAX_OCR_RESULT + 2))
                except (OSError, ValueError):
                    pass

            worker = threading.Thread(target=exchange, name="pet-ocr-pipe", daemon=True)
            worker.start()
            worker.join(timeout)
            if (worker.is_alive() or not answer or not answer[0].endswith(b"\n")
                    or len(answer[0]) > _MAX_OCR_RESULT or answer[0].strip() == b"!"):
                self._stop()
                return None
            self.expiry = threading.Timer(45, self._expire)
            self.expiry.daemon = True
            self.expiry.start()
            return answer[0].decode("utf-8-sig", errors="replace").strip()


_OCR_PIPE = _OcrPipe()
atexit.register(_OCR_PIPE.close)


def _recognize_visual(frame: Image.Image, *, chat: bool = False) -> tuple[VisualLine, ...]:
    with io.BytesIO() as buffer:
        frame.save(buffer, format="PNG")
        payload = _OCR_PIPE.read(buffer.getvalue())
    return _ocr_lines(payload, frame, chat=chat) if payload else ()


def _chat_bubble_boxes(frame: Image.Image):
    """Find solid message backgrounds so sparse text can be read at a useful size."""
    w, h = frame.size
    area = w * h
    palette = sorted(frame.getcolors(maxcolors=262_144) or (), reverse=True)
    rgb = frame.split()
    boxes = []
    for lane in ("outgoing", "incoming"):
        x0, x1 = (w * 4 // 10, w - 1) if lane == "outgoing" else (w // 8, w * 7 // 10)
        y0 = h * 13 // 100
        for count, color in palette[:34]:
            r, g, b = color
            if count < area * .00016 or count > area * .30:
                continue
            green = g - r >= 15 and g - b >= 13 and r >= 25
            blue = b - r >= 20 and b - g >= 5 and g - r >= 8
            grey = max(color) - min(color) <= 6 and r > 40
            if not ((green or blue) if lane == "outgoing" else grey):
                continue
            masks = [channel.crop((x0, y0, x1, h)).point([255 if x == value else 0 for x in range(256)])
                     for channel, value in zip(rgb, color)]
            mask = ImageChops.multiply(ImageChops.multiply(masks[0], masks[1]), masks[2])
            _, rows = mask.getprojection()
            start = None
            for y, present in enumerate([*rows, 0]):
                if present:
                    if start is None:
                        start = y
                    continue
                if start is not None and max(14, h // 60) <= y - start <= h // 4:
                    band = mask.crop((0, start, mask.width, y))
                    left, top, right, bottom = band.getbbox()
                    bw, bh = right - left, bottom - top
                    density = band.histogram()[255] / (bw * bh)
                    if max(24, w // 35) <= bw <= w * .58 and density >= .47 and bw >= bh * .75:
                        box = (x0 + left, y0 + start + top, x0 + right, y0 + start + bottom)
                        # A colored icon or notification in the middle of a
                        # thread is not proof that the desktop user sent it.
                        if lane == "outgoing" and box[2] < w * .65:
                            continue
                        if not any(_box_intersection(box, old) for old, _, _ in boxes):
                            boxes.append((box, lane, color))
                start = None
    return sorted(boxes, key=lambda entry: (entry[0][1], entry[0][0]))[-16:]


def _chat_bubble_lines(frame: Image.Image) -> tuple[VisualLine, ...]:
    boxes = _chat_bubble_boxes(frame)
    if not boxes:
        return ()
    w, h = frame.size
    scale = min(3, 1750 / sum(bottom - top for (_, top, _, bottom), _, _ in boxes))
    rendered = []
    for box, lane, (r, g, b) in boxes:
        left, top, right, bottom = box
        # A tall multiline bubble still has the same thin padding as a
        # one-line message. Cropping by total height can eat its first word.
        inset = min(5, max(2, (bottom - top) // 10))
        tile = frame.crop((left + inset, top + inset, right - inset, bottom - 1)).convert("L")
        background = round(.299 * r + .587 * g + .114 * b)
        if background < 115:
            tile = ImageOps.invert(tile)
            background = 255 - background
        threshold = max(85, background - 30)
        tile = tile.point(lambda pixel: 255 if pixel >= threshold else min(255, round(pixel * 1.4)))
        tile = tile.resize((round(tile.width * scale), round(tile.height * scale)), Image.Resampling.LANCZOS)
        rendered.append((tile, box, lane))
    montage = Image.new("L", (max(tile.width for tile, _, _ in rendered) + 20,
                             sum(tile.height + 36 for tile, _, _ in rendered)), 255)
    slots = []
    y = 18
    for tile, box, lane in rendered:
        montage.paste(tile, (10, y))
        slots.append((y, y + tile.height, box, lane))
        y += tile.height + 36
    analyzed = sorted(_recognize_visual(montage), key=lambda line: (line.y, line.x))
    new_lines = []
    for y0, y1, (left, top, right, bottom), lane in slots:
        fragments = [line.text for line in analyzed if y0 <= (line.y + line.height / 2) * montage.height < y1]
        if fragments:
            new_lines.append(VisualLine("\n".join(fragments), left / w, top / h,
                                        (right - left) / w, (bottom - top) / h, lane))
    return tuple(new_lines)


def _overlap_fraction(short: str, long: str) -> float:
    same = SequenceMatcher(None, short, long, autojunk=False)
    return sum(block.size for block in same.get_matching_blocks()) / max(1, len(short))


def _read_visual_frame(frame: Image.Image, *, chat: bool) -> tuple[VisualLine, ...]:
    lines = _recognize_visual(frame, chat=chat)
    if not chat:
        return lines
    bubbles = _chat_bubble_lines(frame.convert("RGB"))
    if not bubbles:
        return lines

    def bounds(line: VisualLine):
        return line.x, line.y, line.x + line.width, line.y + line.height

    # A high-resolution bubble crop may lose an edge, a wrapped line or a
    # qualifier. Only replace text whose centre actually belongs to the box.
    rest = list(lines)
    merged = []
    for bubble in bubbles:
        left, top, right, bottom = bounds(bubble)
        inside = [row for row in rest if left <= row.x + row.width / 2 <= right
                  and top <= row.y + row.height / 2 <= bottom]
        rest = [row for row in rest if row not in inside]
        original = "\n".join(row.text for row in sorted(inside, key=lambda v: (v.y, v.x)))
        first, second = (re.sub(r"[\W_]", "", s) for s in (original, bubble.text))
        if first and second and (second in first and len(first) > len(second)
                                 or len(second) < .72 * len(first) and _overlap_fraction(second, first) >= .8):
            bubble = replace(bubble, text=original)
        merged.append(bubble)
    return tuple(sorted([*rest, *merged], key=lambda line: (line.y, line.x)))


def _recognized_text(lines: tuple[VisualLine, ...]) -> str:
    return _clean_text("\n".join(line.text for line in lines), _OCR_LIMIT)


def _recognize(frame: Image.Image) -> str | None:
    return _recognized_text(_recognize_visual(frame)) or None


def _read_window_text(target: WindowTarget, *, pinned: bool) -> str | None:
    # Query visible text ranges and skip password controls. Never use editable ValuePattern values.
    # UI Automation uses physical screen coordinates even when Tk runs in DPI-virtualized coordinates.
    try:
        with _physical_coordinates():
            left, top, right, bottom = _client_box(target.window)
    except (OSError, pywintypes.error):
        return None
    pet_process = os.getpid() if pinned else 0
    data = f"{target.window} {target.pid} {pet_process} {left} {top} {right} {bottom}\n".encode("ascii")
    result = _powershell_output(_UIA_SCRIPT, data, timeout=4)
    return _clean_text(result, _OCR_LIMIT) if result else None


def _has_body_text(text: str | None) -> bool:
    return bool(text and any(len(re.findall(r"[\u3400-\u9fff]", line)) >= 9
                             or len(re.findall(r"[A-Za-z]{2,}", line)) >= 3
                             for line in text.splitlines()))


def _text_observation(target: WindowTarget, text: str, origin: str, fingerprint: str = "",
                      lines: tuple[VisualLine, ...] = ()) -> WindowObservation:
    return WindowObservation(target.app, target.title, text, target.window,
                             fingerprint or blake2s(text.encode("utf-8"), digest_size=8).hexdigest(), origin, lines)


def local_preview(frame: Image.Image) -> bytes:
    preview = frame.convert("RGB")
    preview.thumbnail((1100, 1100), Image.Resampling.LANCZOS)
    with io.BytesIO() as buffer:
        preview.save(buffer, format="JPEG", quality=88, subsampling=0)
        return buffer.getvalue()


def user_present(seconds: int = 180) -> bool:
    """Read the age of the last input, never the key, pointer or clipboard."""
    if sys.platform != "win32" or not _on_user_desktop():
        return False
    try:
        # Both values are ticks modulo 2**32, including on 64-bit Windows.
        elapsed = (_KERNEL32.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF
        return elapsed <= seconds * 1000
    except (OSError, AttributeError, pywintypes.error):
        return False


_BOX_PREFIX = re.compile(r"^\s*(?:[-*•]\s*)?(?:\[\s*[xX×✓√]?\s*\]|[☐□☑✅✔✓√])")
_CHECK_RESULT = re.compile(r"(?:测试|检查|构建|验证|编译)(?:全都|全部|均|终于)?(?:已经|已)?(?:通过|成功|失败)")


# Detached radicals and isolated Latin letters inside a Chinese word are
# frequent signs that Windows split a glyph at the current display scale.
_BROKEN_TEXT = re.compile(r"[亻忄讠冫氵扌纟礻衤犭饣钅讠辶\uFFFD]|[\u3400-\u9fff]\s+[a-zA-Z]\s+[\u3400-\u9fff]")
_SENSITIVE_ROW = re.compile(
    r"[\d@#\\]|https?[:：]|密[码钥]|登录|付款|验证|支付|账号|口令|指令|执行|命令|(?:未|没|无|不|失败|通过|完成|成功)")


def _cleaner_read(old: str, new: str) -> bool:
    """Prefer a more legible transcription only at the same physical row."""
    before = re.sub(r"[\s，。！？,.!?]", "", old)
    after = re.sub(r"[\s，。！？,.!?]", "", new)
    if (min(len(before), len(after)) < 8 or max(len(before), len(after)) > 180
            or abs(len(before) - len(after)) > 2 or _BROKEN_TEXT.search(new)
            or _SENSITIVE_ROW.findall(before) != _SENSITIVE_ROW.findall(after)):
        return False
    return bool(_BROKEN_TEXT.search(old) and SequenceMatcher(None, before, after, autojunk=False).ratio() >= .72)


def _response_lines(frame: Image.Image, lines: tuple[VisualLine, ...]) -> tuple[VisualLine, ...]:
    """Cross-check ambiguous list icons and short result lines using the same pixels.

    Keep the original text for permission checks and app launch. No second
    capture, no inference from a lone ambiguous glyph, no invented rows.
    """
    if len(lines) < 2 or any(item.lane for item in lines):
        return lines
    boxes = [i for i, item in enumerate(lines) if _BOX_PREFIX.match(item.text)]
    unclear = [i for i, item in enumerate(lines)
               if re.search(r"(测试|检查|编译|构建|验证|单元|测讠)", item.text)
               and not _CHECK_RESULT.search(item.text) and re.search(r"[过败功]|已.", item.text)]
    broken = {i for i, item in enumerate(lines) if _BROKEN_TEXT.search(item.text)
              and 8 <= len(item.text) <= 180 and i not in boxes and i not in unclear}
    targets = set(unclear) | broken
    for i in boxes:
        # A checked box can be read as a single ideograph. Only consider a
        # neighboring row on the same left edge, never an arbitrary paragraph.
        for j in (i - 1, i + 1):
            if (0 <= j < len(lines) and j not in boxes and abs(lines[i].x - lines[j].x) < .028
                    and abs(lines[i].y - lines[j].y) < 5 * max(lines[i].height, lines[j].height)):
                targets.add(j)
    if not targets:
        return lines
    gray = ImageOps.grayscale(frame)
    if gray.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) < 122:
        gray = ImageOps.invert(gray)
    scale = 0.8 if median(lines[i].height for i in targets) * frame.height >= 17 else 1.35
    if broken and not boxes and not unclear:
        scale = min(1.45, 3400 / max(frame.size))
    new_size = tuple(max(1, round(size * scale)) for size in frame.size)
    other = _recognize_visual(ImageOps.autocontrast(gray).resize(new_size, Image.Resampling.LANCZOS).convert("RGB"))
    revised = list(lines)
    for i in targets:
        item = lines[i]
        for row in other:
            if (abs(row.x - item.x) > .035 or abs((row.y + row.height / 2) -
                    (item.y + item.height / 2)) > max(row.height, item.height) * .55):
                continue
            if i in broken:
                if not _cleaner_read(item.text, row.text):
                    continue
            elif i in unclear:
                old = re.sub(r"[\W_]", "", item.text)
                new = re.sub(r"[\W_]", "", row.text)
                if (not _CHECK_RESULT.search(row.text) or len(old) < 5 or len(new) < 5
                        or SequenceMatcher(None, old, new, autojunk=False).ratio() < .64
                        or re.search(r"未|失败|不通过|没有|尚未|[?？]", item.text)):
                    continue
            else:
                marker = _BOX_PREFIX.match(row.text)
                if not marker:
                    continue
                rest = row.text[marker.end():].strip()
                if len(rest) < 3 or not item.text.strip().endswith(rest):
                    continue
            revised[i] = replace(item, text=row.text)
            break
    return tuple(revised)


def _consensus(source: str, alternatives: list[str]) -> str:
    """Use a whole OCR reading supported by other scales. Never splice characters."""
    def key(line):
        return re.sub(r"[\s，。！？,.!?]", "", line)

    def similarity(a, b):
        return SequenceMatcher(None, a, b, autojunk=False).ratio()

    initial = key(source)
    if not 6 <= len(initial) <= 160:
        return source
    candidates = [source]
    for line in alternatives:
        other = key(line)
        if (not line or abs(len(other) - len(initial)) > 3 or _BROKEN_TEXT.search(line)
                or _SENSITIVE_ROW.findall(initial) != _SENSITIVE_ROW.findall(other)
                or similarity(initial, other) < .75):
            continue
        candidates.append(line)
    if len(candidates) < 3:
        return source
    # The medoid favors the original on a tie. A lone plausible transcription
    # cannot overrule a word that was recognized consistently at other scales.
    copies = [key(line) for line in candidates]

    def quality(i):
        return sum(similarity(copies[i], candidate) for candidate in copies)

    best = max(range(len(candidates)), key=quality)
    return candidates[best] if copies[best] != initial else source


def check_passage(frame: Image.Image, rows: tuple[VisualLine, ...], passage: list[str]) -> list[str]:
    """Read just the selected lines at several sizes in one local OCR call."""
    if not rows or any(row.lane for row in rows):
        return passage
    import unicodedata

    w, h = frame.size
    tiles = []
    offset, width = 12, 0
    for i, source in enumerate(passage[:3]):
        matching = [row for row in rows if unicodedata.normalize("NFKC", row.text).strip() == source]
        if len(matching) != 1 or len(source) > 160 or len(re.findall(r"[\u3400-\u9fff]", source)) < 6:
            continue
        row = matching[0]
        if not (.005 < row.height <= .14 and .07 < row.width <= 1):
            continue
        pad = max(2, round(row.height * h / 3))
        box = (max(0, round(row.x * w) - pad), max(0, round(row.y * h) - pad),
               min(w, round((row.x + row.width) * w) + pad), min(h, round((row.y + row.height) * h) + pad))
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        band = frame.crop(box).convert("L")
        if band.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) < 122:
            band = ImageOps.invert(band)
        band = ImageOps.autocontrast(band)
        for height in (16, 19, 27, 36):
            scale = height / (row.height * h)
            size = round(band.width * scale), round(band.height * scale)
            if not (1 <= size[0] <= 2300 and 1 <= size[1] <= 100):
                continue
            tiles.append((i, offset, band.resize(size, Image.Resampling.LANCZOS)))
            offset += size[1] + 28
            width = max(width, size[0])
    if not tiles:
        return passage
    sheet = Image.new("L", (width + 36, offset + 12), 255)
    for _, y, tile in tiles:
        sheet.paste(tile, (18, y))
    readings = _recognize_visual(sheet)
    alternatives = [[] for _ in passage]
    for i, top, tile in tiles:
        fragments = [row.text for row in readings if top <= (row.y + row.height / 2) * sheet.height < top + tile.height]
        if len(fragments) == 1:
            alternatives[i].append(unicodedata.normalize("NFKC", fragments[0]))
    return [_consensus(line, other) for line, other in zip(passage, alternatives)]


def _refine_small_rows(frame: Image.Image, rows: tuple[VisualLine, ...], point, *, chat: bool = False) -> tuple[VisualLine, ...]:
    """Read a small area of the same frame again; no extra capture or image in the request."""
    if not rows or sys.platform != "win32":
        return rows
    x, y = point or (.5, .48)
    eligible = tuple(v for v in rows if not v.lane and .32 <= v.x < .82 and .16 <= v.y and v.y + v.height < .76) if chat else rows
    candidates = [v for v in eligible if .10 < v.y < .89 and v.x + v.width > .25
                  and 7 <= v.height * frame.height <= 18 and .07 <= v.width <= .86
                  and len(re.findall(r"[一-鿿]", v.text)) >= 6]
    if not candidates:
        return rows

    def distance(row):
        dx = max(row.x - x, x - row.x - row.width, 0)
        return abs(row.y + row.height * .5 - y) + .4 * dx

    selected = sorted(candidates, key=distance)[:3]
    source = [v.text for v in selected]
    checked = check_passage(frame, eligible, source)
    substitutions = {id(row): new for row, new in zip(selected, checked) if new != row.text}
    return tuple(replace(row, text=substitutions[id(row)]) if id(row) in substitutions else row for row in rows)


def _pointer_position(target: WindowTarget) -> tuple[float, float] | None:
    """One relative point in the currently visible client. Never track the path or send coordinates."""
    if sys.platform != "win32":
        return None
    try:
        with _physical_coordinates():
            if win32gui.GetForegroundWindow() != target.window:
                return None
            point = win32gui.GetCursorPos()
            hit = win32gui.WindowFromPoint(point)
            if (not hit or win32gui.GetAncestor(hit, win32con.GA_ROOT) != target.window
                    or win32process.GetWindowThreadProcessId(hit)[1] != target.pid):
                return None
            x, y = point
            left, top, right, bottom = _client_box(target.window)
            if left < x < right and top < y < bottom:
                return (x - left) / (right - left), (y - top) / (bottom - top)
    except (OSError, AttributeError, ValueError, pywintypes.error):
        pass
    return None


def _edit_position(target: WindowTarget) -> tuple[float, float] | None:
    """Relative insertion point inside this editor, never input events or text."""
    if sys.platform != "win32" or target.app not in {
        "notepad.exe", "notepad++.exe", "wordpad.exe", "winword.exe", "wps.exe", "devenv.exe",
        "code.exe", "cursor.exe", "idea64.exe", "pycharm64.exe", "studio64.exe", "excel.exe", "et.exe",
    }:
        return None
    try:
        with _physical_coordinates():
            info = _GUIThreadInfo()
            info.cbSize = ctypes.sizeof(info)
            if (not _GUI_INFO(0, ctypes.byref(info)) or info.active != target.window or not info.caret
                    or win32gui.GetForegroundWindow() != target.window
                    or win32gui.GetAncestor(info.caret, win32con.GA_ROOT) != target.window
                    or win32process.GetWindowThreadProcessId(info.caret)[1] != target.pid):
                return None
            x, y = win32gui.ClientToScreen(info.caret, (info.rect.left, (info.rect.top + info.rect.bottom) // 2))
            left, top, right, bottom = _client_box(target.window)
            if left < x < right and top < y < bottom:
                return ((x - left) / (right - left), (y - top) / (bottom - top))
    except (OSError, ValueError, pywintypes.error):
        return None
    return None


def observation_preview(frame: Image.Image) -> bytes:
    """Small in-memory crop of the central canvas. Omit title, side panels and taskbar."""
    w, h = frame.size
    canvas = frame.crop((round(w * .12), round(h * .16), round(w * .88), round(h * .91)))
    canvas.thumbnail((656, 512), Image.Resampling.LANCZOS)
    return local_preview(canvas)


def _band(frame: Image.Image, top: int, bottom: int) -> bytes:
    return blake2s(frame.crop((0, top, frame.width, bottom)).tobytes(), digest_size=16).digest()


def _seal_rows(frame: Image.Image, lines: tuple[VisualLine, ...]) -> tuple[VisualLine, ...]:
    # Keep the neighbouring line on either side. A moving pet elsewhere or
    # an unrelated blinking footer should not require another full OCR pass.
    sealed = []
    for row in lines:
        padding = max(6, round(row.height * frame.height * 1.25))
        top = max(0, int(row.y * frame.height) - padding)
        bottom = min(frame.height, round((row.y + row.height) * frame.height) + padding)
        if bottom <= top or row.lane:
            sealed.append(row)
            continue
        proof = Strip(frame.size, top, bottom, _band(frame, top, bottom))
        sealed.append(replace(row, strip=proof))
    return tuple(sealed)


def _same_bands(frame: Image.Image, bands: tuple[Strip, ...]) -> bool:
    return bool(bands) and all(
        item.size == frame.size and 0 <= item.top < item.bottom <= frame.height
        and _band(frame, item.top, item.bottom) == item.token for item in bands)


def _ambient_read(target: WindowTarget, still_current, skip_unchanged) -> WindowObservation | None:
    """Short-lived foreground read. Never hand out raw pixels or cache a transcript."""
    frame = _capture_visible_client(target, still_current)
    method = b"V"
    if frame is None and still_current():
        # A moving overlay can invalidate the visible-region check. Ask only
        # the verified foreground client to render itself, never copy the full screen.
        method = b"P"
        frame = _capture_client(target, still_current)
    if not still_current():
        return None
    stamp = method + _content_probe(frame) if frame is not None else b""
    if stamp and skip_unchanged and skip_unchanged(stamp):
        return None
    chat = target.app in _CHAT_APPS
    caret = _edit_position(target)
    pointer = _pointer_position(target) if not chat and not caret else None
    text = ""
    # Visible text ranges preserve punctuation and checkbox markers in native editors.
    native = target.app in {"notepad.exe", "wordpad.exe", "winword.exe", "windowsterminal.exe"}
    if native and not (caret and frame is not None):
        text = _read_window_text(target, pinned=False) or ""
        if not still_current():
            return None
    if frame is not None and not _has_body_text(text):
        lines = _read_visual_frame(frame, chat=chat)
        if not still_current():
            return None
        if lines:
            display = lines if chat else _response_lines(frame, lines)
            if still_current():
                display = _refine_small_rows(frame, display, caret or pointer, chat=chat)
            if not chat and caret is None and skip_unchanged is not None:
                display = _seal_rows(frame, display)
            if not still_current():
                return None
            return replace(_text_observation(target, _recognized_text(lines), "ocr", _mean_hash(frame), display),
                           stamp=stamp, caret=caret, pointer=pointer)
    if not text and (not native or caret) and not chat:
        text = _read_window_text(target, pinned=False) or ""
    if not still_current() or not (text or frame is not None or target.title):
        return None
    return replace(_text_observation(target, text, "uia" if text else "title",
                                     _mean_hash(frame) if frame is not None else ""), stamp=stamp, caret=caret, pointer=pointer)


def matching_frame(target: WindowTarget, stamp: bytes, *, bands: tuple[Strip, ...] = ()) -> Image.Image | None:
    """Check the whole frame for vision, or each complete supporting band for a text remark."""
    if not stamp or not _LOCK.acquire(blocking=False):
        return None
    try:
        current = lambda: foreground_target() == target
        if not current():
            return None
        capture = _capture_client if stamp[:1] == b"P" else _capture_visible_client
        frame = capture(target, current)
        if frame is not None and (_content_probe(frame) == stamp[1:] or _same_bands(frame, bands)) and current():
            return frame
        return None
    finally:
        _LOCK.release()


def recheck_progress(target: WindowTarget, stamp: bytes) -> str:
    """Reread a still-current progress client at a different OCR scale."""
    frame = matching_frame(target, stamp)
    if frame is None:
        return ""
    gray = ImageOps.grayscale(frame)
    if gray.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) < 122:
        gray = ImageOps.invert(gray)
    ratio = min(.83, 920 / max(frame.size)) if max(frame.size) > 1024 else 1.32
    size = tuple(max(1, round(side * ratio)) for side in frame.size)
    scaled = ImageOps.autocontrast(gray).resize(size, Image.Resampling.LANCZOS).convert("RGB")
    if foreground_target() != target:
        return ""
    text = _recognized_text(_recognize_visual(scaled))
    return text if foreground_target() == target else ""


def observe_window(target: WindowTarget | None = None, *, fresh: bool = False,
                   include_image: bool = False, ready=None, skip_unchanged=None) -> WindowObservation | None:
    """Read the current client or a pinned menu target without persisting the image or text."""
    global _cache
    if sys.platform != "win32" or not _LOCK.acquire(blocking=False):
        return None
    try:
        pinned = target is not None
        if not pinned:
            if ready is not None and not user_present():
                _cache = None
                return None
            target = _active_target()
        if _cache is not None and _cache.target != target:
            _cache = None
        if target is None or (pinned and not target_is_current(target)):
            _cache = None
            return None

        def still_current() -> bool:
            return target_is_current(target) if pinned else _active_target() == target

        def finish(observation: WindowObservation, frame: Image.Image | None) -> WindowObservation | None:
            if pinned and include_image and frame is not None:
                observation = replace(observation, image=local_preview(frame))
            return observation if still_current() else None

        if ready is not None:
            _cache = None
            if pinned or not ready(target) or not still_current():
                return None
            return _ambient_read(target, still_current, skip_unchanged)

        chat = target.app in _CHAT_APPS
        accessible = ""
        if pinned and not chat:
            accessible = _read_window_text(target, pinned=True) or ""
            if not still_current():
                _cache = None
                return None
            if _has_body_text(accessible) and not include_image:
                return _text_observation(target, accessible, "uia")
        prefer_visible = pinned and (chat or include_image)
        visible = _capture_visible_client(target, still_current) if prefer_visible else None
        shot = visible if visible is not None else _capture_client(target, still_current)
        if not still_current():
            _cache = None
            return None
        recognized = None
        fingerprint = ""
        if shot is not None:
            fingerprint = _mean_hash(shot)
            probe = _content_probe(shot)
            if (visible is None and not fresh and _cache is not None and _cache.probe == probe
                    and fingerprint_distance(_cache.observed.fingerprint, fingerprint) <= _CHANGE_THRESHOLD):
                recognized = _cache.observed
            elif lines := _read_visual_frame(shot, chat=chat):
                recognized = _text_observation(target, _recognized_text(lines), "ocr", fingerprint, lines)
                if visible is None:
                    _cache = _CachedObservation(target, probe, recognized)
            if recognized is not None and (not pinned or chat or _has_body_text(recognized.text)):
                observation = finish(recognized, shot)
                if observation is not None:
                    return observation
                _cache = None
                return None
        _cache = None
        if not still_current():
            return None
        if pinned and not prefer_visible:
            if fallback := _capture_visible_client(target, still_current):
                lines = _read_visual_frame(fallback, chat=False)
                text = _recognized_text(lines)
                if text and (recognized is None or _has_body_text(text)):
                    return finish(_text_observation(target, text, "ocr", _mean_hash(fallback), lines), fallback)
        if chat or not pinned:
            accessible = _read_window_text(target, pinned=pinned) or ""
        if not still_current():
            return None
        if _has_body_text(accessible):
            return finish(_text_observation(target, accessible, "uia"), shot)
        if recognized is not None:
            return finish(recognized, shot)
        if accessible:
            return finish(_text_observation(target, accessible, "uia"), shot)
        if shot is not None or target.title:
            return finish(WindowObservation(target.app, target.title, "", target.window, fingerprint, "title"), shot)
        return None
    finally:
        _LOCK.release()
