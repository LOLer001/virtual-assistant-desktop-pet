"""ScreenSense's change detection over the active Windows client's in-memory OCR."""

from __future__ import annotations

import base64
import io
import os
import re
import subprocess
import sys
import threading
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
    _PROCESS_IMAGE = _KERNEL32.QueryFullProcessImageNameW
    _PROCESS_IMAGE.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _PROCESS_IMAGE.restype = wintypes.BOOL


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


@dataclass(frozen=True, slots=True)
class _Target:
    window: int
    pid: int
    app: str
    title: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _CachedObservation:
    target: _Target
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


def _active_target() -> _Target | None:
    window = win32gui.GetForegroundWindow()
    if not window_is_current(window):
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
        return _Target(window, pid, app, title)
    except (OSError, pywintypes.error):
        return None


def _capture_client(target: _Target) -> Image.Image | None:
    """Render the target client to a private GDI device context."""
    window = target.window
    if not window_is_current(window):
        return None
    try:
        _, _, width, height = win32gui.GetClientRect(window)
        if width < 24 or height < 24 or width * height > 16_000_000:
            return None
        # Probe responsiveness before invoking synchronous PrintWindow on a background thread.
        win32gui.SendMessageTimeout(window, win32con.WM_NULL, 0, 0, win32con.SMTO_ABORTIFHUNG, 180)
        window_dc = win32gui.GetDC(window)
        try:
            screen = win32ui.CreateDCFromHandle(window_dc)
            memory = screen.CreateCompatibleDC()
            try:
                bitmap = win32ui.CreateBitmap()
                bitmap.CreateCompatibleBitmap(screen, width, height)
                previous = memory.SelectObject(bitmap)
                try:
                    # PW_CLIENTONLY | PW_RENDERFULLCONTENT. No desktop BitBlt fallback.
                    memory.PatBlt((0, 0), (width, height), win32con.BLACKNESS)
                    if not (_PRINT_WINDOW(window, memory.GetSafeHdc(), 3)
                            or _PRINT_WINDOW(window, memory.GetSafeHdc(), 1)):
                        return None
                    pixels = bitmap.GetBitmapBits(True)
                    frame = Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX", 0, 1)
                finally:
                    memory.SelectObject(previous)
                    win32gui.DeleteObject(bitmap.GetHandle())
            finally:
                memory.DeleteDC()
        finally:
            win32gui.ReleaseDC(window, window_dc)
    except (OSError, ValueError, RuntimeError, pywintypes.error, win32ui.error):
        return None
    frame.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    return frame if any(low != high for low, high in frame.getextrema()) else None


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


def _recognize(frame: Image.Image) -> str | None:
    with io.BytesIO() as buffer:
        frame.save(buffer, format="PNG")
        data = base64.b64encode(buffer.getvalue())
    command = base64.b64encode(_OCR_SCRIPT.encode("utf-16-le")).decode("ascii")
    powershell = Path(win32api.GetSystemDirectory()) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        run = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _clean_text(run.stdout.decode("utf-8", errors="replace"), _OCR_LIMIT) if run.returncode == 0 else None


def observe_window() -> WindowObservation | None:
    """Observe the active local client. Call from a worker thread, with no screenshot persisted."""
    global _cache
    if sys.platform != "win32" or not _LOCK.acquire(blocking=False):
        return None
    try:
        target = _active_target()
        if _cache is not None and _cache.target != target:
            _cache = None
        if target is None:
            return None
        shot = _capture_client(target)
        if shot is None or _active_target() != target:
            _cache = None
            return None
        fingerprint = _mean_hash(shot)
        probe = _content_probe(shot)
        if (_cache is not None and _cache.probe == probe
                and fingerprint_distance(_cache.observed.fingerprint, fingerprint) <= _CHANGE_THRESHOLD):
            return _cache.observed
        recognized = _recognize(shot)
        if recognized is None or _active_target() != target:
            _cache = None
            return None
        observed = WindowObservation(target.app, target.title, recognized, target.window, fingerprint)
        _cache = _CachedObservation(target, probe, observed)
        return observed
    finally:
        _LOCK.release()
