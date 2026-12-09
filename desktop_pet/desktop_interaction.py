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
_EDITORS = {"notepad.exe", "notepad++.exe", "wordpad.exe", "winword.exe", "excel.exe", "wps.exe", "et.exe"}
_NUMBER = r"[-−]?\d{1,6}(?:\.\d{1,6})?"
_CALC_REQUEST = re.compile(r"请?(?:帮我)?(?:验算|计算(?:一下)?|算一下|求结果)")
_CALC = re.compile(
    rf"(?:(?P<request>[\u3400-\u9fff]{{1,8}})\s*[:：]?\s*)?"
    rf"(?P<expression>{_NUMBER}\s*[+×÷*/−-]\s*{_NUMBER})(?P<result>\s*=\s*(?P<question>\?)?)?[。?！!]?"
)
_BILI_TITLE = re.compile(r"^(.+?)(?:\s*[_|｜–—-]\s*|\s+)哔哩哔哩(?:[_\s]|$)", re.I)
_SCREEN_REACTIONS = (
    (re.compile(r"(?:Traceback|\b(?:TypeError|ValueError|RuntimeError|Exception|SyntaxError|PermissionError)\b|错误[:：]|报错[:：])", re.I),
     "我会先顺着这条报错查是哪一步出了问题。"),
    (re.compile(r"(?:\bgit (?:diff|status|log|merge)\b|diff --git|合并冲突)", re.I),
     "像是在对代码改动。我会先挑涉及同一功能的几处一起看。"),
    (re.compile(r"(?:\b(?:pytest|unittest)\b|\b\d+ (?:passed|failed)\b|测试(?:通过|失败))", re.I),
     "这是测试输出。失败项对应的第一条错误通常最值得先看。"),
    (re.compile(r"(?:说明文档|使用教程|操作步骤|安装(?:方法|步骤|指南)|接入指南|配置(?:方法|步骤)|getting started|installation guide)", re.I),
     "像是一段操作说明。真要动手，我会从环境要求和第一步看起。"),
    (re.compile(r"(?:标题|正文|大纲|初稿|草稿|待办(?:事项)?|会议纪要)\s*[:：]|待确认|下一步[:：]", re.I),
     "要是稍后接着做，可以把下一步单独记一行，我每次这样回来看会快一些。"),
    (re.compile(r"(?:研究发现|实测发现|实验结果|测试结果|对比结果)\s*[:：]|(?:有何区别|有什么区别)[？?]?$"),
     "我有点想知道这是在什么条件下测出来的，条件不同的话，结论可能会变。"),
)


@dataclass(frozen=True)
class DesktopNudge:
    text: str
    app_id: str | None = None
    source_window: int = 0
    created_at: float = 0.0
    evidence: str = ""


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
    return "\n".join(filter(None, lines))[:limit]


def _calculation(text: str) -> str:
    for line in text.splitlines():
        match = _CALC.fullmatch(line)
        if not match:
            continue
        request = match.group("request") or ""
        # A visible = ? still carries intent if OCR misreads the preceding Chinese characters.
        if _CALC_REQUEST.fullmatch(request) or match.group("question") or not request and match.group("result"):
            return re.sub(r"\s+", "", match.group("expression"))
    return ""


def _other_app_evidence(text: str, label: str) -> str:
    # Software names in an ordinary page or toolbar are not signs of current work.
    topic = re.escape(label)
    for line in text.splitlines():
        if re.fullmatch(rf"(?:我想用|准备用|需要用)\s*{topic}\s*[^。！？]{{2,52}}[。！]?", line, re.I):
            return line
    return ""


