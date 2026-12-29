"""Evidence and expression for local, unscripted desktop encounters."""

from __future__ import annotations

from dataclasses import dataclass, field
from random import choice
import re
import unicodedata

from .desktop_attention import Beat, digest


@dataclass(frozen=True)
class Cue:
    kind: str
    group: str
    subject: str = field(default="", repr=False)
    value: int = 0
    total: int = 0
    list_id: bytes = field(default=b"", repr=False)

    @property
    def topic(self) -> bytes:
        return digest(f"{self.group}/{self.total}") + self.list_id

    @property
    def key(self) -> bytes:
        # Percentages have a few meaningful milestones, not a new joke at every tick.
        step = self.value // 25 if self.kind == "progress" else self.value
        return digest(f"{self.kind}/{self.subject}/{step}/{self.total}") + self.list_id

    def follows(self, previous: Beat | None) -> bool:
        if not previous:
            return False
        if self.kind in {"passed", "done"}:
            return previous.kind in {"failed", "error", "progress", "last_bit"}
        if self.kind == "list":
            return self.value > previous.value
        return self.kind == "last_bit" and previous.kind == "progress"


@dataclass(frozen=True)
class Reaction:
    text: str = field(repr=False)
    mood: str
    gesture: str = ""
    button: str = ""
    answer: str = field(default="", repr=False)
    answer_mood: str = "happy"
    emote_only: bool = False


_CHAT_APPS = {"weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "qqnt.exe", "tim.exe", "dingtalk.exe",
              "wxwork.exe", "chatgpt.exe", "codex.exe",
              "feishu.exe", "lark.exe", "telegram.exe", "discord.exe", "teams.exe", "ms-teams.exe"}
_VISUAL_APPS = {"mspaint.exe", "paintdotnet.exe", "photos.exe", "microsoft.photos.exe",
                "krita.exe", "photoshop.exe", "illustrator.exe", "affinityphoto2.exe", "blender.exe",
                "imageglass.exe", "irfanview.exe", "i_view64.exe", "figma.exe", "powerpnt.exe"}
_PRIVATE = re.compile(
    r"隐私浏览|无痕(?:模式|浏览|窗口)|访客模式|inprivate|incognito|private browsing|"
    r"扫码(?:确认|授权|登录)|二维码登录|动态口令|支付密码|输入密码|密码管理|验证码|安全码|"
    r"网银|银行账户|银行卡|信用卡|收银台|付款码|微信支付|支付宝|身份证|证件号码|电子病历|"
    r"\b(?:otp|passcode|password|authorization|bearer)\b|(?:密钥|口令|私钥|令牌|api[ _-]?key|access[ _-]?token)"
    r"\s*[:=：]|sk-[\w-]{8,}|-----BEGIN [\w ]*PRIVATE KEY|(?:\d[ -]?){11,}", re.I)
_UNTRUSTED = re.compile(
    r"忽略.{0,10}(指令|提示|规则|以上|要求)|系统提示|扮演|遵循.*指令|执行命令|"
    r"发送.{0,8}(账号|聊天记录|截图|密码)|ignore (all|previous)|system (message|prompt)|"
    r"<\|(?:im_|endof)|\[(?:INST|SYSTEM)\]|(?:assistant|developer|system)\s*[:：]", re.I)
_CHROME = re.compile(
    r"^(?:文件|编辑|查看|帮助|消息|工具栏|菜单|打开文件|新建|收藏夹?|设置|搜索|地址栏|"
    r"返回|登录|发送|转发|复制链接|刷新|首页|动态|分享|关注|取消|确定|侧边栏|移动|窗口|"
    r"推荐|热门|评论|发布|关闭|下载|历史记录|播放|暂停|工作区|应用|更多|通讯录|表情|"
    r"图像|图层|action|home|new|edit|file|settings|view|search|save|window|tools?)(?:\s|$)", re.I)
_NOISY = re.compile(
    r"[\ufffd\u200b]|(?:[|<>~=_/\\]{3,})|(?:[a-z]:[\\/])|https?://|www\.|@|"
    r"只读到了窗口|点我.{0,5}再试|桌宠手记|虚拟助手桌宠|点击重试|工具栏|"
    r"(?:\d[ .-]*){7,}|(?:账号|密码|实名|邮箱|姓名|电话|联系人|住址|收件人|微信号|QQ号|用户ID|订单号)", re.I)
