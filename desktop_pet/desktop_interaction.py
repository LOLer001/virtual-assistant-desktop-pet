"""Local decisions for the shared desktop pet's window and app interaction."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
import os
import re
import time
import unicodedata

from . import desktop_screensense, desktop_ufo
from .settings import read_json, write_json


_DEFAULT = {"enabled": True, "auto_launch": True, "launch_mode": "calculator", "allowed_apps": []}
_MODES = {"calculator", "allowlist", "all"}
_STABLE_SECONDS = 4
_OBSERVATION_INTERVAL = 35
_LAUNCH_INTERVAL = 300
_PRIVATE = re.compile(
    r"密码|口令|验证码|手机号|信用卡|银行卡|登录|身份验证|密钥|访问令牌|剪贴板|"
    r"password|passcode|credential|secret|verification code|api[ _-]?key|bearer\s|token\s*[:=]"
    r"|sign[ -]?in|log[ -]?in|[\w.+-]+@[\w.-]+\.\w+|https?://|sk-[a-z0-9_-]{8,}|\b\d{7,}\b",
    re.I,
)
_PRIVATE_APPS = ("1password", "bitwarden", "keepass", "logonui", "credentialuibroker", "lockapp")
_CALC = re.compile(r"(?<![\d./-])\d{1,6}(?:[.,]\d+)?\s*[+×÷*/−xX-]\s*\d{1,6}(?:[.,]\d+)?(?![\d./-])")
_LAUNCH_SUBJECTS = {
    "calculator": re.compile(r"验算|计算器|估算|换算|计算一下|calculator|arithmetic", re.I),
    "notepad": re.compile(r"待办|草稿|便签|随手记|记事本|note[- ]taking|notepad", re.I),
    "paint": re.compile(r"画图|配色|涂鸦|草图|画布|mspaint|drawing|sketch", re.I),
}


@dataclass(frozen=True)
class DesktopNudge:
    text: str
    app_id: str | None = None
    source_window: int = 0
    created_at: float = 0.0


def _settings_values(value: dict) -> dict:
    mode = value.get("launch_mode")
    fields: dict = {**_DEFAULT}
    for key in ("enabled", "auto_launch"):
        if type(value.get(key)) is bool:
            fields[key] = value[key]
    if isinstance(mode, str) and mode in _MODES:
        fields["launch_mode"] = mode
    ids = value.get("allowed_apps")
    if isinstance(ids, list):
        fields["allowed_apps"] = list(dict.fromkeys(app_id for app_id in ids[:1024]
                                                     if isinstance(app_id, str) and 1 <= len(app_id) <= 160))
    return fields


def _usable_text(value: str, limit: int = 900) -> str:
    normalized = unicodedata.normalize("NFKC", value[:4000])
    lines = [" ".join(line.split()) for line in normalized.splitlines() if not _PRIVATE.search(line)]
    return " ".join(filter(None, lines))[:limit]


@contextmanager
def _launch_guard(path: Path):
    if os.name != "nt":
        yield False
        return
    import msvcrt

    try:
        handle = path.open("a+b")
    except OSError:
        yield False
        return
    with handle:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


class DesktopInteraction:
    def __init__(self, home: Path, host: str) -> None:
        self.host = host
        self.directory = home.parent if home.name == host else home
        self.settings_path = self.directory / "desktop-interaction.json"
        self.launch_path = self.directory / "desktop-launch.json"
        self.guard_path = self.directory / "desktop-launch.lock"
        self._candidate: tuple[int, bytes] | None = None
        self._candidate_since = 0.0
        self._last_observation: tuple[int, bytes] | None = None
        self._next_observation = 0.0

    def settings(self) -> dict:
        try:
            return _settings_values(read_json(self.settings_path))
        except FileNotFoundError:
            return _settings_values({})
        except (OSError, ValueError):
            return {**_DEFAULT, "enabled": False, "auto_launch": False, "allowed_apps": []}

    def configure(self, **updates) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with _launch_guard(self.guard_path) as acquired:
            if not acquired and os.name == "nt":
                raise OSError("桌宠正在更新应用权限，请稍后重试")
            write_json(self.settings_path, _settings_values({**self.settings(), **updates}))

    def app_catalog(self) -> dict[str, str]:
        return desktop_ufo.app_catalog()

    def _last_launch(self) -> float:
        try:
            value = read_json(self.launch_path).get("time")
        except (OSError, ValueError):
            return 0.0
        return float(value) if type(value) in (int, float) else 0.0

    def _pick_app(self, text: str, source_app: str, settings: dict, source_title: str = "") -> tuple[str, str] | None:
        apps = desktop_ufo.available_apps({"desktop": settings})
        title_labels = {part.strip().casefold() for part in source_title.split(" - ")}
        for app_id, pattern in _LAUNCH_SUBJECTS.items():
            if app_id in apps and (pattern.search(text) or (app_id == "calculator" and _CALC.search(text))):
                if (apps[app_id].casefold() not in title_labels and app_id not in source_app
                        and not (app_id == "calculator" and "calc" in source_app)):
                    return app_id, apps[app_id]
        source_name = source_app.removesuffix(".exe")
        for app_id, label in apps.items():
            if app_id in _LAUNCH_SUBJECTS or not 3 <= len(label) <= 45:
                continue
            if label.casefold() in title_labels or (source_name and source_name in label.casefold()):
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(label)}(?![a-z0-9])", text, re.I):
                return app_id, label
        return None

    def observe(self, force: bool = False) -> DesktopNudge | None:
        settings = self.settings()
        now = time.monotonic()
        if not settings["enabled"] and not force:
            return None
        if not force and now < self._next_observation:
            return None
        window = desktop_screensense.observe_window()
        if window is None or not desktop_screensense.window_is_current(window.window_id):
            self._candidate = None
            return DesktopNudge("我没读到当前窗口。") if force else None
        source = window.app.casefold()
        if any(name in source for name in _PRIVATE_APPS) or _PRIVATE.search(window.title):
            self._candidate = None
            return DesktopNudge("这个窗口我先跳过。") if force else None
        text = _usable_text(window.text)
        if not text:
            self._candidate = None
            return DesktopNudge("我看到窗口了，暂时没读到里面的文字。") if force else None
        if force:
            match = _CALC.search(text)
            quote = match.group(0).strip() if match else text[:40].strip()
            return DesktopNudge(f"我看到这里写着「{quote}」。")
        candidate = window.window_id, blake2s(text.encode("utf-8"), digest_size=16).digest()
        if self._candidate != candidate:
            self._candidate, self._candidate_since = candidate, now
            return None
        if self._last_observation == candidate or now - self._candidate_since < _STABLE_SECONDS:
            return None
        self._last_observation = candidate
        self._next_observation = now + _OBSERVATION_INTERVAL
        if settings["auto_launch"] and time.time() - self._last_launch() >= _LAUNCH_INTERVAL:
            choice = self._pick_app(text, source, settings, window.title)
            if choice:
                app_id, label = choice
                if app_id == "calculator":
                    nudge = ("这儿在核算，我想用计算器算算。" if self.host == "deepseekharness"
                             else "我来打开计算器，把这个数核一下。")
                else:
                    nudge = (f"咦，这里用{label}好像挺合适，我想打开看看。" if self.host == "deepseekharness"
                             else f"这儿可以用{label}。我想打开看一眼。")
                return DesktopNudge(nudge, app_id, window.window_id, time.monotonic())
        if _CALC.search(text):
            nudge = "这个算式有点意思，我想看看结果。" if self.host == "deepseekharness" else "我看到一个算式，想核一下结果。"
        elif _LAUNCH_SUBJECTS["paint"].search(text):
            nudge = "咦，这儿在聊配色？我想看看会画成什么样。" if self.host == "deepseekharness" else "我想看看这张草图最后会用什么配色。"
        elif _LAUNCH_SUBJECTS["notepad"].search(text):
            nudge = "好奇这份草稿写到哪儿了，我瞄一眼。" if self.host == "deepseekharness" else "看到了草稿，我想看看接下来要写什么。"
        else:
            nudge = ("刚刚屏幕换了内容，我想看看你在忙什么。" if self.host == "deepseekharness"
                     else "我看到窗口里的内容变了，有点好奇你在忙什么。")
        return DesktopNudge(nudge)

    def finish(self, nudge: DesktopNudge) -> str:
        if not nudge.app_id or time.monotonic() - nudge.created_at > 12:
            return ""
        with _launch_guard(self.guard_path) as acquired:
            if not acquired or not desktop_screensense.window_is_current(nudge.source_window):
                return ""
            settings = self.settings()
            app_settings = {"desktop": settings}
            if not settings["enabled"] or not settings["auto_launch"]:
                return ""
            apps = desktop_ufo.available_apps(app_settings)
            label = apps.get(nudge.app_id)
            if not label or time.time() - self._last_launch() < _LAUNCH_INTERVAL:
                return ""
            try:
                write_json(self.launch_path, {"time": time.time()})
            except OSError:
                return ""
            return (f"我打开{label}啦。" if desktop_ufo.launch_allowed_app(app_settings, nudge.app_id)
                    else f"刚才没能打开{label}。")
