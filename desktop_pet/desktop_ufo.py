"""Launch locally approved Windows applications through UFO²'s narrow launcher.

The launch path is adapted from Microsoft's MIT-licensed CommandLineExecutor
at eae3c0a8d168c47cb10df0652e293e092eda1078,
ufo/client/mcp/local_servers/cli_mcp_server.py. See vendor_ufo_LICENSE.txt.
This adapter substitutes trusted catalog IDs for command strings and hands a
single absolute executable to Popen with the shell disabled.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from time import monotonic

from .settings import SECRET_KEYS


_BUILTINS = {"calculator": ("计算器", "calc.exe"), "notepad": ("记事本", "notepad.exe"),
             "paint": ("画图", "mspaint.exe")}
_PACKAGED_BUILTINS = {"microsoft.windowscalculator": "calculator", "microsoft.windowsnotepad": "notepad",
                      "microsoft.paint": "paint"}
_BLOCKED = frozenset({
    "bash", "cmd", "conhost", "control", "cscript", "dism", "explorer", "git-bash", "mmc", "mshta",
    "msiexec", "mstsc", "openconsole", "powershell", "powershell_ise", "pwsh", "py", "python", "pythonw", "reg", "regedit",
    "regsvr32", "rundll32", "schtasks", "sfc", "sh", "ssh", "taskmgr", "winget", "wscript", "wsl", "wt",
})
_BLOCKED_PACKAGES = frozenset({"microsoft.desktopappinstaller", "microsoft.windowsterminal",
                               "microsoft.windowsterminalpreview", "windows.immersivecontrolpanel"})
_PACKAGED_ID = re.compile(r"([a-z0-9][a-z0-9.-]{1,80})_[a-z0-9]{13}![a-z0-9._-]{1,64}", re.IGNORECASE)
_DRIVE_FIXED = 3
_SLGP_RAWPATH = 4


@dataclass(frozen=True)
class _Application:
    name: str
    executable: Path | None = None
    package_id: str = ""


def _local_path(value: str) -> Path | None:
    """Accept ordinary fixed-drive paths. Walk ancestors before resolving links."""
    try:
        import pywintypes
        import win32file
    except ImportError:
        return None
    try:
        target = Path(os.path.normpath(os.path.expandvars(value)))
        if not target.is_absolute() or not re.fullmatch(r"[A-Za-z]:", target.drive):
            return None
        if win32file.GetDriveType(target.anchor) != _DRIVE_FIXED:
            return None
        for part in (*reversed(target.parents), target):
            attrs = part.stat(follow_symlinks=False).st_file_attributes
            if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
        return target.resolve(strict=True)
    except (OSError, RuntimeError, ValueError, pywintypes.error):
        return None


def _blocked_name(stem: str) -> bool:
    stem = stem.casefold()
    return (stem in _BLOCKED
            or re.fullmatch(r"pythonw?\d+(?:\.\d+)*|unins\d*|setup|install(?:er)?|update(?:r)?", stem) is not None
            or any(word in stem for word in ("uninstall", "un-installer", "removeapp")))


def _local_executable(value: str) -> Path | None:
    path = Path(value)
    if path.suffix.casefold() != ".exe" or _blocked_name(path.stem):
        return None
    try:
        path = _local_path(value)
        return path if path and path.is_file() and not _blocked_name(path.stem) else None
    except OSError:
        return None


def _builtins() -> dict[str, _Application]:
    if sys.platform != "win32":
        return {}
    try:
        import win32api

        system_dir = Path(win32api.GetSystemDirectory())
    except (ImportError, OSError):
        return {}
    return {app_id: _Application(label, executable) for app_id, (label, filename) in _BUILTINS.items()
            if (executable := _local_executable(str(system_dir / filename))) is not None}


def _shortcut_files(folder: Path, *, recurse: bool):
    for directory, subdirs, files in os.walk(folder, followlinks=False):
        parent = Path(directory)
        subdirs[:] = [child for child in subdirs if recurse and child.casefold() != "startup"
                      and _local_path(str(parent / child)) is not None]
        for name in sorted(files, key=str.casefold):
            if not name.casefold().endswith(".lnk"):
                continue
            path = _local_path(str(parent / name))
            if path is not None:
                yield path


def _shortcut_apps():
    try:
        import pythoncom
        from win32com.shell import shell, shellcon
    except ImportError:
        return

    try:
        pythoncom.CoInitialize()
    except pythoncom.com_error:
        return
    try:
        folders = ((shellcon.CSIDL_PROGRAMS, True), (shellcon.CSIDL_COMMON_PROGRAMS, True),
                   (shellcon.CSIDL_DESKTOPDIRECTORY, False), (shellcon.CSIDL_COMMON_DESKTOPDIRECTORY, False))
        for folder, recurse in folders:
            try:
                root = _local_path(shell.SHGetFolderPath(0, folder, None, 0))
            except pythoncom.com_error:
                continue
            if root is None:
                continue
            for shortcut in _shortcut_files(root, recurse=recurse):
                if re.search(r"\b(?:uninstall|remove|repair)\b|卸载", shortcut.stem, re.IGNORECASE):
                    continue
                try:
                    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                                      pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
                    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(shortcut))
                    # Read only the executable. Shortcut arguments and verbs are never inherited.
                    path = link.GetPath(_SLGP_RAWPATH)
                    target = _local_executable(path[0]) if path and isinstance(path[0], str) else None
                except (pythoncom.com_error, OSError, ValueError):
                    continue
                if target:
                    yield _Application(" ".join(shortcut.stem.split())[:64] or target.stem, target)
    finally:
        pythoncom.CoUninitialize()


def _package_family(app_id: str) -> str:
    match = _PACKAGED_ID.fullmatch(app_id)
    family = match[1].casefold() if match else ""
    return "" if family in _BLOCKED_PACKAGES else family


def _packaged_apps():
    try:
        import pythoncom
        from win32com.client import Dispatch
    except ImportError:
        return

    try:
        pythoncom.CoInitialize()
    except pythoncom.com_error:
        return
    try:
        # Microsoft documents the AppsFolder namespace as the current user's registered app catalog.
        for item in Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items():
            try:
                app_id = item.ExtendedProperty("System.AppUserModel.ID")
                if isinstance(app_id, str) and app_id == item.Path and _package_family(app_id):
                    label = " ".join((item.Name or "").split())[:64]
                    if label:
                        yield _Application(label, package_id=app_id)
            except pythoncom.com_error:
                continue
    except (AttributeError, pythoncom.com_error):
        return
    finally:
        pythoncom.CoUninitialize()


def _activate_registered_app(package_id: str) -> bool:
    """Activate a Windows-registered Store app without a shell verb or arguments."""
    if sys.platform != "win32" or not _package_family(package_id):
        return False
    import ctypes
    from ctypes import wintypes
    from uuid import UUID

    try:
        import pythoncom
    except ImportError:
        return False
    try:
        pythoncom.CoInitialize()
    except pythoncom.com_error:
        return False
    try:
        ole32 = ctypes.WinDLL("ole32")
        guid = ctypes.c_ubyte * 16
        clsid = guid.from_buffer_copy(UUID("45ba127d-10a8-46ea-8ab7-56ea9078943c").bytes_le)
        iid = guid.from_buffer_copy(UUID("2e941141-7f97-4756-ba1d-9decde894a3d").bytes_le)
        instance = ctypes.c_void_p()
        create = ole32.CoCreateInstance
        create.argtypes = [ctypes.POINTER(guid), ctypes.c_void_p, wintypes.DWORD,
                           ctypes.POINTER(guid), ctypes.POINTER(ctypes.c_void_p)]
        create.restype = ctypes.c_long
        result = create(ctypes.byref(clsid), None, pythoncom.CLSCTX_LOCAL_SERVER,
                        ctypes.byref(iid), ctypes.byref(instance))
        if result < 0 or not instance:
            return False

        table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(table[2])
        try:
            activate = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))(table[3])
            # AO_NOERRORUI avoids an OS dialog when a registration has gone stale.
            return activate(instance, package_id, None, 2, ctypes.byref(wintypes.DWORD())) == 0
        finally:
            release(instance)
    except (OSError, ValueError):
        return False
    finally:
        pythoncom.CoUninitialize()


@lru_cache(maxsize=1)
def _installed_apps(_time_bucket: int) -> dict[str, _Application]:
    apps = _builtins()
    if sys.platform != "win32":
        return apps
    seen = {entry.executable for entry in apps.values()}
    for entry in _shortcut_apps():
        if entry.executable in seen:
            continue
        seen.add(entry.executable)
        digest = hashlib.sha256(str(entry.executable).casefold().encode()).hexdigest()[:24]
        apps[f"app_{digest}"] = entry
    for entry in _packaged_apps():
        builtin_id = _PACKAGED_BUILTINS.get(_package_family(entry.package_id))
        if builtin_id:
            apps.setdefault(builtin_id, _Application(_BUILTINS[builtin_id][0], package_id=entry.package_id))
        else:
            digest = hashlib.sha256(entry.package_id.casefold().encode()).hexdigest()[:24]
            apps[f"app_{digest}"] = entry
    return apps


def _catalog() -> dict[str, _Application]:
    return _installed_apps(int(monotonic() // 60))


def app_catalog() -> dict[str, str]:
    """List selectable IDs and display names for the local settings UI."""
    return {app_id: entry.name for app_id, entry in _catalog().items()}


def _approved_apps(settings: dict) -> dict[str, _Application]:
    desktop = settings.get("desktop", {})
    if not isinstance(desktop, dict):
        return {}
    mode = desktop.get("launch_mode", "calculator")
    if mode == "calculator":
        app = _builtins().get("calculator") or _catalog().get("calculator")
        return {"calculator": app} if app is not None else {}
    if mode == "all":
        return _catalog()
    selected = desktop.get("allowed_apps")
    if mode != "allowlist" or not isinstance(selected, list):
        return {}
    selected_ids = {app_id for app_id in selected if isinstance(app_id, str)}
    return {app_id: entry for app_id, entry in _catalog().items() if app_id in selected_ids}


def available_apps(settings: dict) -> dict[str, str]:
    """Expose only approved IDs and labels, without executable paths."""
    return {app_id: entry.name for app_id, entry in _approved_apps(settings).items()}


def launch_allowed_app(settings: dict, app_id: str) -> bool:
    """Revalidate the approval and executable, then launch with no arguments."""
    if type(app_id) is not str:
        return False
    entry = _approved_apps(settings).get(app_id)
    if entry is None:
        return False
    if entry.package_id:
        return _activate_registered_app(entry.package_id)
    if entry.executable is None or _local_executable(str(entry.executable)) != entry.executable:
        return False
    try:
        # UFO² CommandLineExecutor: one application and shell=False.
        env = {name: value for name, value in os.environ.items() if name.upper() not in SECRET_KEYS}
        subprocess.Popen([str(entry.executable)], cwd=entry.executable.parent, env=env, shell=False)
    except (OSError, ValueError):
        return False
    return True
