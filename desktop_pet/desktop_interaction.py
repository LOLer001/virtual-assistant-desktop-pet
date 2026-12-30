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
from .continuity import safe_window_caption
from .local_window_reader import HostWindowReader, LocalWindowReader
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
    remember_caption: bool = False
    hosted: bool = False
    keep_on_switch: bool = False
    bands: tuple[desktop_screensense.Strip, ...] = field(default=(), repr=False)
    series: bytes = field(default=b"", repr=False)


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
    opt_in = value.get("window_model_hosts")
    fields["window_model_hosts"] = [host for host in ("codex", "deepseekharness")
                                    if isinstance(opt_in, list) and host in opt_in]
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


def _surface(app: str, *, private: bool = False) -> str:
    """Only a coarse local surface type is sent. Never pass the process name or title."""
    if private:
        return "message"
    if app in {"excel.exe", "et.exe"}:
        return "sheet"
    if app in {"powerpnt.exe"}:
        return "slide"
    if app in {"photos.exe", "microsoft.photos.exe", "imageglass.exe", "irfanview.exe", "i_view64.exe"}:
        return "photo"
    if reactions.visual_app(app):
        return "canvas"
    if app in _EDITORS or app in {"code.exe", "devenv.exe", "cursor.exe", "idea64.exe", "studio64.exe", "pycharm64.exe"}:
        return "editor"
    if app in _TERMINALS:
        return "terminal"
    if app in _BROWSERS:
        return "web"
    if app in _DOCUMENT_TOOLS:
        return "document"
    return "work" if lively.workbench(app) else "other"


def _snapshot_lines(window, rows, *, reference: bytes = b"") -> list[str]:
    app = window.app.casefold()
    if reactions.is_chat(app, window.title) and not lively.workbench(app):
        return dialogue.visible_item(window, rows, reference=reference)
    if window.text_origin == "ocr" and getattr(window, "visual_lines", ()):
        visual = [row for row in window.visual_lines if not _PRIVATE.search(row.text)]
        return dialogue.scene_lines(visual, getattr(window, "caret", None), reference=reference)
    return dialogue.excerpt(_reading_area(window, rows, False).splitlines(), private=False, reference=reference)


def _evidence_present(window, rows, reference: bytes, support: tuple[bytes, ...] = ()) -> bool:
    # A comparison needs both premises. References are hashes of whole visible
    # facts, not a word the caption happened to repeat.
    if not reference:
        return False
    return all(dialogue.source_visible(ref, _snapshot_lines(window, rows, reference=ref))
               for ref in (reference, *support))


def _proof_bands(window, facts: tuple[bytes, ...]) -> tuple[desktop_screensense.Strip, ...]:
    """Fast path only for unambiguous OCR rows of a non-messaging foreground client."""
    if (not facts or window.text_origin != "ocr" or getattr(window, "caret", None)
            or reactions.is_chat(window.app.casefold(), window.title)):
        return ()
    bands = []
    for ref in facts:
        matches = [line.strip for line in window.visual_lines
                   if line.strip is not None and dialogue.fingerprint(line.text.strip()) == ref]
        if len(matches) != 1:
            return ()
        bands.append(matches[0])
    return tuple(bands)