def _reflection(text: str, title: str, source: str, *, manual: bool) -> tuple[str, str] | None:
    if expression := _calculation(text):
        return expression, f"我读到了算式「{expression}」。要是想验算，我可以拿计算器对一下。"
    lines = text.splitlines()
    for pattern, thought in _SCREEN_REACTIONS:
        for line in lines:
            if pattern.search(line):
                return line, f"窗口里这句「{line[:54]}」。{thought}"
    if source in {"excel.exe", "et.exe"}:
        heading = next((line for line in lines if re.search(r"合计|汇总|名称|金额|日期|项目|总计", line)), "")
        if heading:
            return heading, f"表格里读到了「{heading[:54]}」。如果要对比几项，先看它们是不是同一单位。"
    if video := _BILI_TITLE.match(title):
        subject = video[1].strip()
        if len(subject) >= 5:
            return subject, f"你在看「{subject[:52]}」？我有点好奇视频里会怎么讲。"
    if manual:
        readable = next((line for line in lines if len(line) >= 5 and any(char.isalpha() for char in line)), "")
        readable = readable or (lines[0] if lines else "")
        if readable:
            return readable, f"我在窗口里读到了「{readable[:65]}」。"
    return None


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

    def _pick_app(self, text: str, source_app: str, settings: dict, source_title: str = "") -> tuple[str, str, str] | None:
        if source_app not in _EDITORS:
            return None
        apps = desktop_ufo.available_apps({"desktop": settings})
        title_labels = {part.strip().casefold() for part in source_title.split(" - ")}
        if "calculator" in apps and (expression := _calculation(text)):
            return "calculator", apps["calculator"], expression
        source_name = source_app.removesuffix(".exe")
        for app_id, label in apps.items():
            if app_id == "calculator" or not 2 <= len(label) <= 45:
                continue
            if label.casefold() in title_labels or (source_name and source_name in label.casefold()):
                continue
            if evidence := _other_app_evidence(text, label):
                return app_id, label, evidence
        return None

    def observe(self, force: bool = False, target: desktop_screensense.WindowTarget | None = None) -> DesktopNudge | None:
        settings = self.settings()
        now = time.monotonic()
        if not settings["enabled"] and not force:
            return None
        if not force and now < self._next_observation:
            return None
        window = desktop_screensense.observe_window(target) if target else desktop_screensense.observe_window()
        if window is None or not (desktop_screensense.target_is_current(target) if target
                                  else desktop_screensense.window_is_current(window.window_id)):
            self._candidate = None
            return DesktopNudge("我没读到当前窗口。") if force else None
        source = window.app.casefold()
        if any(name in source for name in _PRIVATE_APPS) or _PRIVATE.search(window.title):
            self._candidate = None
            return DesktopNudge("这个窗口我先跳过。") if force else None
        text = _usable_text(window.text)
        reaction = _reflection(text, window.title, source, manual=force)
        if force:
            if reaction:
                return DesktopNudge(reaction[1])
            heading = _usable_text(window.title, 56)
            if heading:
                return DesktopNudge(f"我找到了「{heading}」这个窗口，正文暂时没读到。")
            return DesktopNudge("我找到了这个窗口，暂时没读到里面的文字。")
        choice = (self._pick_app(text, source, settings, window.title)
                  if settings["auto_launch"] and time.time() - self._last_launch() >= _LAUNCH_INTERVAL else None)
        if not reaction and not choice:
            self._candidate = None
            return None
        evidence = choice[2] if choice else reaction[0]
        candidate = window.window_id, blake2s(evidence.encode("utf-8"), digest_size=16).digest()
        if self._candidate != candidate:
            self._candidate, self._candidate_since = candidate, now
            return None
        if self._last_observation == candidate or now - self._candidate_since < _STABLE_SECONDS:
            return None
        self._last_observation = candidate
        self._next_observation = now + _OBSERVATION_INTERVAL
        if choice:
            app_id, label, detail = choice
            nudge = (f"读到了「{detail}」，我想用计算器核一下。" if app_id == "calculator"
                     else f"窗口里这句提到了{label}，我想打开它帮个忙。")
            return DesktopNudge(nudge, app_id, window.window_id, time.monotonic(), detail)
        return DesktopNudge(reaction[1], source_window=window.window_id) if reaction else None

    def finish(self, nudge: DesktopNudge) -> str:
        if (not nudge.app_id or not nudge.evidence or time.monotonic() - nudge.created_at > 12
                or not desktop_screensense.window_is_current(nudge.source_window)):
            return ""
        window = desktop_screensense.observe_window(fresh=True)
        if not window or window.window_id != nudge.source_window or _PRIVATE.search(window.title):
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
            choice = self._pick_app(_usable_text(window.text), window.app.casefold(), settings, window.title)
            if (not choice or choice[0] != nudge.app_id or choice[2] != nudge.evidence
                    or time.monotonic() - nudge.created_at > 12
                    or not desktop_screensense.window_is_current(nudge.source_window)):
                return ""
            try:
                write_json(self.launch_path, {"time": time.time()})
            except OSError:
                return ""
            return (f"我打开{label}啦。" if desktop_ufo.launch_allowed_app(app_settings, nudge.app_id)
                    else f"刚才没能打开{label}。")
