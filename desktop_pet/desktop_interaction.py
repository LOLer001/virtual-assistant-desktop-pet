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

from . import desktop_context as context, desktop_dialogue as dialogue, desktop_lively as lively
from . import desktop_reactions as reactions, desktop_screensense, desktop_ufo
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
    anchor: bytes = field(default=b"", repr=False)
    semantic: bool = False
    support: tuple[bytes, ...] = field(default=(), repr=False)
    passage: bytes = field(default=b"", repr=False)
    reference: bytes = field(default=b"", repr=False)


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
        # Keep short lines aligned with the main column. A list narrow enough
        # to miss the center can still be the entire document. In both paths
        # consume verified OCR lines, never fall back to the uncorrected copy.
        body = [line for line in visual if line.y + line.height > 0.075 and line.y < 0.93 and line.x < 0.88]
        if chat:
            center = [line for line in body if line.x + line.width > 0.245 or line.width > 0.18]
        else:
            wide = [line for line in body if line.x + line.width > 0.245 or line.width > 0.18]
            start = min((line.x for line in wide), default=0.0)
            center = [line for line in body if line in wide or abs(line.x - start) <= .055 or not wide]
        return _usable_text("\n".join(line.text for line in center), 2300)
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


def _dialogue_turns(window, rows) -> tuple[list[str], tuple[str, ...]]:
    app = window.app.casefold()
    if reactions.is_chat(app, window.title) and not lively.workbench(app):
        turns = dialogue.chat_turns(window, rows)
        return [t.text for t in turns], tuple(t.speaker for t in turns)
    if (lively.workbench(app) and window.text_origin == "ocr"
            and getattr(window, "visual_lines", ())):
        lines = [_usable_text(line, 240) if not _PRIVATE.search(line) else "已隐藏"
                 for line in dialogue.work_lines(window.visual_lines)]
    else:
        lines = _reading_area(window, rows, True).splitlines()
    material = dialogue.excerpt(lines, private=False)
    return material, ("body",) * len(material)


def _dialogue_lines(window, rows) -> list[str]:
    return _dialogue_turns(window, rows)[0]


def _support(text: str, reply: str) -> tuple[bytes, ...]:
    """Keep only digests of visible clauses that support a public passage."""
    clauses = []
    for part in re.split(r"[。？！!?\n]", text):
        if (len(part) >= 7 and any(term in reply for term in re.findall(r"(?=([一-鿿]{2}))", part)
                                   if not re.search(r"[我你他这在的有个着是也了和]", term))):
            clauses.append(digest(re.sub(r"[\s，,]", "", part)))
    return tuple(clauses[-3:])


def _passage_id(lines: list[str]) -> bytes:
    """Identify the whole selected passage, independently of line wrap and navigation."""
    normalized = unicodedata.normalize("NFKC", "".join(lines))
    content = re.sub(r"\s+", "", normalized)
    return digest(content) if content else b""


def _passage_visible(expected: bytes, body: str, *, ocr: bool) -> bool:
    """Allow a neighbouring headline to change the selection, not a fact in the passage."""
    if not expected or not body or reactions.blocked(body):
        return False
    selected = reactions.prose(body, ocr=ocr)
    if not selected:
        return False
    if _passage_id(selected) == expected:
        return True
    # Reranking or a narrower window can move a whole paragraph out of the
    # three selected rows. Look for its complete normalized text, in order.
    # Keep the end of the current selection in it: newer conclusions win.
    latest = re.sub(r"\s+", "", unicodedata.normalize("NFKC", selected[-1]))
    if len(latest) < 6:
        return False
    rows = [re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw)) for raw in body.splitlines()]
    for end in range(len(rows), 0, -1):
        for start in range(max(0, end - 8), end):
            part = "".join(rows[start:end])
            if len(part) >= 12 and latest in part and digest(part) == expected:
                return True
    return False


