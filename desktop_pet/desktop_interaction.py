"""Local decisions for the shared desktop pet's window and app interaction."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
from random import uniform
import os
import re
import time
import unicodedata

from . import desktop_screensense, desktop_ufo
from .local_window_reader import LocalWindowReader
from .settings import read_json, write_json


_DEFAULT = {"enabled": True, "auto_launch": True, "launch_mode": "calculator", "allowed_apps": []}
_MODES = {"calculator", "allowlist", "all"}
_STABLE_SECONDS = 4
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
_TERMINALS = {"code.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe", "powershell.exe", "pwsh.exe", "cmd.exe"}
_TEST_TOTAL = re.compile(r"ra\s*n (\d{1,5}) tests? in \d+(?:\s*\.\s*\d+)?\s*s", re.I)
_TEST_FAILURES = re.compile(r"failed \((?:failures|errors)=\d+(?:, (?:failures|errors)=\d+)?\)", re.I)
_EXCEPTION = re.compile(r"(TypeError|ValueError|RuntimeError|SyntaxError|PermissionError|AssertionError|FileNotFoundError): .+")
_CHANGES = re.compile(r"(?:diff --git a/\S+ b/\S+|[+]{3} b/\S+)")
_DOCUMENT_TOOLS = _EDITORS | {"acrord32.exe", "acrobat.exe", "sumatrapdf.exe"}
_BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "vivaldi.exe"}
_DOC_SUBJECTS = (
    (re.compile(r"待办|任务清单|工作计划|进度安排|检查清单"), "这看起来是张清单。哪件事最需要先弄完？"),
    (re.compile(r"会议纪要|会议记录|讨论记录"), "会后再翻这份记录时，我会直接找待办和负责人。"),
    (re.compile(r"教程|使用指南|用户手册|操作说明|安装步骤|配置步骤|getting started", re.I),
     "如果是第一次跟着做，我会先翻翻它的环境要求。"),
    (re.compile(r"对比|测评|评测|实测|实验结果|研究报告"), "对比结果我会先看看是不是在同样的条件下测的。"),
)
_VISIBLE_TOPICS = (
    ("软件授权", re.compile(r"授权|许可证|激活"), re.compile(r"缓存|备份|迁移|到期|恢复|安装|旧授权"),
     "这段在讲软件授权。我会先弄清旧授权还能不能用，再决定动哪些文件。"),
    ("文件迁移", re.compile(r"备份|迁移|导出|复制"), re.compile(r"文件|目录|数据|记录"),
     "这段在讲怎么搬或备份文件。我习惯先留一份原件，再确认新地方能打开。"),
    ("故障排查", re.compile(r"报错|失败|异常|超时|排查"), re.compile(r"版本|启动|服务|连接|复现|日志"),
     "看起来在排查故障。我会先看它出现在什么操作之后，这比光看报错更容易找原因。"),
    ("软件安装", re.compile(r"安装|更新|升级"), re.compile(r"版本|依赖|重启|重装|下载"),
     "这里在说软件的安装或更新。我会先对一下版本，免得跟着另一版的步骤跑。"),
    ("计划安排", re.compile(r"方案|计划|待办|安排"), re.compile(r"这周|今天|明天|下周|完成|负责人"),
     "这里在讨论安排。把最先要做的那件事单拎出来，回来看会省一点时间。"),
    ("画面动作", re.compile(r"动画|分镜|画面"), re.compile(r"节奏|运镜|落脚|镜头|帧|摆臂"),
     "这段在聊画面或动作节奏。我想先看看它是在哪一帧换重心的。"),
    ("出行安排", re.compile(r"车票|车次|订房|行程"), re.compile(r"酒店|出发|到达|提前"),
     "看起来在对行程。我会给换乘或从车站到住处留一点空当。"),
)
_UI_LABEL = re.compile(r"^(?:文件|编辑|查看|设置|帮助|菜单|搜索|返回|消息|通讯录|收藏|打开|关闭)(?:\s|$)")
_UNHELPFUL_READ = re.compile(
    r"只读到了窗口标题|只看到窗口标题|点我.{0,5}再试|无法读取窗口"
    r"|^(?:我)?(?:看到|看见)了?(?:一个|这个)?(?:微信)?(?:聊天窗口|聊天界面)[。！!\s]*$",
)


@dataclass(frozen=True)
class DesktopNudge:
    text: str
    app_id: str | None = None
    source_window: int = 0
    created_at: float = 0.0
    evidence: str = ""
    retryable: bool = False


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


def _visible_reading(window: desktop_screensense.WindowObservation) -> list[dict[str, str]]:
    chat = []
    for line in getattr(window, "visual_lines", ()):
        if line.lane not in {"incoming", "outgoing"}:
            continue
        if text := _usable_text(line.text, 180):
            chat.append({"位置": "对方（左侧）" if line.lane == "incoming" else "当前账号（右侧）", "文字": text})
    if chat:
        return chat
    return [{"文字": line} for line in _usable_text(window.text, 3200).splitlines()]


def _chat_exchange(rows: list[dict[str, str]], *, manual: bool) -> tuple[str, str] | None:
    if not rows or "位置" not in rows[0]:
        return None
    messages = [row["文字"] for row in rows if sum(character.isalnum() for character in row["文字"]) >= 2]
    if not messages:
        return None
    recent = "\n".join(messages[-8:])
    if re.search(r"断魂刀|急跌|暴跌|跌停|砸盘", recent) or "跳水" in recent and re.search(r"完了|坏了|糟了", recent):
        return recent, ("前面还在惊呼突然往下掉，后面已经在说不妙了。这一下挺让人措手不及。"
                        if re.search(r"完了|坏了|糟了|不妙|没了", messages[-1])
                        else "这几句像是在感叹突然往下掉，光看语气都觉得挺猝不及防。")
    if not manual:
        return None
    reply = messages[-1]
    if re.search(r"所以|是说|对吧|是不是|吗[？?]?$|[？?]$", reply):
        return recent, f"最后这句在确认「{reply[:32]}」，这儿像是还等着接一句。"
    if len(messages) >= 2 and re.search(r"哈哈|好笑|笑死|绷不住|乐死", recent):
        return recent, "这几句已经聊到笑点上了，短短几句还来回接得挺快。"
    return recent, f"我跟到了这段对话。最后一句是「{reply[:35]}」。"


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


def _reflection(text: str, title: str, source: str, *, manual: bool, text_origin: str) -> tuple[str, str] | None:
    if expression := _calculation(text):
        return expression, f"我读到了算式「{expression}」。要是想验算，我可以拿计算器对一下。"
    lines = text.splitlines()
    if source in _TERMINALS:
        failed = next((line for line in lines if _TEST_FAILURES.fullmatch(line)), "")
        if failed:
            return failed, "这轮测试跑完了，有没通过的项。先看失败用例的名字，定位起来快一些。"
        for line in lines:
            if match := _EXCEPTION.fullmatch(line):
                return line, f"看到一条 {match[1]} 报错。我会先看它从哪一行开始的。"
        if "OK" in lines:
            for line in lines:
                if match := _TEST_TOTAL.fullmatch(line):
                    return line, f"这轮 {int(match[1])} 个测试跑完了，都通过了。"
        if changes := next((line for line in lines if _CHANGES.fullmatch(line)), ""):
            return changes, "看到一份代码差异。我看这种改动时，会先顺着同一个功能的几个文件一起看。"
    if video := _BILI_TITLE.match(title):
        subject = video[1].strip()
        if len(subject) >= 5:
            return subject, f"你在看「{subject[:48]}」？这个选题挺有意思。"
    if source in _DOCUMENT_TOOLS or source in _BROWSERS:
        subject = re.sub(r"^[*•]\s*", "", title.split(" - ", 1)[0]).strip()
        if 5 <= len(subject) <= 96 and not re.search(r"未命名|无标题|新建|新标签页|untitled|new tab", subject, re.I):
            for pattern, thought in _DOC_SUBJECTS:
                if pattern.search(subject):
                    return subject, f"你在看「{subject[:45]}」呀。{thought}"
            if source in {"excel.exe", "et.exe"} and any(line in {"合计", "汇总", "金额", "总计"} for line in lines):
                return subject, f"你在看「{subject[:45]}」的汇总。对比几项前，我会先看它们用的是不是同一个单位。"
    for topic, subject, detail, thought in _VISIBLE_TOPICS:
        for index, line in enumerate(lines):
            excerpt = line + "\n" + lines[index + 1] if index + 1 < len(lines) else line
            if subject.search(line) and detail.search(excerpt):
                return topic, thought
    if manual and text_origin == "uia":
        candidates = [line for line in lines if 10 <= len(line) <= 260 and not _UI_LABEL.match(line)
                      and sum(char.isalpha() for char in line) >= 8]
        readable = max(candidates, key=lambda line: min(len(line), 42), default="")
        if readable:
            fragment = readable if len(readable) <= 55 else f"{readable[:54]}…"
            return readable, f"看到这一段了：「{fragment}」"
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
        self.reader_path = self.directory / "screen-reader.json"
        self.reader = LocalWindowReader(self.reader_path)
        self._candidate: tuple[int, bytes] | None = None
        self._candidate_since = 0.0
        self._recent_observations: deque[tuple[int, bytes]] = deque(maxlen=12)
        self._next_observation = 0.0

    def close(self) -> None:
        self.reader.close()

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
        local_reading = force and target is not None and self.reader_path.is_file()
        if local_reading:
            window = desktop_screensense.observe_window(target, include_image=True)
        else:
            window = desktop_screensense.observe_window(target) if target else desktop_screensense.observe_window()

        def still_current() -> bool:
            if window is None:
                return False
            return (desktop_screensense.target_is_current(target) if target
                    else desktop_screensense.window_is_current(window.window_id))

        if not still_current():
            self._candidate = None
            return DesktopNudge("我没跟上刚才的窗口。切回去再点我一下，我再看看。", retryable=True) if force else None
        source = window.app.casefold()
        if any(name in source for name in _PRIVATE_APPS) or _PRIVATE.search(window.title):
            self._candidate = None
            return DesktopNudge("这个窗口我先跳过。") if force else None
        rows = _visible_reading(window)
        text = "\n".join(row["文字"] for row in rows)
        reaction = (_chat_exchange(rows, manual=force)
                    or _reflection(text, window.title, source, manual=force, text_origin=window.text_origin))
        if force:
            if local_reading:
                image = getattr(window, "image", None)
                note = self.reader.react(_usable_text(window.title, 80), rows, image, still_current)
                if not still_current():
                    return DesktopNudge("窗口切走了，刚才那段我先收起来。")
                if note and (reply := _usable_text(note, 108)) and not _UNHELPFUL_READ.search(reply):
                    return DesktopNudge(reply)
            if reaction:
                return DesktopNudge(reaction[1])
            heading = _usable_text(window.title, 56)
            if text and heading:
                return DesktopNudge(f"「{heading}」里有几段断开的字，我还拼不成一句可靠的反应。")
            if heading:
                return DesktopNudge(f"我看到「{heading}」了。这次只读到了窗口标题。")
            return DesktopNudge("窗口找到了，这次没有读到可用的内容。")
        choice = (self._pick_app(_usable_text(window.text), source, settings, window.title)
                  if settings["auto_launch"] and time.time() - self._last_launch() >= _LAUNCH_INTERVAL else None)
        if not reaction and not choice:
            self._candidate = None
            return None
        evidence = choice[2] if choice else reaction[0]
        candidate = window.window_id, blake2s(evidence.encode("utf-8"), digest_size=16).digest()
        if self._candidate != candidate:
            self._candidate, self._candidate_since = candidate, now
            return None
        if candidate in self._recent_observations or now - self._candidate_since < _STABLE_SECONDS:
            return None
        self._recent_observations.append(candidate)
        self._next_observation = now + uniform(55, 85)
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