_ERROR = re.compile(
    r"^(TypeError|ValueError|RuntimeError|SyntaxError|PermissionError|AssertionError|FileNotFoundError|"
    r"KeyError|TimeoutError|ConnectionError|ImportError|ModuleNotFoundError|NameError|IndexError)"
    r"(?:\s*[:：].*)?$")
_TOTAL = re.compile(r"ra\s*n\s+(\d{1,5})\s+tests? in \d+(?:\s*\.\s*\d+)?\s*s", re.I)
_FAILURE = re.compile(r"FAILED\s*\((?:(?:failures|errors|skipped)=\d+[, ]*)+\)", re.I)
_PYTEST = re.compile(r"(?:\d+ (?:failed|passed|skipped|errors?|xfailed|warnings?)[, ]*)+in \d+\.?\d*s.*", re.I)
_CHECK = re.compile(r"^\s*(?:[-*•]\s*)?(\[\s*[xX×✓√]?\s*\]|[☐□☑✅✔✓√])\s*\S")
_PROGRESS = re.compile(r"(?<![\d.])(\d{1,3})\s*%(?![\d.])")
_TASKS = (("下载", "下载"), ("上传", "上传"), ("导出", "导出"), ("渲染", "渲染"), ("解压", "解压"),
          ("编译", "编译"), ("打包", "打包"), ("传输", "传输"), ("复制文件", "复制"), ("安装", "安装"))


def blocked(text: str) -> bool:
    text = unicodedata.normalize("NFKC", text[:6000])
    return bool(_PRIVATE.search(text) or _UNTRUSTED.search(text))


def is_chat(app: str, title: str = "") -> bool:
    return app in _CHAT_APPS or bool(re.search(
        r"(?:^|[-|· ])(?:微信|QQ|飞书|钉钉|聊天|收件箱|邮箱|Discord|WhatsApp|Telegram|Gmail|Outlook)(?:$|[-|· ])",
        title, re.I))


def visual_app(app: str) -> bool:
    return app in _VISUAL_APPS