def _anchor(window, rows, chat: bool) -> bytes:
    """A short-lived comparison only. Neither the screen nor a transcript leaves the worker."""
    if chat and not lively.workbench(window.app.casefold()):
        material = _chat_material(window, rows) or _reading_area(window, rows, True).splitlines()[-2:]
    else:
        material = _reading_area(window, rows, chat).splitlines()
    compact = re.sub(r"\s+", "", "\n".join(material))
    return digest(compact) if compact else b""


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
        self._last_style: tuple[bytes, float, str] | None = None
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

    def _same_body(self, target, stamp: bytes, lines: list[str], still_current, reply: str = "",
                   *, conversation: bool = False, speakers: tuple[str, ...] = ()) -> bool:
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
        if conversation:
            current, roles = _dialogue_turns(again, rows)
            return (dialogue.anchor(current, roles) == dialogue.anchor(lines, speakers)
                    or dialogue.still_supported(dialogue.support(lines, reply, speakers), current, reply, roles))
        if reactions.is_chat(again.app.casefold(), again.title):
            if lively.workbench(again.app.casefold()):
                fresh = context.current_passage(_reading_area(again, rows, True))
                return context.topic_card(fresh) == lines
            # A new message takes priority over a reaction to the preceding exchange.
            recent = _chat_material(again, rows)
            return recent == lines or (len(recent) == len(lines) == 2 and
                                       all(a == b or lively.equivalent(a, b) for a, b in zip(lines, recent)))
        fresh = _reading_area(again, rows, False)
        return all(line in fresh for line in lines) or lively.still_readable(lines, fresh, reply)

    def _dialogue(self, window, rows, target, still_current, pace: str, now: float, page: bytes,
                  stamp: bytes, *, private: bool) -> DesktopNudge | None:
        """The local model owns both the decision to speak and the wording."""
        lines, speakers = _dialogue_turns(window, rows)
        if not lines:
            dialogue.event("no_material", int(private), len(getattr(window, "visual_lines", ())), len(rows))
            if stamp:
                self._attention.remember(page + stamp, now, 18)
            return None
        active = dialogue.anchor(lines, speakers)
        key = digest(active)
        topic = b"talk/" + page + key
        follow = not private and self._attention.followup_due(page, now, key)
        if self._attention.seen(topic, now) or (not follow and self._attention.seen(b"topic/" + key, now)):
            dialogue.event("dedup")
            if stamp and not follow:
                self._attention.remember(page + stamp, now, 25)
            return None
        if not still_current():
            return None

        def for_review():
            # A page may move during inference, especially an active chat. Re-read
            # the foreground just before evaluation, never after a tab switch.
            nonlocal lines, speakers, stamp, key
            if not still_current():
                return None
            if not stamp or desktop_screensense.matching_frame(target, stamp) is not None:
                return lines, speakers
            fresh = desktop_screensense.observe_window(
                ready=lambda current: current == target and still_current())
            if (not fresh or not still_current() or reactions.blocked(fresh.text)
                    or any(reactions.blocked(row.text) for row in getattr(fresh, "visual_lines", ()))):
                return None
            current, roles = _dialogue_turns(fresh, _visible_reading(fresh))
            if not dialogue.continuing(lines, speakers, current, roles):
                return None
            next_key = digest(dialogue.anchor(current, roles))
            if next_key != key:
                if (follow or self._attention.seen(b"topic/" + next_key, time.monotonic())
                        or self._attention.seen(b"talk/" + page + next_key, time.monotonic())):
                    return None
                dialogue.event("continued")
            lines, speakers, stamp, key = current, roles, fresh.stamp, next_key
            return lines, speakers

        last_style = ""
        if self._last_style and self._last_style[0] == page and now - self._last_style[1] < 240:
            last_style = self._last_style[2]
        self.reading.set()
        dialogue.event("decide", int(private), len(lines), sum(len(v) for v in lines))
        try:
            decision = self.reader.decide(lines, still_current, host=self.host, tone=self._tone(),
                                          private=private, lively=pace == "lively", revisit=follow,
                                          speakers=speakers, last_style=last_style, refresh=for_review)
        except (OSError, RuntimeError, ValueError):
            decision = dialogue.Decision("unavailable")
        finally:
            self.reading.clear()
        end = time.monotonic()
        if not still_current() or not self.settings()["enabled"]:
            dialogue.event("changed")
            return None
        reply = decision.reaction
        if not reply:
            dialogue.event(decision.reason)
            if decision.reason in {"newer_text", "stale"}:
                self._attention.recheck(end, .5)
                return None
            topic = b"talk/" + page + key
            # Suppress an explicit "quiet" decision for this text. A transient
            # inference failure gets a shorter pause, and new messages a new key.
            pause = 180 if decision.reason in {"quiet", "unsafe"} else 60 if decision.reason == "mismatch" else 20
            self._attention.remember(topic, end, pause)
            if stamp:
                self._attention.remember(page + stamp, end, pause)
            return None
        if (reply.emote_only or not reply.text.strip() or self._attention.seen(b"line/" + digest(reply.text), end)):
            dialogue.event("repeat")
            return None
        # Tk will immediately run confirm() before mapping the bubble. Do
        # not pay for two independent OCR passes on a fast-moving conversation.
        if (not self._wait_for_display and not self._same_body(
                target, stamp, lines, still_current, reply.text, conversation=True, speakers=speakers)):
            self._attention.recheck(time.monotonic(), 1.0)
            dialogue.event("newer_text")
            return None
        if not self.settings()["enabled"] or not still_current():
            return None
        # Never tack a stock follow-up onto a sensitive exchange or undo its chosen mood.
        if not private and reply.mood not in {"comfort", "sleepy"} and self._tone() not in {"quiet", "cool"}:
            reply = reactions.with_invitation(reply, self.host)
        note = Impression(key, stamp, frozenset(), None,
                          followable=pace == "lively" and not private and not follow)
        nudge = DesktopNudge(reply.text, source_window=window.window_id, created_at=time.monotonic(),
                             reaction=reply, page=page, rate=pace, impression=note, anchor=key, semantic=True,
                             support=dialogue.support(lines, reply.text, speakers), reference=decision.reference)
        dialogue.event("ready", int(private), len(reply.text), round((end - now) * 1000))
        if not self._wait_for_display:
            self.presented(nudge)
        return nudge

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

        local = target is not None and self.reader_path.is_file()
        work = lively.workbench(app)
        # Private conversations must never depend on the old emotion selector.
        cue = None if chat and (local or work) else reactions.detect(
            text, chat=chat, terminal=app in _TERMINALS)
        stamp = getattr(window, "stamp", b"")
        percent = re.search(r"(?:进度|完成度)\s*[:：]?\s*(\d{1,2})\s*%", text)
        partial = percent and re.search(r"正在|请稍候|剩余", text)
        pending = self._attention.awaiting_result(page, now)
        if (not cue and target and stamp and not chat and (pending or partial)
                and not re.search(r"失败|取消|尚未|未完成|暂停|出错|[?？]", text) and still_current()):
            checked = desktop_screensense.recheck_progress(target, stamp)
            if not still_current() or reactions.blocked(checked):
                return None
            verified = reactions.detect(_usable_text(checked), chat=False, terminal=False)
            if verified and verified.kind in {"progress", "last_bit"} and partial:
                if verified.value == int(percent[1]):
                    cue = verified
            elif (pending and not percent and verified and verified.kind == "done"
                  and verified.follows(self._attention.previous(page, verified.topic, now))):
                cue = verified
        previous = self._attention.previous(page, cue.topic, now) if cue else None
        changed = bool(cue and cue.follows(previous))
        milestone = bool(cue and cue.kind in {"last_bit", "done", "passed", "failed"})
        if not self._attention.ready_to_react(page, now, transition=changed, milestone=milestone):
            return None
        if not stamp and not text:
            self._attention.recheck(now, 5)
        extras = pace == "lively"
        pane = not chat and lively.structured_pane(app)
        pane_body = _usable_text(window.text, 2300) if pane else ""
        pane_scene = (lively.pane_activity(app, pane_body, has_frame=bool(stamp))
                      if pane and extras and not cue else "")
        private = chat and not work
        if local and not cue and not pane:
            # Short UI fragments and an unfamiliar app deserve the same chance
            # as a complete paragraph. Avoid interpreting a lone expression.
            short_body = (not chat and not reactions.prose(text, ocr=window.text_origin == "ocr")
                          and not reactions.visual_app(app) and not _calculation(text)
                          and re.search(r"[一-鿿]{4}", text))
            if chat or short_body or (work and re.search(r"[一-鿿]{4}", text)):
                return self._dialogue(window, rows, target, still_current, pace, now, page, stamp, private=private)
        # Conversation lanes are the only place private topics may come from.
        # Workbenches can span several paragraphs. Keep the most recent section.
        if private:
            body = "\n".join(_chat_material(window, rows))
        elif pane:
            body = pane_body if pane_scene else ""
        elif work:
            body = context.current_passage(text)
        else:
            body = text
        if (chat and not body and not cue) or (not cue and lively.routine(body)):
            if stamp:
                self._attention.remember(page + stamp, now, 120)
            return None

        scene = pane_scene or (lively.activity(app, body, chat=chat) if not cue and not pane else "")
        tone = self._tone()
        candidates = []
        if body and (not local or pane) and (not cue or cue.group == "exchange") and (extras or chat):
            candidates = context.options(body, host=self.host, private=private, scene=scene,
                                         pane=pane_scene, tone=tone)
        # Chats with a configured local reader have already made a decision.
        # Never route them through a document prompt or the old topic card.
        prose = []
        if not (cue or pane or chat):
            prose = reactions.prose(body, ocr=window.text_origin == "ocr")
        heading = ""
        video = _BILI_TITLE.match(window.title) if app in _BROWSERS and not chat else None
        if video:
            heading = video[1].strip()
        elif not chat and (app in _DOCUMENT_TOOLS or app in _BROWSERS):
            section = window.title.split(" - ", 1)[0].strip("*• ")
            if any(pattern.search(section) for pattern, _ in _DOC_SUBJECTS):
                heading = section
        if heading and (reactions.blocked(heading) or _PRIVATE.search(heading) or len(heading) > 80):
            heading = ""
        # A heading must never replace a visible paragraph or video description.
        if heading and not prose and not cue and not candidates and not body and not video:
            prose = [heading]
        visual = bool(not cue and not chat and not prose and target and stamp
                      and (reactions.visual_app(app) or (pane_scene == "cinema" and not candidates)))
        summary = re.sub(r"[\W\d_]+", "", " ".join(prose).casefold())
        if visual:
            key = digest(page.hex() + "/" + window.fingerprint)
        elif pane_scene:
            key = digest(pane_scene + "/" + page.hex())
        elif cue and not candidates:
            key = cue.key
        else:
            key = digest((body if chat else summary) or body or heading)
        can_follow = extras and not private and not cue and len(candidates) >= 2
        follow = can_follow and self._attention.followup_due(page, now, key)
        if not follow and ((self._attention.seen(b"topic/" + key, now) and not changed)
                           or (summary and not chat and self._attention.overlaps(page, summary, now))):
            if stamp:
                self._attention.remember(page + stamp, now, 480)
            return None

        specific = next((item for item in candidates
                         if not self._attention.seen(b"line/" + digest(item.text), now)), None)
        # Prefer structured facts for short interfaces. On a long read let the
        # local model use the paragraph, keeping a verified alternative in reserve.
        reply = specific if (chat or pane or work or follow or not prose or scene in {
            "success", "plan", "compare", "choose", "sheet", "design", "color", "debug", "code", "question"}) else None
        if follow and not reply:
            return None
        if cue and not reply:
            reply = reactions.respond(cue, self.host, previous, tone)
        passage = b""
        if (not reply and target and self.reader_path.is_file() and (prose or visual)
                and still_current() and not self._attention.seen(b"attempt/" + key, now)):
            image = None
            if visual:
                frame = desktop_screensense.matching_frame(target, stamp)
                if frame is None:
                    return None
                image = desktop_screensense.local_preview(frame)
            material = prose
            if (not chat and prose and window.text_origin == "ocr" and stamp
                    and getattr(window, "visual_lines", ()) and not (heading and prose == [heading])):
                current_frame = desktop_screensense.matching_frame(target, stamp)
                if current_frame is not None:
                    material = desktop_screensense.check_passage(current_frame, window.visual_lines, prose)
                    if not still_current() or any(reactions.blocked(line) or _PRIVATE.search(line) for line in material):
                        return None
            self.reading.set()
            try:
                reply = self.reader.aside(material, image, still_current, host=self.host, tone=tone, lively=extras)
            except (OSError, RuntimeError, ValueError):
                reply = None
            finally:
                self.reading.clear()
            if not still_current():
                return None
            if visual and not context.supported(reply, material, projected=False):
                reply = None
            title_only = bool(heading and prose == [heading])
            if reply and prose and not title_only and not chat:
                passage = _passage_id(prose)
            # The GUI verifies the selected passage in confirm() immediately
            # before mapping. Do not OCR the whole window twice in succession.
            if (not title_only and not (self._wait_for_display and passage)
                    and not self._same_body(target, stamp, prose, still_current, reply.text if reply else "")):
                self._attention.recheck(now, 5)
                return None
            if not reply:
                self._attention.remember(b"attempt/" + key, now, 90)

        reply = reply or specific
        if not reply and heading and not (local and prose):
            reply = reactions.title_reaction(heading, video=bool(video), fish=self.host == "deepseekharness")
        if not reply and app in _TERMINALS and not chat and not _calculation(text):
            fallback = _reflection(text, "", app, manual=False, text_origin=window.text_origin)
            if fallback and fallback[0] in text:
                reply = reactions.Reaction(fallback[1], "curious", "think")
        if not still_current() or not self.settings()["enabled"]:
            return None
        if not reply or reply.emote_only or not reply.text.strip():
            dialogue.event("no_material" if not prose else "unsupported", int(private), len(prose))
            if stamp:
                self._attention.remember(page + stamp, now, 95)
            return None
        if not cue and not chat and reply.mood not in {"comfort", "sleepy"} and tone not in {"quiet", "cool"}:
            reply = reactions.with_invitation(reply, self.host)
        end = time.monotonic()
        if self._attention.seen(b"line/" + digest(reply.text), end):
            return None
        memory = Impression(key, stamp, self._attention.shingles(summary) if not chat and not cue else frozenset(),
                            (cue.topic, cue.kind, cue.value) if cue else None,
                            followable=bool(can_follow and not follow and tone != "quiet"))
        nudge = DesktopNudge(reply.text, source_window=window.window_id, created_at=end,
                             reaction=reply, page=page, rate=pace, impression=memory,
                             anchor=b"" if visual else _anchor(window, rows, chat),
                             support=_support(text, reply.text) if prose and not chat and not cue else (),
                             passage=passage)
        if passage:
            dialogue.event("ready", 0, len(reply.text), round((end - now) * 1000))
        # Synchronous callers consume the result here. Tk may discard it before painting.
        if not self._wait_for_display:
            self.presented(nudge)
        return nudge

    def confirm(self, nudge: DesktopNudge) -> bool:
        """Revalidate during the peek, on the worker. No old frames or text are held."""
        target = desktop_screensense.foreground_target()
        if (not target or page_id(target) != nudge.page or self.ignored(target)
                or not desktop_screensense.user_present() or not nudge.impression):
            return False
        stamp = nudge.impression.stamp
        if stamp and desktop_screensense.matching_frame(target, stamp) is not None:
            return True
        # A caret or other small animation can change the pixel signature. Only
        # reuse a remark if the foreground still contains the same active body.
        if nudge.anchor:
            fresh = desktop_screensense.observe_window(
                ready=lambda current: current == target and desktop_screensense.user_present())
            if (fresh and desktop_screensense.foreground_target() == target
                    and not reactions.blocked(fresh.text)
                    and not any(reactions.blocked(line.text) for line in getattr(fresh, "visual_lines", ()))):
                chat = reactions.is_chat(fresh.app.casefold(), fresh.title)
                rows = _visible_reading(fresh)
                if nudge.passage:
                    # Clock text, sidebars or a blinking caret may have changed.
                    # A paraphrase should not have to repeat a keyword to survive.
                    body = _reading_area(fresh, rows, False)
                    if not chat and _passage_visible(nudge.passage, body, ocr=fresh.text_origin == "ocr"):
                        return True
                    dialogue.event("newer_text")
                elif nudge.semantic:
                    current, roles = _dialogue_turns(fresh, rows)
                    if (dialogue.source_visible(nudge.reference, current, roles)
                            and (digest(dialogue.anchor(current, roles)) == nudge.anchor
                                 or dialogue.still_supported(nudge.support, current, nudge.text, roles))):
                        return True
                    dialogue.event("newer_text")
                elif _anchor(fresh, rows, chat) == nudge.anchor:
                    return True
                if not chat and not nudge.semantic and not nudge.passage:
                    body = _reading_area(fresh, rows, False)
                    if nudge.impression.event:
                        latest = reactions.detect(body, chat=False, terminal=fresh.app.casefold() in _TERMINALS)
                        if latest and (latest.topic, latest.kind, latest.value) == nudge.impression.event:
                            return True
                    elif nudge.support:
                        present = _support(body, nudge.text)
                        if all(part in present for part in nudge.support):
                            return True
        self._attention.recheck(time.monotonic(), 1.0)
        return False

    def presented(self, nudge: DesktopNudge) -> None:
        if nudge.impression is not None:
            now = time.monotonic()
            self._attention.delivered(nudge.page, nudge.impression, nudge.text, nudge.rate, now)
            if nudge.semantic and nudge.reaction:
                style = ("question" if nudge.text.endswith(("?", "？")) else
                         "joke" if nudge.reaction.mood == "amused" else "other")
                self._last_style = nudge.page, now, style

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
            if not automatic_target:
                return False
            page = page_id(automatic_target)
            return self._attention.seen(page + stamp, now) and not self._attention.followup_due(page, now)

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
            if not force:
                dialogue.event("protected")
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
