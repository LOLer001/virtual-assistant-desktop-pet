"""ScreenSense's change detection over the active Windows client's local text and OCR."""

from __future__ import annotations

import base64
import io
import os
import re
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import blake2s
from pathlib import Path

from PIL import Image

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
    _DWM_ATTRIBUTE = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
    _DWM_ATTRIBUTE.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    _DWM_ATTRIBUTE.restype = wintypes.LONG


_PRIVATE_APPS = {"lockapp.exe", "logonui.exe", "consent.exe", "credentialuibroker.exe", "authhost.exe"}
_OWN_TITLES = {"虚拟助手桌宠", "大肥鱼桌宠", "白龙娘桌宠"}
_HAN_SPACES = re.compile(r"(?<=[\u3400-\u9fff，。！？、：]) +(?=[\u3400-\u9fff，。！？、：])")
_OCR_LIMIT = 1400
_CHANGE_THRESHOLD = 6
_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class WindowObservation:
    app: str
    title: str = field(repr=False)
    text: str = field(repr=False)
    window_id: int
    fingerprint: str
    text_origin: str = "ocr"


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
        if title in _OWN_TITLES or win32gui.GetClassName(window) in {"Progman", "WorkerW", "Shell_TrayWnd"}:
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


def _trim_overlap(box: tuple[int, int, int, int], obstacle: tuple[int, int, int, int]):
    overlap = _box_intersection(box, obstacle)
    if overlap is None:
        return box
    left, top, right, bottom = box
    cut_left, cut_top, cut_right, cut_bottom = overlap
    visible = ((left, top, cut_left, bottom), (cut_right, top, right, bottom),
               (left, top, right, cut_top), (left, cut_bottom, right, bottom))
    return max((part for part in visible if part[2] - part[0] >= 24 and part[3] - part[1] >= 24),
               key=lambda part: (part[2] - part[0]) * (part[3] - part[1]), default=None)


def _visible_client_box(window: int):
    style = win32gui.GetWindowLong(window, win32con.GWL_EXSTYLE)
    if style & win32con.WS_EX_LAYERED:
        return None
    left, top, right, bottom = _client_box(window)
    monitor = win32api.MonitorFromWindow(window, win32con.MONITOR_DEFAULTTONEAREST)
    box = _box_intersection((left + 8, top + 8, right - 8, bottom - 8), win32api.GetMonitorInfo(monitor)["Monitor"])
    covering = window
    for _ in range(160):
        if box is None:
            return None
        covering = win32gui.GetWindow(covering, win32con.GW_HWNDPREV)
        if not covering:
            break
        if win32gui.IsWindowVisible(covering) and not win32gui.IsIconic(covering):
            cloaked = wintypes.DWORD()
            if _DWM_ATTRIBUTE(covering, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                continue
            # Trim the full covering bounds, including the invisible resize border.
            box = _trim_overlap(box, win32gui.GetWindowRect(covering))
    else:
        return None
    left, top, right, bottom = box
    points = ((left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1),
              ((left + right) // 2, (top + bottom) // 2))
    return box if all(win32gui.GetAncestor(win32gui.WindowFromPoint(point), win32con.GA_ROOT) == window
                      for point in points) else None


def _capture_visible_client(target: WindowTarget, still_current) -> Image.Image | None:
    """For manual reads, copy only one unoccluded rectangle inside the foreground client."""
    try:
        with _physical_coordinates():
            if not window_is_current(target.window) or (box := _visible_client_box(target.window)) is None:
                return None
            left, top, right, bottom = box
            width, height = right - left, bottom - top

            def paint(memory, screen):
                memory.BitBlt((0, 0), (width, height), screen, (left, top), win32con.SRCCOPY)
                return True

            shot = _render_gdi(0, width, height, paint, max_side=1800)
            if (window_is_current(target.window) and still_current()
                    and _visible_client_box(target.window) == box):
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
$bytes = [Convert]::FromBase64String([Console]::In.ReadToEnd())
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
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        if ($null -eq $engine) { exit 2 }
        $result = Read-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        [Console]::WriteLine(($result.Lines | ForEach-Object { $_.Text }) -join "`n")
    } finally { $bitmap.Dispose() }
} finally {
    $writer.Dispose()
    $stream.Dispose()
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


def _powershell_text(script: str, data: bytes, timeout: int) -> str | None:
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
    return _clean_text(run.stdout.decode("utf-8", errors="replace"), _OCR_LIMIT) if run.returncode == 0 else None


def _recognize(frame: Image.Image) -> str | None:
    with io.BytesIO() as buffer:
        frame.save(buffer, format="PNG")
        return _powershell_text(_OCR_SCRIPT, base64.b64encode(buffer.getvalue()), timeout=8)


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
    return _powershell_text(_UIA_SCRIPT, data, timeout=4)


def _has_body_text(text: str | None) -> bool:
    return bool(text and any(len(re.findall(r"[\u3400-\u9fff]", line)) >= 9
                             or len(re.findall(r"[A-Za-z]{2,}", line)) >= 3
                             for line in text.splitlines()))


def _text_observation(target: WindowTarget, text: str, origin: str, fingerprint: str = "") -> WindowObservation:
    return WindowObservation(target.app, target.title, text, target.window,
                             fingerprint or blake2s(text.encode("utf-8"), digest_size=8).hexdigest(), origin)


def observe_window(target: WindowTarget | None = None, *, fresh: bool = False) -> WindowObservation | None:
    """Read the current client or a pinned menu target without persisting the image or text."""
    global _cache
    if sys.platform != "win32" or not _LOCK.acquire(blocking=False):
        return None
    try:
        pinned = target is not None
        if not pinned:
            target = _active_target()
        if _cache is not None and _cache.target != target:
            _cache = None
        if target is None or (pinned and not target_is_current(target)):
            _cache = None
            return None

        def still_current() -> bool:
            return target_is_current(target) if pinned else _active_target() == target

        accessible = ""
        if pinned:
            accessible = _read_window_text(target, pinned=True) or ""
            if not still_current():
                _cache = None
                return None
            if _has_body_text(accessible):
                return _text_observation(target, accessible, "uia")
        shot = _capture_client(target, still_current)
        if not still_current():
            _cache = None
            return None
        recognized = None
        fingerprint = ""
        if shot is not None:
            fingerprint = _mean_hash(shot)
            probe = _content_probe(shot)
            if (not fresh and _cache is not None and _cache.probe == probe
                    and fingerprint_distance(_cache.observed.fingerprint, fingerprint) <= _CHANGE_THRESHOLD):
                recognized = _cache.observed
            elif text := _recognize(shot):
                recognized = _text_observation(target, text, "ocr", fingerprint)
                _cache = _CachedObservation(target, probe, recognized)
            if recognized is not None and (not pinned or _has_body_text(recognized.text)):
                if still_current():
                    return recognized
                _cache = None
                return None
        _cache = None
        if not still_current():
            return None
        if pinned:
            if visible := _capture_visible_client(target, still_current):
                text = _recognize(visible)
                if not still_current():
                    return None
                if text and (recognized is None or _has_body_text(text)):
                    return _text_observation(target, text, "ocr", _mean_hash(visible))
        else:
            accessible = _read_window_text(target, pinned=False) or ""
        if not still_current():
            return None
        if recognized is not None:
            return recognized
        if accessible:
            return _text_observation(target, accessible, "uia")
        if shot is not None or target.title:
            return WindowObservation(target.app, target.title, "", target.window, fingerprint, "title")
        return None
    finally:
        _LOCK.release()