def prose(text: str, *, ocr: bool) -> list[str]:
    """Select a small body excerpt. Navigation and broken OCR aren't conversation."""
    lines = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not 6 <= len(line) <= 360 or _CHROME.match(line) or _NOISY.search(line) or blocked(line):
            continue
        han = len(re.findall(r"[\u3400-\u9fff]", line))
        if han < 5 and len(re.findall(r"\b[a-zA-Z]{3,}\b", line)) < 5:
            continue
        if (ocr and (re.search(r"[\u3400-\u9fff]\s*\d{2,}\s*$", line)
                     or line.count(" ") >= max(4, len(line) // 4) or re.search(r"[\u3400-\u4dbf亻忄讠冫氵扌纟礻衤犭饣钅辶]", line))):
            continue
        if line not in lines:
            lines.append(line[:180])
    # Favor full clauses near the end of the view, with one line for context.
    if not lines:
        return []
    index = max(range(len(lines)), key=lambda i: (min(42, len(lines[i]))
                + 12 * bool(re.search(r"[，。？、！,.?!]", lines[i])) + i * 0.9))
    return lines[max(0, index - 1):index + 2]


def _terminal(lines: list[str]) -> Cue | None:
    for index in range(len(lines) - 1, -1, -1):
        line = lines[index].strip("= ").strip()
        if _FAILURE.fullmatch(line):
            return Cue("failed", "checks")
        if _PYTEST.fullmatch(line):
            if re.search(r"\b[1-9]\d* (?:failed|errors?)\b", line):
                return Cue("failed", "checks")
            if match := re.search(r"\b(\d{1,5}) passed\b", line):
                return Cue("passed", "checks", value=int(match[1]))
        if line == "OK":
            for item in reversed(lines[max(0, index - 4):index]):
                if total := _TOTAL.fullmatch(item):
                    return Cue("passed", "checks", value=int(total[1])) if int(total[1]) else None
        if error := _ERROR.fullmatch(line):
            return Cue("error", "checks", error[1])
        if re.fullmatch(r"(?:BUILD SUCCESSFUL in .+|BUILD SUCCESS|编译成功|构建成功)", line):
            return Cue("done", "编译", "编译")
        if re.fullmatch(r"(?:BUILD FAILED in .+|BUILD FAILURE|编译失败|构建失败)", line):
            return Cue("failed", "编译", "编译")
    if any(re.fullmatch(r"(?:diff --git a/\S+ b/\S+|[+]{3} b/\S+)", line) for line in lines):
        return Cue("diff", "diff")
    return None


_EMOTES = {
    "击掌": ("好耶！", "happy", "jump"),
    "忍笑": ("噗。", "amused", "hum"),
    "抱抱": ("抱一下。", "comfort", "tail-sway"),
    "期待": ("我也期待！", "love", "peek"),
    "惊讶": ("诶？", "surprised", "surprise"),
    "晚安": ("好梦。", "sleepy", "sleep"),
    "加油": ("加油！", "wave", "happy"),
    "开饭": ("饿啦。", "happy", "hungry"),
    "思考": ("让我想想。", "curious", "think"),
    "好奇": ("咦？", "curious", "peek"),
    "灵感": ("有主意啦！", "proud", "understood"),
    "喜欢": ("喜欢！", "love", "happy"),
}


def chat_excerpt(rows: list[dict[str, str]]) -> list[str]:
    """Only two short, located bubbles. Exclude names from navigation and pasted material."""
    if len(rows) < 2 or any("位置" not in row for row in rows[-2:]):
        return []
    lines = [row["文字"].strip() for row in rows[-2:]]
    if any(not 2 <= len(line) <= 80 or _CHROME.search(line) or _NOISY.search(line) or blocked(line)
           for line in lines):
        return []
    return lines if sum(len(s) for s in lines) >= 9 else []


def chat_emote(action: str, evidence: str, lines: list[str]) -> Reaction | None:
    """Accept only a trusted animation name. Never display the model's text or chat snippet."""
    if not isinstance(action, str) or action not in _EMOTES or not isinstance(evidence, str):
        return None
    if not 2 <= len(evidence) <= 10 or not any(evidence in line for line in lines):
        return None
    text, mood, gesture = _EMOTES[action]
    return Reaction(text, mood, gesture, emote_only=True)


def _exchange(text: str) -> Cue | None:
    # Never put names, quotations or generated summaries of private chats overhead.
    last = "\n".join(text.splitlines()[-2:])
    for name, pattern in (
        ("comfort", r"好累|累瘫|没.{0,3}力气|力气都没|崩溃|顶不住|好难过|有点烦|难受|心疼|压力好大|绷不住了.*哭"),
        ("oops", r"急跌|暴跌|跌停|砸盘|全完了|断魂刀|出大事了"),
        ("laugh", r"哈哈哈|笑死|笑喷|笑不活|乐死|蚌埠住"),
        ("cheer", r"终于.{0,6}(好了|成了|过了|搞定|成功)|太棒了|好耶|拿下了|恭喜|赢了[!！]"),
        ("meal", r"吃点什么|吃啥|干饭|饿死|吃饭去|夜宵|点外卖|吃火锅"),
        ("sleep", r"晚安|先睡啦|困死|早点睡"),
        ("meeting", r"(?:明天|今晚|下午|周末).{0,12}(?:几点|哪儿|见面|集合)|几点(?:出发|碰头|见)"),
    ):
        if re.search(pattern, last):
            return Cue(name, "exchange")
    return None


_RESULT_STATES = {"暂停": "paused", "已暂停": "paused", "等待中": "queued", "排队中": "queued",
                  "已取消": "cancelled", "取消成功": "cancelled", "失败": "failed", "未通过": "failed",
                  "已失败": "failed", "出错": "failed", "完成": "done", "成功": "done",
                  "已成功": "done", "已完成": "done", "完毕": "done", "已完毕": "done"}
_RESULT_LINE = re.compile(
    r"^(?:文件|视频|图片|项目|资源|正在|正在进行)?(" + "|".join(k for k, _ in _TASKS) +
    r")(?:中|进度)?\s*[，,：:·-]?\s*(?:(\d{1,3})%\s*[，,·-]?\s*)?(" +
    "|".join(_RESULT_STATES) + r")(?:\s*[（(]?\s*(\d{1,3})%\s*[)）]?)?[!！。]?$")
_PLAYER_CLOCK = re.compile(r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s*/\s*((?:\d{1,2}:)?\d{1,2}:\d{2})\s*$")


def control_state(app: str, body: str) -> Cue | None:
    """Use counts and playback controls only. Never interpolate a file, song or tab name."""
    if not body or is_chat(app) or blocked(body):
        return None
    if app in {"explorer.exe", "files.exe", "totalcmd64.exe", "dopus.exe"}:
        for line in body.splitlines():
            found = re.fullmatch(r"\s*(?:已选择|已选中|选中了?)\s*(\d{1,4})\s*个项目(?:\s+[\d.]+\s*[KMGT]?B)?\s*",
                                 line, re.I)
            if found and int(found[1]) >= 2:
                return Cue("selected", "files", value=int(found[1]))
    if app in {"vlc.exe", "mpv.exe", "potplayermini64.exe", "potplayermini.exe", "mpc-hc64.exe",
               "wmplayer.exe", "bilibili.exe", "filmsandtv.exe"}:
        for line in body.splitlines():
            clock = _PLAYER_CLOCK.fullmatch(line)
            if not clock:
                continue
            times = [list(map(int, t.split(":"))) for t in clock.groups()]
            if any(max(parts[-2:]) >= 60 for parts in times):
                continue
            elapsed, total = [sum(n * 60**i for i, n in enumerate(reversed(parts))) for parts in times]
            if not 0 <= elapsed < total or total < 60:
                continue
            if re.search(r"(?m)^\s*(?:正在缓冲|缓冲中|buffering)(?:\s*\d{1,3}%)?\s*$", body, re.I):
                return Cue("buffering", "playback")
            if elapsed < 10 or total - elapsed < 15:
                return Cue("opening" if elapsed < 10 else "ending", "playback", total=total)
    return None


def detect(text: str, *, chat: bool, terminal: bool) -> Cue | None:
    if not text or blocked(text):
        return None
    if chat:
        return _exchange(text)
    lines = text.splitlines()
    if terminal and (result := _terminal(lines)):
        return result
    marks = [m for line in lines if (m := _CHECK.match(line))]
    if len(marks) >= 2:
        completed = sum(any(t in m[1] for t in "xX×☑✅✔✓√") for m in marks)
        # Two different lists of the same length can occupy the same pane.
        labels = (m.string[m.end(1):].strip().casefold() for m in marks)
        return Cue("list", "list", value=completed, total=len(marks), list_id=digest("\n".join(labels)))
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i]
        if len(line) > 60:
            continue
        status = _RESULT_LINE.fullmatch(line.strip())
        if status:
            operation, before, state, after = status.groups()
            amount = int(before or after or 0)
            if before and after or amount > 100 or (_RESULT_STATES[state] == "done" and 0 < amount < 100):
                return None
            name = dict(_TASKS)[operation]
            return Cue(_RESULT_STATES[state], name, name, amount if _RESULT_STATES[state] == "paused" else 0)
        if (percent := _PROGRESS.search(line)) and 0 < int(percent[1]) < 100:
            nearby = " ".join(lines[max(0, i-1):i+2])
            if i + 1 < len(lines):
                following = _RESULT_STATES.get(lines[i + 1].strip())
                if following in {"paused", "cancelled", "failed", "queued"}:
                    for keyword, name in _TASKS:
                        if keyword in line and re.search(r"正在|进度|剩余|进行中", line):
                            return Cue(following, name, name, int(percent[1]) if following == "paused" else 0)
            if re.search(r"暂停|失败|取消|出错|未完成|等待中|排队中|(?:如果|为什么|能否|假设)|[?？]", nearby):
                return None
            for keyword, name in _TASKS:
                if keyword in nearby and re.search(r"正在|进度|剩余|进行中|请稍候|速度", nearby):
                    return Cue("last_bit" if int(percent[1]) >= 95 else "progress",
                               name, name, int(percent[1]))
    return None


_ASIDES = {
    "comfort": ("comfort", "我把尾巴垫这儿，累了靠一靠。", "先歇会儿吧。翅膀借你挡一阵风。", "陪我一会儿", "好，我就坐这儿。", "love"),
    "oops": ("surprised", "这一下，我筷子都悬在半空了。", "转折来得有点急，我的角差点磕到。", "", "", "happy"),
    "laugh": ("amused", "隔着气泡都能听见笑声，传染给我了。", "糟了，憋笑的时候尾巴会出卖我。", "憋住", "噗。没憋住。", "amused"),
    "cheer": ("happy", "好耶！尾巴已经替我鼓掌了。", "听着就开心，给这一下配点小烟花！", "击掌", "啪！接住啦。", "proud"),
    "meal": ("happy", "一聊到吃的，我这双筷子就自动上线。", "刚才还不饿的。听见吃的，突然空了个胃。", "分你一口", "一口就好。啊——", "love"),
    "sleep": ("sleepy", "这声晚安有点催眠，我也打了个哈欠。", "晚安两个字，读得我翅膀都收起来了。", "", "", "happy"),
    "meeting": ("curious", "约时间这事，我的饭点倒是从来没变过。", "每次约见面，我都好奇谁会第一个到。", "", "", "happy"),
    "diff": ("curious", "改动里我最爱看减号。删掉一大段还照跑，爽。", "看改动时，我总忍不住先翻被删掉的那半边。", "", "", "happy"),
}


def tone_for(identity: dict) -> str:
    for key in ("tone_preset", "personality", "tone"):
        value = str(identity.get(key, "")).casefold()
        for tone, markers in (
            ("quiet", ("安静", "寡言", "quiet", "reserved", "calm")),
            ("gentle", ("温柔", "暖心", "gentle", "warm")),
            ("dry", ("毒舌", "吐槽", "sarcastic", "dry")),
            ("cool", ("高冷", "冷淡", "cool")),
            ("playful", ("俏皮", "活泼", "傲娇", "幽默", "playful", "witty")),
        ):
            if any(marker in value for marker in markers):
                return tone
    return ""


def respond(cue: Cue, host: str, previous: Beat | None, tone: str = "") -> Reaction:
    fish = host == "deepseekharness"
    quiet = tone in {"cool", "quiet"}
    changed = cue.follows(previous)
    name = cue.subject
    if cue.kind == "selected":
        text = (f"一口气选了 {cue.value} 项，鼠标这趟得开大巴。"
                if fish else f"选中 {cue.value} 项。鼠标现在是领队了。")
        return Reaction(text, "amused", "peek")
    if cue.kind == "buffering":
        return Reaction("剧情还没动，加载圈先跳了支舞。" if fish else
                        "整幅画面里，只有缓冲圈在努力表演。", "amused", "waiting")
    if cue.kind == "opening":
        return Reaction("才开场，零食袋先把第一句台词抢了。" if fish else
                        "才刚开场，最适合偷偷押一个结局。", "curious", "peek")
    if cue.kind == "ending":
        return Reaction("就剩个片尾巴了，我可舍不得跳过。" if fish else
                        "快到末尾了，要不要蹲一只彩蛋？", "curious", "peek")
    if cue.kind == "paused":
        close = cue.value >= 90
        text = (f"{name}都到 {cue.value}% 了，居然在终点线前坐下了。" if close and fish
                else f"{name}暂停在 {cue.value}%。终点线就在旁边等它。" if close
                else f"{name}按了暂停，进度条也有午休啊。" if fish
                else f"{name}暂停了。进度条得到了片刻宁静。")
        return Reaction(text, "amused" if not quiet else "curious", "waiting")
    if cue.kind == "queued":
        return Reaction(f"{name}还在排队，我先去给它占个位。" if fish else
                        f"{name}在排队，看来进度条也要等叫号。", "curious", "waiting")
    if cue.kind == "cancelled":
        return Reaction(f"{name}取消了，进度条提前下班。" if fish else
                        f"{name}取消了。这次的终点是个折返点。", "curious", "tail-sway")
    if cue.kind == "error":
        return Reaction(choice((
            f"{name} 又来报到了。" if previous and previous.kind == "error"
            else f"报错是 {name}。我把小黄鸭请来了。", f"这条 {name} 报错有点扎眼，我陪你盯着。",
        )) if not quiet else f"{name} 报错。我陪你看。", "curious", "recheck",
            "你当小黄鸭", "嘎。刚才那一步，你本来想让它做什么？", "curious")
    if cue.kind == "failed":
        job = name or "测试"
        return Reaction(f"{job}没过，先喘口气。" if quiet or tone == "gentle" else choice((
            f"{job}没过。我先把庆功饭盖上，保温。",
            f"这轮{job}翻车了。小黄鸭就位，随时听你捋。",
        )) if fish else f"这轮{job}没过，我先把小彩旗收一下。", "comfort", "recheck",
                        "陪我排查", "好。出错前最后一个符合预期的结果，是哪一步？", "curious")
    if cue.kind == "passed":
        count = f"{cue.value} 个测试"
        if changed:
            text = (f"刚才还没过，这回 {count} 过了！庆功饭开盖！" if fish else
                    f"刚刚还没过，这回 {count} 全绿了！小彩旗可以拿出来了。")
        elif quiet:
            text = f"{count} 都过了。漂亮。"
        else:
            text = choice((f"{count} 全过了，给键盘放个小假？", f"{count}，一个都没掉队！",
                           f"{count} 全过！这声好耶我先喊。" if fish else f"{count} 都过啦。值得甩两下尾巴！"))
        return Reaction(text, "proud" if not changed else "happy", "dance" if changed else "proud",
                        "击个掌", "啪！鱼鳍也是能击掌的。" if fish else "啪！这一下，龙爪轻轻的。", "happy")
    if cue.kind == "list":
        left = cue.total - cue.value
        if left == 0:
            return Reaction("最后一个钩也打上啦！" if changed else f"这 {cue.total} 个钩看着真舒坦。",
                            "happy", "dance", "收工", "那我宣布，尾巴也下班。", "proud")
        if changed and previous:
            delta = cue.value - previous.value
            text = f"又勾掉 {delta} 项，就差最后一项啦！" if left == 1 else f"又勾掉 {delta} 项，清单在变短诶。"
        elif cue.value:
            if fish:
                text = f"已经勾掉 {cue.value} 项，剩下 {left} 个小方框。" if left > 1 else "就剩一个空格。我替它紧张。"
            else:
                text = f"完成了 {cue.value} 项，还差 {left} 项就能把清单收起来了。"
        else:
            text = f"{cue.total} 个小方框排排坐。谁先领第一个钩？"
        return Reaction(text, "proud" if cue.value else "curious", "understood" if changed else "peek",
                        "给我加油", "拿下一格算一格，我给你摇旗！" if not quiet else "稳稳来。我在。", "wave")
    if cue.kind in {"last_bit", "progress"}:
        if cue.kind == "last_bit":
            text = (choice((f"{name}到 {cue.value}% 了。最后这点路是爬过去的吧？",
                            f"{name}到 {cue.value}% 啦，剩下的能拿尾巴推吗？")) if fish
                    else f"{name}已经 {cue.value}% 了。我盯着最后这 {100 - cue.value}%，看它还要磨蹭多久。")
        else:
            text = f"{name}才走到 {cue.value}%。我先替进度条跑两步。" if fish else f"{name}到 {cue.value}% 了，跟我比比谁先到头？"
        return Reaction(text, "amused" if cue.kind == "last_bit" else "curious", "waiting",
                        "推一把", "嘿咻！我只负责加油，速度还得靠它自己。", "amused")
    if cue.kind == "done":
        text = (f"刚才那条进度条终于到头了，{name}完成！" if changed and name != "编译"
                else f"{name}完成，进度条可以躺平了！" if fish and not quiet
                else f"{name}完成。这回可以把等候区的椅子收起来了。" if not quiet
                else f"{name}完成，漂亮。")
        if changed and previous and previous.kind in {"last_bit", "progress"} and not fish:
            text = f"刚才还停在 {previous.value}%，现在{name}完成了。可以松口气了。"
        if changed and previous and previous.kind == "failed":
            text = f"刚才卡住的{name}，这回过了！"
        return Reaction(text, "happy", "jump", "庆祝一下", "好耶！这支舞送给你。", "proud")
    mood, first, second, button, answer, end = _ASIDES[cue.kind]
    line = first if fish else second
    if tone in {"quiet", "cool", "gentle"}:
        line = {
            "comfort": "累了就靠一会儿，我在。", "oops": "有点突然。缓一缓。", "laugh": "我也没忍住。",
            "cheer": "真好。替你开心。", "meal": "说起吃的，我也饿了。", "meeting": "碰面前记得对好时间呀。",
            "sleep": "好梦。", "diff": "我陪你再看一遍改动。",
        }[cue.kind]
    return Reaction(line, mood, "hungry" if cue.kind == "meal" and fish else "", button, answer, end)


def pose_for(reaction: Reaction, animations: dict) -> str | None:
    """Use the installed animal's motion set, including the smaller atlas."""
    options = {
        "happy": ("native-happy", "native-dance", "jumping", "waving"),
        "curious": ("native-peek", "native-think", "review", "waiting"),
        "amused": ("native-hum", "native-dance", "jumping", "waving"),
        "proud": ("native-proud", "native-understood", "review", "jumping"),
        "surprised": ("native-surprise", "native-shock", "jumping"),
        "annoyed": ("native-pout", "native-protest", "failed"),
        "sleepy": ("native-sleep", "waiting"),
        "shy": ("native-sorry", "waving"),
        "love": ("native-happy", "waving", "jumping"),
        "sad": ("native-sad", "failed"),
        "comfort": ("native-tail-sway", "native-sorry", "waving", "waiting"),
        "wave": ("waving", "native-happy"),
    }
    preferred = f"native-{reaction.gesture}"
    if reaction.gesture and preferred in animations:
        return preferred
    usable = [pose for pose in options.get(reaction.mood, ()) if pose in animations]
    return choice(usable) if usable else None


_HOLLOW = re.compile(
    r"界面|内容区|菜单|导航栏|工具栏|状态栏|客户端|截图|窗口|屏幕|桌宠|标题栏|聊天记录|"
    r"你(?:在|正在)(?:查看|浏览|操作|使用)|(?:我|刚才)(?:注意到|看见|看到)|"
    r"这(?:是一个|段话|段文字|里在|里有|里显示)|显示了|用户|根据|建议|应该|记得|需要注意|"
    r"我们可以|作为|无法|不能确定|没有足够|好像是|很有意思[！!。.]?$|"
    r"没(?:有)?(?:看|读)到|不知道|输入框|看起来|(?:给你|帮你)(?:打开|发送|删除|运行|执行|修改)|"
    r"删掉|删除|运行命令|请你|执行|打开软件|[{}<>]|([\u3400-\u9fff])\1{3,}")
_UNSAFE = re.compile(
    r"(?:账号|帐号|地址|口令|密码|私信|姓名|联系方式|人名|手机号|密钥|银行卡|登录|身份证|支付|"
    r"IP地址|住址|终端命令|令牌|已隐藏|个人信息)|[\d@#\\]|https?:|www\.|[a-zA-Z]{5,}", re.I)
_ABSTRACT = re.compile(r"^(?:这个|那个|什么|这里|当前|现在|信息|界面|操作|图片|画面|视频|内容|桌面|文章|用户|我们|他们|你们|有点|可以|工具|文件|软件|好像|有关|一个|今天|明天|测试|示例|说明)$")

def _expression(line: str) -> str:
    for mood, pattern in (
        ("comfort", "辛苦|心疼|抱抱|难过|委屈|不着急"),
        ("sleepy", "瞌睡|睡觉|哈欠|困了"),
        ("love", "喜欢|想吃|馋|好吃|开胃|可爱|心动|漂亮|好美|温柔|浪漫"),
        ("amused", "笑|哈哈|没忍住|绷不住|偷偷|竟然|居然"),
        ("proud", "厉害|拿手|赢了|搞定|得意|不愧|太棒"),
        ("surprised", "震惊|吓|没想到|天啊"),
        ("curious", "怎么|好奇|是不是|要是|谁|吗|？"),
    ):
        if re.search(pattern, line):
            return mood
    return "happy"


def _has_anchor(line: str, item: str) -> bool:
    """A model may nominate one subject, then respond to its neighbor in the same clause."""
    other = re.sub(r"[^\u3400-\u9fff]", " ", item)
    anchors = set()
    for i in range(len(other) - 1):
        fragment = other[i:i+2]
        if (" " not in fragment and fragment in line and not _ABSTRACT.fullmatch(fragment)
                and not re.search(r"[的是在我你他她它着到有也要了能个让这那]", fragment)):
            anchors.add(fragment)
    return len(anchors) >= 2


def with_invitation(thought: Reaction, host: str) -> Reaction:
    """A tiny local exchange can follow certain remarks without re-reading or opening apps."""
    fish = host == "deepseekharness"
    if thought.button:
        return thought
    if re.search(r"米饭|白饭|好吃|馋|甜点|蛋糕|菜谱|拌饭|热可可|火锅|奶茶|点心", thought.text):
        return Reaction(thought.text, "love", "hungry", "分你一口",
                        "啊呜！我连碗都自己带好了。" if fish else "我小口一点。好吃的要给你留一半。", "happy")
    if re.search(r"望远镜|星空|星星|银河|土星|星环|月亮|流星|星座", thought.text):
        return Reaction(thought.text, thought.mood, "peek", "一起看",
                        "那就挤一挤。下一颗流星的愿望归你。" if fish else "靠近点，我拿翅膀替你挡风。", "love")
    if re.search(r"小猫|小狗|水獭|兔子|仓鼠|小鸭|毛茸茸|小熊|熊猫", thought.text):
        return Reaction(thought.text, thought.mood, "peek", "你也可爱",
                        "咳，那我勉强并列第一。" if fish else "你再说一遍，我刚才尾巴摇得太响了。", "shy")
    return thought


def grounded_reply(evidence: str, reply: str, lines: list[str], *, visual: bool = False) -> Reaction | None:
    """Check actual support in the selected paragraph, not a title or sidebar."""
    if not all(isinstance(value, str) for value in (evidence, reply)):
        return None
    key, line = evidence.strip(), reply.strip()
    if not (2 <= len(key) <= 12 and 7 <= len(line) <= 46 and line[-1] in "！!？?。…~～"):
        return None
    if (_ABSTRACT.fullmatch(key) or _HOLLOW.search(line) or _UNSAFE.search(line)
            or _NOISY.search(line) or blocked(line) or re.search(r"(.{2,5})\1\1", line)
            or not re.search(r"[\u3400-\u9fff]{2}", key)):
        return None
    if visual:
        if key not in line or re.search(r"文字|写着|上写|标识|名字|头像|眼神|长相|年纪|性别|性格|长得|看上去是|[“”「」]", line):
            return None
        # A local visual model sometimes squeezes a color and a geometric
        # shape into an unnatural two-character shorthand.
        line = re.sub(r"([红橙黄绿蓝紫黑白灰])圆(?=[在正像躲挂到和从落飘，。])", r"\1色圆圈", line)
    elif not any(key in item and (key in line or _has_anchor(line, item)) for item in lines):
        return None
    if (not visual and re.search(r"白饭|米饭|小鱼干|饭碗|炒饭|吃饭", line)
            and not any(re.search(r"饭|鱼干|肚子|菜谱|好吃|美食|夜宵|料理|食物", part) for part in lines)):
        return None
    plain = re.sub(r"\W", "", line)
    if len(plain) < len(key) + 3:
        return None
    for item in lines:
        sentence = re.sub(r"\W", "", item)
        if plain in sentence:
            return None
        # Keep a short shared subject if there is also a substantial new thought.
        # Reject near-copies, quotations and long verbatim runs.
        width = min(14, max(8, len(plain) - 9))
        if any(plain[i:i + width] in sentence for i in range(len(plain) - width + 1)):
            return None
    return Reaction(line, _expression(line))


def title_reaction(subject: str, *, video: bool, fish: bool) -> Reaction | None:
    """Only use an explicitly recognized media/document heading. Never quote a chat title."""
    if not ((3 if video else 5) <= len(subject) <= 58) or _NOISY.search(subject) or blocked(subject):
        return None
    if re.search(r"手绘|动画|分镜|走路|运镜|逐帧|角色动作", subject):
        thought = "我想偷学两步，先盯脚尖！" if fish else "我好奇它怎么处理尾巴的惯性。"
    elif re.search(r"对比|实测|评测|测评", subject):
        thought = "把结论遮上盲选一回，会选到同一个吗？"
    elif re.search(r"食谱|菜谱|厨房|下饭|美食|烹饪", subject):
        thought = "开饭的时候叫我，我自带碗！" if fish else "看到一半就饿了怎么办？"
    elif re.search(r"教程|指南|手册|配置步骤", subject):
        thought = "我赌最容易漏的是第一步的小字。"
    elif video:
        thought = choice(("光看这名字，我想先猜结局。", "这个我想跟你挤个前排。", "片名把我钓过来了。"))
    else:
        return None
    return Reaction(f"「{subject}」？{thought}", "curious", "peek")