def _can_remember(window, caption: str, *, private: bool) -> bool:
    """Compare locally before discarding the frame. Only a boolean reaches the UI."""
    if not safe_window_caption(caption) or dialogue.sensitive(caption):
        return False
    raw = [window.title, window.text, *(v.text for v in getattr(window, "visual_lines", ()))]
    normalize = lambda s: re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s))
    words = normalize(caption)
    limit = 3 if private else 5
    if len(words) < 4:
        return False
    # Protect short standalone messages too, even if embedded in a longer remark.
    for item in raw:
        text = normalize(item)
        if len(text) >= 2 and text in words:
            return False
        if any(words[i:i+limit] in text for i in range(len(words) - limit + 1)):
            return False
    return True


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
        self.host_reader = HostWindowReader(home, host)
        self._candidate: tuple[bytes, bytes] | None = None
        self._candidate_since = 0.0
        self._attention = Attention()
        self.reading = Event()
        self.observation_status = ""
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

    def window_api(self, settings: dict | None = None) -> bool:
        options = self.settings() if settings is None else settings
        return self.host in options.get("window_model_hosts", ())

    def configure(self, **updates) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with _launch_guard(self.guard_path) as acquired:
            if not acquired and os.name == "nt":
                raise OSError("桌宠正在更新应用权限，请稍后重试")
            options = self.settings()
            if "window_api" in updates:
                enabled = updates.pop("window_api")
                hosts = set(options.get("window_model_hosts", ()))
                if enabled is True:
                    hosts.add(self.host)
                else:
                    hosts.discard(self.host)
                options["window_model_hosts"] = sorted(hosts)
            updates.pop("window_model_hosts", None)
            write_json(self.settings_path, _settings_values({**options, **updates}))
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

    def can_display_on(self, target) -> bool:
        """A changed foreground can host a remark but never supplies text to that job."""
        if not desktop_screensense.user_present():
            return False
        if target is None:
            return desktop_screensense.on_switch_surface()
        return (not self.ignored(target) and not any(name in target.app.casefold() for name in _PRIVATE_APPS)
                and not dialogue.protected(target.title) and not re.search(r"登录|付款|支付|认证", target.title))

    def _finishing(self, target, still_current):
        """After capture, bind the response to its original input rather than to focus."""
        revision = self._revision
        deadline = time.monotonic() + 15

        def allowed():
            if revision != self._revision or time.monotonic() > deadline:
                return False
            if still_current():
                return True
            return bool(self._wait_for_display and target is not None and not self.ignored(target)
                        and self.can_display_on(desktop_screensense.foreground_target()))
        return allowed

    def _tone(self) -> str:
        try:
            return reactions.tone_for(self._identity()) if self._identity is not None else ""
        except (OSError, ValueError):
            return ""

    def _api_decision(self, window, lines, still_current, *, private: bool, automatic: bool,
                      pace: str, scene: dialogue.Scene | None = None) -> dialogue.Decision:
        def allowed():
            options = self.settings()
            return (self.window_api(options) and (not automatic or options["enabled"])
                    and desktop_screensense.user_present() and still_current())
        return self.host_reader.decide(lines, allowed, tone=self._tone(), private=private,
                                       surface=_surface(window.app.casefold(), private=private), lively=pace == "lively",
                                       scene=scene)

    def _manual(self, window, rows, still_current, local: bool) -> DesktopNudge:
        if self.window_api() and self.host_reader.available():
            app = window.app.casefold()
            private = reactions.is_chat(app, window.title) and not lively.workbench(app)
            scene = dialogue.current_scene(window, messages=private)
            lines = list(scene.lines)
            if lines:
                result = self._api_decision(window, lines, still_current, private=private, automatic=False,
                                            pace=self.settings()["interaction_rate"], scene=scene)
                if result.reaction and still_current():
                    return DesktopNudge(result.reaction.text)
                if result.reason != "unavailable":
                    return DesktopNudge("这会儿没看出特别的地方。")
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
                   *, reference: bytes = b"", support: tuple[bytes, ...] = (), hosted: bool = False) -> bool:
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
        if hosted:
            return self._current_api_support(again, reference, support)
        if reference:
            return _evidence_present(again, rows, reference, support)
        if reactions.is_chat(again.app.casefold(), again.title):
            return False
        fresh = _reading_area(again, rows, False)
        return all(line in fresh for line in lines) or lively.still_readable(lines, fresh, reply)

    def _observe_detail(self, window, rows, target, still_current, pace: str, now: float, page: bytes,
                        stamp: bytes, *, private: bool, direct: list[str] | None = None,
                        scene: dialogue.Scene | None = None) -> DesktopNudge | None:
        hosted = direct is not None
        lines = direct if hosted else _snapshot_lines(window, rows)
        if not still_current():
            dialogue.event("changed")
            return None
        if not lines:
            # Diagnostic flags only. Distinguish an empty capture from excluded rows.
            visual = getattr(window, "visual_lines", ())
            dialogue.event("no_material", int(private), int(bool(rows)), int(bool(visual)),
                           int(any(dialogue.sensitive(v.text) for v in visual)))
            if stamp:
                self._attention.remember(page + stamp, now, 18)
            return None
        key = digest("\n".join(lines))
        series = dialogue.series_signature(lines) if hosted and not private else b""
        if series and self._attention.seen(b"series/" + page + series, now):
            dialogue.event("dedup")
            return None
        covered = self._attention.take_second_look(page, key, now) if pace == "lively" else ()
        if covered:
            lines = dialogue.another_detail(lines, covered)
            scene = dialogue.Scene("正文", tuple(lines))
            if not lines:
                return None
            dialogue.event("return_visit")
        elif self._attention.seen(b"topic/" + key, now):
            self.observation_status = "等新内容"
            dialogue.event("dedup")
            if stamp:
                self._attention.remember(page + stamp, now, 25)
            return None
        self.observation_status = ""
        finishing = self._finishing(target, still_current)
        self.reading.set()
        dialogue.event("sample", int(private), len(lines))
        try:
            if hosted:
                decision = self._api_decision(window, lines, finishing, private=private, automatic=True,
                                              pace=pace, scene=scene)
            else:
                decision = self.reader.decide(lines, finishing, host=self.host, tone=self._tone(),
                                              private=private, lively=pace == "lively",
                                              surface=_surface(window.app.casefold(), private=private))
        except (OSError, RuntimeError, ValueError):
            decision = dialogue.Decision("unavailable")
        finally:
            self.reading.clear()
        end = time.monotonic()
        if not finishing() or not self.settings()["enabled"] or (hosted and not self.window_api()):
            dialogue.event("changed")
            return None
        reply = decision.reaction
        if (not reply or decision.reason != "speak" or reply.emote_only or not reply.text.strip()
                or not all(dialogue.source_visible(ref, lines) for ref in (decision.reference, *decision.support))):
            dialogue.event(decision.reason if not reply else "unsupported")
            if decision.reason == "stale" or (hosted and decision.reason == "unavailable"):
                self._attention.recheck(end, .5)
                return None
            self.observation_status = "等新内容"
            pause = self._attention.retry_delay(key, end, decision.reason)
            self._attention.remember(b"topic/" + key, end, pause)
            if stamp:
                self._attention.remember(page + stamp, end, pause)
            return None
        if self._attention.seen(b"line/" + digest(reply.text), end):
            dialogue.event("repeat")
            return None
        if (not self._wait_for_display and not self._same_body(
                target, stamp, lines, still_current, reply.text, reference=decision.reference, support=decision.support,
                hosted=hosted)):
            self._attention.recheck(time.monotonic(), 1.0)
            dialogue.event("newer_text")
            return None
        if not self.settings()["enabled"] or not finishing():
            return None
        facts = (decision.reference, *decision.support)
        can_revisit = bool(pace == "lively" and not covered and (not scene or scene.kind not in {"表格", "指标"})
                           and dialogue.another_detail(lines, facts))
        note = Impression(key, stamp, frozenset(), None, followable=can_revisit, used_facts=facts)
        nudge = DesktopNudge(reply.text, source_window=window.window_id, created_at=time.monotonic(),
                             reaction=reply, page=page, rate=pace, impression=note, anchor=key, semantic=True,
                             reference=decision.reference, support=decision.support, hosted=hosted,
                             keep_on_switch=self._wait_for_display and target is not None,
                             bands=_proof_bands(window, facts) if hosted else (), series=series,
                             remember_caption=_can_remember(window, reply.text, private=private))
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
        # The only previous state used here is timing and duplicate suppression.
        cue = None if chat else reactions.detect(text, chat=False, terminal=app in _TERMINALS)
        if not chat and not cue:
            cue = reactions.control_state(app, _usable_text(window.text, 2300))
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
            dialogue.event("cooldown")
            return None
        if not stamp and not text:
            self._attention.recheck(now, 5)
        extras = pace == "lively"
        pane = not chat and lively.structured_pane(app)
        pane_body = _usable_text(window.text, 2300) if pane else ""
        pane_scene = (lively.pane_activity(app, pane_body, has_frame=bool(stamp))
                      if pane and extras and not cue else "")
        private = chat and not work
        if self.window_api(settings) and target is not None and self.host_reader.available():
            focus = frozenset()
            if extras and not private and not dialogue.protected(window.text):
                focus = self._attention.active_rows(page, dialogue.visible_signatures(window))
            scene = dialogue.current_scene(window, messages=private, focus=focus)
            direct = list(scene.lines)
            if direct:
                return self._observe_detail(window, rows, target, still_current, pace, now, page, stamp,
                                            private=private, direct=direct, scene=scene)
            dialogue.event("api_blocked")
        if local and not cue and not pane:
            # Short UI fragments and an unfamiliar app deserve the same chance
            # as a complete paragraph. Avoid interpreting a lone expression.
            short_body = (not chat and not reactions.prose(text, ocr=window.text_origin == "ocr")
                          and not reactions.visual_app(app) and not _calculation(text)
                          and re.search(r"[一-鿿]{4}", text))
            if (chat or short_body or (work and text and not _calculation(text))
                    or (getattr(window, "caret", None) and not _calculation(text))):
                return self._observe_detail(window, rows, target, still_current, pace, now, page, stamp, private=private)
        if private:
            body = "\n".join(dialogue.visible_item(window, rows))
        elif pane:
            body = pane_body if pane_scene else ""
        elif work:
            body = "\n".join(_snapshot_lines(window, rows))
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
        if not local and heading and not prose and not cue and not candidates and not body and not video:
            prose = [heading]
        # For a drawing or slide, tool labels alone rarely describe what the
        # user is making. Keep the actual canvas local and outside private apps.
        visual = bool(not cue and not chat and target and stamp
                      and (reactions.visual_app(app) or (pane_scene == "cinema" and not candidates))
                      and not dialogue.sensitive(window.text))
        summary = re.sub(r"[\W\d_]+", "", " ".join(prose).casefold())
        if visual:
            key = digest(page.hex() + "/" + window.fingerprint)
        elif pane_scene:
            key = digest(pane_scene + "/" + page.hex())
        elif cue and not candidates:
            key = cue.key
        else:
            key = digest((body if chat else summary) or body or heading)
        if ((self._attention.seen(b"topic/" + key, now) and not changed)
                or (summary and not chat and self._attention.overlaps(page, summary, now))):
            if stamp:
                self._attention.remember(page + stamp, now, 480)
            return None

        specific = next((item for item in candidates
                         if not self._attention.seen(b"line/" + digest(item.text), now)), None)
        # Prefer structured facts for short interfaces. On a long read let the
        # local model use the paragraph, keeping a verified alternative in reserve.
        reply = specific if (chat or pane or work or not prose or scene in {
            "success", "plan", "compare", "choose", "sheet", "design", "color", "debug", "code", "question"}) else None
        if cue and not reply:
            reply = reactions.respond(cue, self.host, None, tone)
        passage = b""
        finishing = self._finishing(target, still_current)
        if (not reply and target and self.reader_path.is_file() and (prose or visual)
                and still_current() and not self._attention.seen(b"attempt/" + key, now)):
            image = None
            if visual:
                frame = desktop_screensense.matching_frame(target, stamp)
                if frame is None:
                    return None
                image = desktop_screensense.observation_preview(frame)
            material = [] if visual else prose
            if (not visual and not chat and prose and window.text_origin == "ocr" and stamp
                    and getattr(window, "visual_lines", ()) and not (heading and prose == [heading])):
                current_frame = desktop_screensense.matching_frame(target, stamp)
                if current_frame is not None:
                    material = desktop_screensense.check_passage(current_frame, window.visual_lines, prose)
                    if not still_current() or any(reactions.blocked(line) or _PRIVATE.search(line) for line in material):
                        return None
            self.reading.set()
            try:
                surface = "video" if visual and pane_scene == "cinema" else _surface(app)
                reply = self.reader.aside(material, image, finishing, host=self.host, tone=tone, lively=extras,
                                          surface=surface)
            except (OSError, RuntimeError, ValueError):
                reply = None
            finally:
                self.reading.clear()
            if not finishing():
                return None
            if visual and not context.supported(reply, material, projected=False):
                reply = None
            title_only = bool(heading and prose == [heading])
            if reply and prose and not visual and not title_only and not chat:
                passage = _passage_id(prose)
            # The GUI verifies the selected passage in confirm() immediately
            # before mapping. Do not OCR the whole window twice in succession.
            if (not title_only and not (self._wait_for_display and (passage or visual))
                    and not self._same_body(target, stamp, [] if visual else prose, still_current, reply.text if reply else "")):
                self._attention.recheck(now, 5)
                return None
            if not reply:
                self._attention.remember(b"attempt/" + key, now, 90)

        reply = reply or specific
        if not reply and heading and not local:
            reply = reactions.title_reaction(heading, video=bool(video), fish=self.host == "deepseekharness")
        if not reply and not local and app in _TERMINALS and not chat and not _calculation(text):
            fallback = _reflection(text, "", app, manual=False, text_origin=window.text_origin)
            if fallback and fallback[0] in text:
                reply = reactions.Reaction(fallback[1], "curious", "think")
        if not finishing() or not self.settings()["enabled"]:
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
                            (cue.topic, cue.kind, cue.value) if cue else None)
        nudge = DesktopNudge(reply.text, source_window=window.window_id, created_at=end,
                             reaction=reply, page=page, rate=pace, impression=memory,
                             anchor=b"" if visual else _anchor(window, rows, chat),
                             keep_on_switch=bool(self._wait_for_display and target and (cue or passage or visual or specific)),
                             passage=passage, remember_caption=_can_remember(window, reply.text, private=private))
        if passage:
            dialogue.event("ready", 0, len(reply.text), round((end - now) * 1000))
        # Synchronous callers consume the result here. Tk may discard it before painting.
        if not self._wait_for_display:
            self.presented(nudge)
        return nudge

    def _current_api_support(self, window, reference: bytes, support: tuple[bytes, ...]) -> bool:
        app = window.app.casefold()
        private = reactions.is_chat(app, window.title) and not lively.workbench(app)
        return self.window_api() and dialogue.visible_support(window, messages=private, reference=reference,
                                                            support=support)

    def confirm(self, nudge: DesktopNudge) -> bool:
        """Revalidate during the peek, on the worker. No old frames or text are held."""
        target = desktop_screensense.foreground_target()
        if (not desktop_screensense.user_present() or not nudge.impression or not self.settings()["enabled"]
                or (nudge.hosted and not self.window_api()) or (target and self.ignored(target))):
            return False
        if not target or page_id(target) != nudge.page:
            return bool(nudge.keep_on_switch and not nudge.app_id and self.can_display_on(target))
        stamp = nudge.impression.stamp
        if stamp and desktop_screensense.matching_frame(target, stamp, bands=nudge.bands) is not None:
            if nudge.bands:
                dialogue.event("checked_rows", len(nudge.bands))
            return True
        # A caret or other small animation can change the pixel signature. Only
        # reuse a remark if the foreground still contains the same active body.
        if nudge.anchor or nudge.impression.event:
            fresh = desktop_screensense.observe_window(
                ready=lambda current: current == target and desktop_screensense.user_present())
            if (fresh and desktop_screensense.foreground_target() == target
                    and not reactions.blocked(fresh.text)
                    and not any(reactions.blocked(line.text) for line in getattr(fresh, "visual_lines", ()))):
                chat = reactions.is_chat(fresh.app.casefold(), fresh.title)
                rows = _visible_reading(fresh)
                if nudge.hosted:
                    if self._current_api_support(fresh, nudge.reference, nudge.support):
                        return True
                    dialogue.event("api_stale")
                elif nudge.passage:
                    # Clock text, sidebars or a blinking caret may have changed.
                    # A paraphrase should not have to repeat a keyword to survive.
                    body = _reading_area(fresh, rows, False)
                    if not chat and _passage_visible(nudge.passage, body, ocr=fresh.text_origin == "ocr"):
                        return True
                    dialogue.event("newer_text")
                elif nudge.semantic:
                    if _evidence_present(fresh, rows, nudge.reference, nudge.support):
                        return True
                    dialogue.event("newer_text")
                elif nudge.impression.event and not chat:
                    # The status strip may be outside the main reading column.
                    # A matching paragraph cannot confirm a changed selection or clock.
                    body = _reading_area(fresh, rows, False)
                    latest = (reactions.detect(body, chat=False, terminal=fresh.app.casefold() in _TERMINALS)
                              or reactions.control_state(fresh.app.casefold(), _usable_text(fresh.text, 2300)))
                    if latest and (latest.topic, latest.kind, latest.value) == nudge.impression.event:
                        return True
                elif nudge.anchor and _anchor(fresh, rows, chat) == nudge.anchor:
                    return True
        if nudge.keep_on_switch and not nudge.app_id:
            current = desktop_screensense.foreground_target()
            if (not current or page_id(current) != nudge.page) and self.can_display_on(current):
                return True
        self.observation_status = "内容已变"
        self._attention.recheck(time.monotonic(), .55 if nudge.rate == "lively" else 1.0)
        return False

    def presented(self, nudge: DesktopNudge) -> None:
        self.observation_status = ""
        if nudge.impression is not None:
            now = time.monotonic()
            self._attention.delivered(nudge.page, nudge.impression, nudge.text, nudge.rate, now)
            if nudge.series:
                self._attention.remember(b"series/" + nudge.page + nudge.series, now, 95)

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
            dialogue.event("read_started")
            automatic_target = active
            return True

        def unchanged(stamp: bytes) -> bool:
            if not automatic_target:
                return False
            page = page_id(automatic_target)
            if self._attention.followup_due(page, now):
                return False
            skip = self._attention.seen(page + stamp, now)
            if skip:
                self.observation_status = "等新内容"
                dialogue.event("same_screen")
            return skip

        if local:
            window = desktop_screensense.observe_window(target, include_image=True)
        elif force:
            window = desktop_screensense.observe_window(target) if target else desktop_screensense.observe_window()
        else:
            self.reader.release_idle()
            window = desktop_screensense.observe_window(ready=ready, skip_unchanged=unchanged)
            if window is None and not desktop_screensense.user_present():
                if self.observation_status != "等待操作":
                    dialogue.event("screen_idle")
                self.observation_status = "等待操作"
            elif self.observation_status == "等待操作":
                self.observation_status = ""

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
                self.observation_status = "已跳过"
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
