"""Local decisions for the shared desktop pet's window and app interaction."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
import os
import re
import time
import unicodedata

from . import desktop_lively as lively, desktop_reactions as reactions, desktop_screensense, desktop_ufo
from .desktop_attention import Attention, Impression, RHYTHMS, digest, page_id
from .local_window_reader import LocalWindowReader
from .settings import read_json, write_json


_DEFAULT = {"interaction_rate": "natural", "enabled": True, "auto_launch": True, "launch_mode": "calculator", "allowed_apps": []}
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
    text: str = field(repr=False)
    app_id: str | None = None
    source_window: int = 0
    created_at: float = 0.0
    evidence: str = field(default="", repr=False)
    retryable: bool = False
    reaction: reactions.Reaction | None = None
    page: bytes = field(default=b"", repr=False)
    rate: str = "natural"
    impression: Impression | None = field(default=None, repr=False)


def _settings_values(value: dict) -> dict:
    mode = value.get("launch_mode")
    fields: dict = {**_DEFAULT}
    for key in ("enabled", "auto_launch"):
        if type(value.get(key)) is bool:
            fields[key] = value[key]
    if isinstance(mode, str) and mode in _MODES:
        fields["launch_mode"] = mode
    rate = value.get("interaction_rate")
    if isinstance(rate, str) and rate in RHYTHMS:
        fields["interaction_rate"] = rate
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


def _reading_area(window, rows: list[dict[str, str]], chat: bool) -> str:
    """Keep navigation rails out of the paragraph and private messages out of summaries."""
    if rows and "位置" in rows[0]:
        return "\n".join(item["文字"] for item in rows)
    visual = getattr(window, "visual_lines", ())
    if window.text_origin == "ocr" and visual:
        center = [line.text for line in visual if line.y + line.height > 0.075 and line.y < 0.93
                  and (line.x + line.width > 0.245 or line.width > 0.18) and line.x < 0.88]
        if chat or center:
            return _usable_text("\n".join(center), 2300)
    return "\n".join(item["文字"] for item in rows)


def _chat_material(window, rows: list[dict[str, str]]) -> list[str]:
    if rows and "位置" in rows[0]:
        return reactions.chat_excerpt(rows)
    # Some chat clients expose no left/right lanes. Use only substantial
    # lines in the central message pane, not the contact list or input bar.
    lines = [line.text for line in getattr(window, "visual_lines", ())
             if 0.24 <= line.x < 0.83 and 0.15 < line.y < 0.86 and line.width > 0.075
             and len(re.findall(r"[\u3400-\u9fff]", line.text)) >= 5]
    return reactions.chat_excerpt([{"位置": "正文", "文字": value} for value in lines[-2:]])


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
    def __init__(self, home: Path, host: str, *, identity: Callable[[], dict] | None = None,
                 wait_for_display: bool = False) -> None:
        self._wait_for_display = wait_for_display
        self.host = host
        self.directory = home.parent if home.name == host else home
        self.settings_path = self.directory / "desktop-interaction.json"
        self.launch_path = self.directory / "desktop-launch.json"
        self.guard_path = self.directory / "desktop-launch.lock"
        desktop_reader = self.directory / "desktop-reader.json"
        shared_reader = self.directory / "screen-reader.json"
        self.reader_path = desktop_reader if desktop_reader.is_file() else shared_reader
        self.reader = LocalWindowReader(self.reader_path, fallback=shared_reader if desktop_reader.is_file() else None)
        self._candidate: tuple[bytes, bytes] | None = None
        self._candidate_since = 0.0
        self._attention = Attention()
        self.reading = Event()
        self._identity = identity
        self._ignored: set[tuple[int, int]] = set()
        self._revision = self._observing = 0

    def close(self) -> None:
        self.interrupt()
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
            self.interrupt()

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

    def interrupt(self) -> None:
        """Invalidate in-flight work without waiting for Windows OCR on the UI thread."""
        self._revision += 1

    def ignore(self, target: desktop_screensense.WindowTarget | None) -> None:
        self.interrupt()
        if target is None:
            self._ignored.clear()
        else:
            self._ignored.add((target.window, target.pid))

    def ignored(self, target: desktop_screensense.WindowTarget) -> bool:
        return (target.window, target.pid) in self._ignored

    @property
    def has_ignored(self) -> bool:
        return bool(self._ignored)

    def _suitable(self, app: str, title: str) -> bool:
        return not (any(name in app.casefold() for name in _PRIVATE_APPS) or _PRIVATE.search(title)
                    or reactions.blocked(title))

    def _tone(self) -> str:
        try:
            return reactions.tone_for(self._identity()) if self._identity is not None else ""
        except (OSError, ValueError):
            return ""

    def _manual(self, window, rows, still_current, local: bool) -> DesktopNudge:
        if local:
            image = getattr(window, "image", None)
            note = self.reader.react(_usable_text(window.title, 80), rows, image, still_current)
            if not still_current():
                return DesktopNudge("窗口切走了，刚才那段我先收起来。")
            if note and (reply := _usable_text(note, 108)) and not _UNHELPFUL_READ.search(reply):
                return DesktopNudge(reply)
        text = "\n".join(row["文字"] for row in rows)
        reaction = (_chat_exchange(rows, manual=True) or
                    _reflection(text, window.title, window.app.casefold(), manual=True, text_origin=window.text_origin))
        if reaction:
            return DesktopNudge(reaction[1])
        heading = _usable_text(window.title, 56)
        if text and heading:
            return DesktopNudge(f"「{heading}」里有几段断开的字，我还拼不成一句可靠的反应。")
        if heading:
            return DesktopNudge(f"我看到「{heading}」了。这次只读到了窗口标题。")
        return DesktopNudge("窗口找到了，这次没有读到可用的内容。")

    def _same_body(self, target, stamp: bytes, lines: list[str], still_current, reply: str = "") -> bool:
        # A caret, media player or moving pet can change pixels without changing the paragraph.
        if not still_current():
            return False
        if stamp and desktop_screensense.matching_frame(target, stamp) is not None:
            return still_current()
        if not lines:
            return False
        again = desktop_screensense.observe_window(ready=lambda active: active == target and still_current())
        if (not again or not still_current() or reactions.blocked(again.text)
                or any(reactions.blocked(line.text) for line in getattr(again, "visual_lines", ()))):
            return False
        rows = _visible_reading(again)
        if reactions.is_chat(again.app.casefold(), again.title):
            # A new message takes priority over a reaction to the preceding exchange.
            recent = _chat_material(again, rows)
            return recent == lines or (len(recent) == len(lines) == 2 and
                                       all(a == b or lively.equivalent(a, b) for a, b in zip(lines, recent)))
        fresh = _reading_area(again, rows, False)
        return all(line in fresh for line in lines) or lively.still_readable(lines, fresh, reply)

    def _lively_reaction(self, kind: str, tone: str, now: float) -> reactions.Reaction | None:
        options = lively.variants(kind, self.host, tone)
        return next((r for r in options if not self._attention.seen(b"line/" + digest(r.text), now)), None)

    def _automatic(self, window, rows, target, still_current, settings: dict, now: float) -> DesktopNudge | None:
        app = window.app.casefold()
        page = page_id(target) if target else digest(f"{window.window_id}/{window.title}")
        pace = settings["interaction_rate"]
        chat = reactions.is_chat(app, window.title)
        text = _reading_area(window, rows, chat)
        # App permission is always evaluated by the deterministic, two-read path.
        choice = (self._pick_app(_usable_text(window.text), app, settings, window.title)
                  if settings["auto_launch"] and app in _EDITORS
                  and time.time() - self._last_launch() >= _LAUNCH_INTERVAL else None)
        if choice or target is None:
            evidence = choice[2] if choice else text or window.title
            candidate = (page, digest(evidence))
            if self._candidate != candidate:
                self._candidate, self._candidate_since = candidate, now
                self._attention.recheck(now, _STABLE_SECONDS)
                return None
            if now - self._candidate_since < _STABLE_SECONDS:
                self._attention.recheck(now, 1)
                return None
        else:
            self._candidate = None
        if choice:
            app_id, label, detail = choice
            key = b"launch/" + page + digest(detail)
            if self._attention.seen(key, now) or not still_current():
                return None
            self._attention.remember(key, now, 1800)
            nudge = (f"读到了「{detail}」，我想用计算器核一下。" if app_id == "calculator"
                     else f"窗口里这句提到了{label}，我想打开它帮个忙。")
            return DesktopNudge(nudge, app_id, window.window_id, time.monotonic(), detail,
                                page=page if target else b"")

        cue = reactions.detect(text, chat=chat, terminal=app in _TERMINALS)
        previous = self._attention.previous(page, cue.topic, now) if cue else None
        changed = bool(cue and cue.follows(previous))
        if not self._attention.can_speak(page, now, transition=changed):
            return None
        stamp = getattr(window, "stamp", b"")
        if not stamp and not text:
            self._attention.recheck(now, 5)
        extras = pace == "lively"
        if chat:
            prose = [] if cue else _chat_material(window, rows)
        else:
            prose = [] if cue else reactions.prose(text, ocr=window.text_origin == "ocr")
        # A coding assistant has a chat-shaped window but also hosts substantive work.
        # Keep the privacy rule for every chat: no raw quotes, titles or generated prose.
        scene_text = text if not chat or lively.workbench(app) else "\n".join(prose)
        if extras and not cue and lively.routine(scene_text):
            if stamp:
                self._attention.remember(page + stamp, now, 120)
            return None
        scene = lively.activity(app, scene_text, chat=chat) if extras and not cue else ""
        if chat and not (cue or prose or scene):
            if stamp:
                self._attention.remember(page + stamp, now, 240)
            return None
        heading = ""
        video = _BILI_TITLE.match(window.title) if app in _BROWSERS and not chat else None
        if video:
            heading = video[1].strip()
        elif not chat and (app in _DOCUMENT_TOOLS or app in _BROWSERS):
            section = window.title.split(" - ", 1)[0].strip("*• ")
            if any(pattern.search(section) for pattern, _ in _DOC_SUBJECTS):
                heading = section
        if heading and not reactions.blocked(heading) and len(heading) <= 80 and not _PRIVATE.search(heading):
            if video:
                # A tab title can support a reaction to its subject, not to unseen footage.
                prose = [heading]
            elif not prose and len(heading) >= 6:
                prose = [heading]
        visual = bool(not cue and not chat and not prose and target and stamp and reactions.visual_app(app))
        summary = re.sub(r"[\W\d_]+", "", " ".join(prose).casefold())
        key = (cue.key if cue else digest(summary or heading or (window.fingerprint if visual else text)))
        if (self._attention.seen(b"topic/" + key, now) and not changed
                or summary and not chat and self._attention.overlaps(page, summary, now)):
            if stamp:
                self._attention.remember(page + stamp, now, 480)
            return None
        tone = self._tone()
        reply = None
        if cue:
            reply = reactions.respond(cue, self.host, previous, tone)
        elif scene and (chat or lively.workbench(app) or not prose or scene in {"success", "plan", "compare"}):
            reply = self._lively_reaction(scene, tone, now)
        if (not cue and not reply and target and self.reader_path.is_file() and (prose or visual)
                and still_current() and not self._attention.seen(b"attempt/" + key, now)):
            image = None
            if visual:
                frame = desktop_screensense.matching_frame(target, stamp)
                if frame is None:
                    return None
                image = desktop_screensense.local_preview(frame)
            self.reading.set()
            try:
                if chat:
                    reply = self.reader.aside(prose, None, still_current, host=self.host,
                                              emote_only=True, lively=extras)
                else:
                    reply = self.reader.aside(prose, image, still_current, host=self.host, tone=tone)
            except (OSError, RuntimeError, ValueError):
                reply = None
            finally:
                self.reading.clear()
            if not still_current():
                return None
            if (not (heading and prose == [heading])
                    and not self._same_body(target, stamp, prose, still_current, reply.text if reply else "")):
                self._attention.recheck(now, 5)
                return None
            if not reply:
                self._attention.remember(b"attempt/" + key, now, 90)

        if not cue and not reply and extras and scene:
            reply = self._lively_reaction(scene, tone, now)
        if not reply and heading:
            reply = reactions.title_reaction(heading, video=bool(video), fish=self.host == "deepseekharness")
        if not reply and not chat and not video and not _calculation(text):
            fallback = _reflection(text, "", app, manual=False, text_origin=window.text_origin)
            if fallback:
                reply = reactions.Reaction(fallback[1], "curious", "think")
        if not reply and extras and not cue and not scene and prose:
            kind = lively.fallback("\n".join(prose), chat=chat, app=app)
            reply = self._lively_reaction(kind, tone, now)
        if not still_current() or not self.settings()["enabled"]:
            return None
        if not reply:
            if stamp:
                self._attention.remember(page + stamp, now, 95)
            return None
        if not cue and not chat and tone not in {"quiet", "cool"}:
            reply = reactions.with_invitation(reply, self.host)
        end = time.monotonic()
        if self._attention.seen(b"line/" + digest(reply.text), end):
            return None
        memory = Impression(key, stamp, self._attention.shingles(summary) if not chat and not cue else frozenset(),
                            (cue.topic, cue.kind, cue.value) if cue else None)
        nudge = DesktopNudge(reply.text, source_window=window.window_id, created_at=end,
                             reaction=reply, page=page, rate=pace, impression=memory)
        # Synchronous callers consume the result here. Tk may discard it before painting.
        if not self._wait_for_display:
            self.presented(nudge)
        return nudge

    def presented(self, nudge: DesktopNudge) -> None:
        if nudge.impression is not None:
            self._attention.delivered(nudge.page, nudge.impression, nudge.text, nudge.rate, time.monotonic())

    def observe(self, force: bool = False, target: desktop_screensense.WindowTarget | None = None) -> DesktopNudge | None:
        revision = self._revision
        if revision != self._observing:
            self._attention.reset_window()
            self._candidate = None
            self._observing = revision
        settings = self.settings()
        now = time.monotonic()
        if not settings["enabled"] and not force:
            self.reader.release_idle(after=0)
            return None
        local = force and target is not None and self.reader_path.is_file()
        automatic_target = None
        checked = False

        def ready(active) -> bool:
            nonlocal automatic_target, checked
            checked = True
            if (revision != self._revision or self.ignored(active) or not self._suitable(active.app, active.title)
                    or not desktop_screensense.user_present()):
                self._attention.reset_window()
                self._candidate = None
                return False
            if not self._attention.ready(active, now, settings["interaction_rate"]):
                return False
            automatic_target = active
            return True

        def unchanged(stamp: bytes) -> bool:
            return bool(automatic_target and self._attention.seen(page_id(automatic_target) + stamp, now))

        if local:
            window = desktop_screensense.observe_window(target, include_image=True)
        elif force:
            window = desktop_screensense.observe_window(target) if target else desktop_screensense.observe_window()
        else:
            self.reader.release_idle()
            window = desktop_screensense.observe_window(ready=ready, skip_unchanged=unchanged)

        def still_current() -> bool:
            if window is None or revision != self._revision:
                return False
            if automatic_target:
                return desktop_screensense.foreground_target() == automatic_target and desktop_screensense.user_present()
            return (desktop_screensense.target_is_current(target) if target
                    else desktop_screensense.window_is_current(window.window_id))

        if not still_current():
            if not checked or automatic_target:
                self._candidate = None
                if not checked:
                    self._attention.reset_window()
            return DesktopNudge("我没跟上刚才的窗口。切回去再点我一下，我再看看。", retryable=True) if force else None
        if (not self._suitable(window.app, window.title) or reactions.blocked(window.text)
                or any(reactions.blocked(line.text) for line in getattr(window, "visual_lines", ()))):
            self._candidate = None
            return DesktopNudge("这个窗口我先跳过。") if force else None
        rows = _visible_reading(window)
        if force:
            return self._manual(window, rows, still_current, local)
        return self._automatic(window, rows, automatic_target, still_current, settings, now)

    def finish(self, nudge: DesktopNudge) -> str:
        if (not nudge.app_id or not nudge.evidence or time.monotonic() - nudge.created_at > 12
                or not desktop_screensense.window_is_current(nudge.source_window)):
            return ""
        window = desktop_screensense.observe_window(fresh=True)
        if (not window or window.window_id != nudge.source_window
                or not self._suitable(window.app, window.title) or reactions.blocked(window.text)):
            return ""
        if nudge.page:
            active = desktop_screensense.foreground_target()
            if (not active or page_id(active) != nudge.page or self.ignored(active)
                    or not desktop_screensense.user_present()):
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
