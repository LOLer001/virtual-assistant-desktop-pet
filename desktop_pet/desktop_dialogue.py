"""Ground one playful observation in an activity visible in the current window.

The local reader sees only this sample. A display receipt has no raw window
text, title, contact, speaker attribution or access to a conversation store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations
import os
import re
import sys
import time
import unicodedata

from . import desktop_reactions as reactions
from .desktop_attention import digest
from .window_scene import Scene, conversation, measurements
from .workflows import private_input


@dataclass(frozen=True)
class Decision:
    reason: str
    reaction: reactions.Reaction | None = field(default=None, repr=False)
    reference: bytes = field(default=b"", repr=False)
    support: tuple[bytes, ...] = field(default=(), repr=False)


# These categories describe a surface, never a specific foreground title.
SURFACES = {"work": "工作区", "editor": "编辑区", "web": "网页正文", "sheet": "表格区",
            "terminal": "终端输出", "document": "文档正文", "canvas": "图画工作区",
            "slide": "幻灯片", "photo": "图片查看器", "video": "播放画面",
            "message": "消息内容（只代表提到的事）", "other": "当前内容"}
MOODS = {"认真": "curious", "好奇": "curious", "开心": "happy", "想笑": "amused", "惊讶": "surprised",
         "心疼": "comfort", "得意": "proud", "喜欢": "love", "困了": "sleepy"}


def snapshot_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "scene": {"type": "string", "maxLength": 30},
            "caption": {"type": "string", "maxLength": 38},
            "mood": {"type": "string", "enum": [*MOODS, "安静"]},
        },
        "required": ["scene", "caption", "mood"],
        "additionalProperties": False,
    }


EXAMPLES = (
    {"scene": "刚晒好衣服又下雨", "caption": "好嘛，白甩干了，还加了趟漂洗。", "mood": "心疼"},
    {"scene": "电影没开始，爆米花吃光了", "caption": "正片还没登场，零食先谢幕了。", "mood": "想笑"},
)
_EXPRESSION = ("妙喻", "吐槽", "共鸣", "好奇", "照读", "万能句", "不合时宜")


def check_schema(count: int, *, visual: bool = False, direct: bool = False) -> dict:
    # The independently identified event stays in memory just for this check.
    ids = [str(i + 1) for i in range(count)]
    limit = min(count, 5 if direct else 2)
    sources = ["画面"] if visual else ["+".join(group) for size in range(1, limit + 1)
                                      for group in combinations(ids, size)]
    return {
        "type": "object",
        "properties": {
            "事件": {"type": "string", "maxLength": 24},
            "贴切": {"type": "string", "enum": ["是", "否"]},
            "依据": {"type": "string", "enum": [*sources, "无"]},
            "表达": {"type": "string", "enum": list(_EXPRESSION)},
        },
        "required": ["事件", "贴切", "依据", "表达"],
        "additionalProperties": False,
    }


# These are interface and privacy exclusions. They do not decide the topic or mood.
_CHROME = re.compile(
    r"^(?:对话|消息|联系人|通讯录|工作台|工作区|收藏|搜索|返回|复制|分享|转发|引用|回复|发送|编辑|"
    r"删除|重新生成|更多|查看详情|查看原图|已读|未读|已撤回|正在输入|正在思考|工具栏|新对话|"
    r"置顶|全部|输入消息|表情|图片|语音|文件|粘贴|侧边栏|自动|建议|手记|待机|探头看看|"
    r"点击发送|发送给|重新发送|打开侧边栏|新建会话|昨天|今天|发送消息|[上下午晚]+|"
    r"[\s\[\]【】.·…()（）:：\d/\\-]+)(?:[\s…。.]+)?$|^(?:按下|按|使用).{0,15}(?:发送|换行)|"
    r"^(?:ctrl|shift|enter|esc|alt)\b|^.+撤回了[一条]+消息$", re.I)
_MENU = re.compile(
    r"(?:文件|编辑|视图|格式|选择|工具|帮助|窗口|查找|选项|显示|收藏|菜单|插入|设置|"
    r"file|edit|view|format|tools|help|window|search|settings|insert|navigate)(?:\([a-z]\))?", re.I)


def only_controls(line: str) -> bool:
    """OCR often groups an entire menu strip into a single plausible sentence."""
    items = re.split(r"[\s|·•/]+", unicodedata.normalize("NFKC", line).strip())
    return all(_MENU.fullmatch(word) or _CHROME.fullmatch(word) for word in items)


_SENSITIVE = re.compile(
    r"密[钥码]|验证码|口令|口訣|助记词|私钥|登录|二维码|账号|帐号|账户|网银|银行卡|身份证|证件号|"
    r"手机号|联系方式|详细地址|邮箱|住址|收件人|联系人|订单号|姓名|电话|付款|收款|转账|发票|病历|"
    r"[\w.+-]+@|[@＠]|(?:https?|file)[:：]|www[.]|[a-z]:[\\/]|[\\/][\w.-]+[\\/]|"
    r"\b(?:password|token|secret|api[_ -]?key|cookie|authorization|bearer)\b|[A-Za-z0-9_-]{18,}|"
    r"(?:\d[ -]?){5,}|(?:[零〇一二三四五六七八九幺]{7,})|已隐藏|联系我|发给我", re.I)

_PERSON = re.compile(
    r"[\u3400-\u9fff]{1,3}(?:总监|先生|女士|经理|同学|老师|主任|师傅|博士|总工)|"
    r"(?:我叫|叫我|姓名是|名字是|网名|昵称|用户名|微信号|扣扣号|群号)|"
    r"(?<![一二三四五六七八九十])(?:老|小|阿)[王李张刘陈杨黄赵吴周徐孙马朱胡郭何林罗高谢郑梁许宋唐韩冯邓曹彭曾萧肖田董袁潘于蒋蔡余杜]")
_NO_REPLY = re.compile(
    r"[“”‘’「」『』《》<>{}@#\\\d]|[A-Za-z]{4,}|"
    r"聊天记录|聊天框|对话框|发消息|帮你发|帮你开|我会帮|你正在|你在看|通过屏幕|你们在聊|"
    r"(?:有意思|真特别|挺好玩)[。!！?？]?$|我看到|我注意到|我听见|你说的|对方说|你朋友|他叫|她叫|你同事|你老板|"
    r"系统提示|这段话|截图|作为助手|这很有意思|加油加油|我会记住|执行|点开|打开软件|"
    r"已发送|已完成操作|无法判断|读不清|看不清|不太清楚|内容不足|不方便透露|私人信息|"
    r"([一-鿿]{2,5})(?:没(?:有)?|不(?:是)?)\1|(.{2,6})\2\2")
_NONSEMANTIC = re.compile(r"[\W_]+", re.UNICODE)


_TRACE_UNTIL = time.monotonic() + 600 if os.getenv("DESKTOP_PET_OBSERVATION_TRACE") == "1" else 0
_EVENTS = frozenset({"sample", "changed", "no_material", "dedup", "protected", "newer_text", "ready",
                     "invalid", "unsafe", "quiet", "unavailable", "unsupported", "copied", "repeat",
                     "peek", "cancelled", "displayed", "stale", "hidden", "no_frame", "timeout",
                     "generic", "speak", "remembered", "unverified", "mismatch", "scene", "basis", "visual",
                     "api", "api_check", "api_error", "api_ready", "api_blocked", "api_displayed", "api_stale",
                     "reading", "return_visit", "same_screen", "cooldown", "screen_idle", "read_failed",
                     "read_started", "checked_rows", "shown_badge", "declined", "single_pass",
                     "switched_before", "switched_visible"})


def event(reason: str, *counts: int) -> None:
    """Opt-in ten-minute stdout trace, allowing only event codes and integer counts."""
    if (_TRACE_UNTIL and time.monotonic() < _TRACE_UNTIL and sys.stdout is not None
            and reason in _EVENTS and all(type(n) is int for n in counts)):
        try:
            print("pet-observation", time.strftime("%H:%M:%S"), reason, *counts, flush=True)
        except (OSError, ValueError):
            pass


def sensitive(text: str) -> bool:
    return bool(_SENSITIVE.search(text) or reactions.blocked(text) or private_input(text) != text)


_GARBAGE = re.compile(r"[\ufffd\u200b亻忄讠冫氵扌纟礻衤犭饣钅辶]|[=|<>{}]{3,}")
_TIMESTAMPS = re.compile(r"^(?:(?:上午|下午|昨天|今天|前天)\s*)?\d{1,2}:\d{2}(?::\d{2})?(?:\s+|$)")
_UI_TIME = re.compile(r"^(?:(?:星期|周)[一二三四五六日天]|(?:\d{1,2}月)?\d{1,2}日)(?:[ \d:]+)?$")
_NAME = re.compile(r"^[^\s:，。！？!?]{1,12}:\s+")


def _detail(raw: str, *, private: bool) -> str:
    if not isinstance(raw, str) or len(raw) > 240 or sensitive(raw) or _GARBAGE.search(raw):
        return ""
    parts = []
    for line in raw.splitlines():
        line = _TIMESTAMPS.sub("", " ".join(unicodedata.normalize("NFKC", line).split()))
        if private:
            line = _NAME.sub("", line)
        if line and not _UI_TIME.fullmatch(line) and not _CHROME.search(line) and not only_controls(line):
            parts.append(line)
    text = "".join(parts)
    if (len(text) > (120 if private else 180) or len(_NONSEMANTIC.sub("", text)) < 4
            or _PERSON.search(text) or sensitive(text)):
        return ""
    return text


def excerpt(lines: list[str], *, private: bool, reference: bytes = b"") -> list[str]:
    """Select visible facts only. Never concatenate separate chat messages."""
    usable = list(dict.fromkeys(v for line in lines if (v := _detail(line, private=private))))
    if reference:
        return [line for line in usable if fingerprint(line) == reference][:1]
    if not usable:
        return []
    if private:
        return [max(usable, key=lambda v: min(len(v), 50))]
    ranked = sorted(range(len(usable)), key=lambda i: (
        bool(_CONCRETE.search(usable[i])), min(56, len(usable[i]))), reverse=True)
    return [usable[i] for i in sorted(ranked[:3])]


def visible_item(window, rows: list[dict], *, reference: bytes = b"") -> list[str]:
    """Use one prominent visible object in a messaging client, without a sender or timeline."""
    visual = getattr(window, "visual_lines", ())
    if not visual:
        return excerpt([row["文字"] for row in rows if "位置" in row], private=True, reference=reference)
    boxes = [v for v in visual if v.lane in {"outgoing", "incoming"} and .12 <= v.y < .83
             and v.x < .94 and v.x + v.width / 2 > .24]
    if not boxes:
        boxes = [v for v in visual if .26 <= v.x < .82 and .16 <= v.y < .76 and v.width >= .095
                 and len(re.findall(r"[一-鿿]", v.text)) >= 6]
    if any(sensitive(v.text) for v in boxes):
        return []
    # Rank by position and size rather than who wrote it or when it arrived.
    items = [(v, t) for v in boxes if (t := _detail(v.text, private=True))]
    if reference:
        # Checking visibility must not choose a new subject. Even when a bigger
        # element appears, the original object can still be clearly on screen.
        return [text for _, text in items if fingerprint(text) == reference][:1]
    if not items:
        return []
    _, chosen = max(items, key=lambda pair: min(22, len(pair[1])) - 18 * abs(.5 - pair[0].y)
                    + 12 * bool(_CONCRETE.search(pair[1])))
    return [chosen]


def work_lines(visible) -> list[str]:
    """Read the document column in visual order without a row of footer controls."""
    body = sorted((v for v in visible if .073 < v.y + v.height and v.y < .93
                   and v.x < .88 and (v.x + v.width > .245 or v.width > .18)),
                  key=lambda v: (v.y, v.x))
    result = []
    for row in body:
        # A row of short, widely separated labels is usually a control strip.
        # Do not discard short corrections, questions or single-line replies.
        small = row.width < .145 and len(row.text.strip()) <= 14
        if small and not re.search(r"[。，、,？！?!…]", row.text):
            peers = sum(1 for other in body if abs(other.y - row.y) < .011 and other.width < .145)
            if peers >= 3 or (row.y >= .855 and peers >= 2):
                continue
        result.append(row.text)
    return result


def fingerprint(text: str) -> bytes:
    return digest(re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))) if text else b""


def source_visible(reference: bytes, lines: list[str]) -> bool:
    return bool(reference and any(fingerprint(line) == reference for line in lines))


_EMPTY_COMMENT = re.compile(
    r"^(?:哇|哎|嗯|诶|哈+|嘿|确实|原来如此|加油|真好|好耶|太棒了|我懂|辛苦了|替你开心|有点意思|"
    r"真不容易|好奇|真好奇|看着就|我也觉得|太有意思了|真有趣|感觉不错|我也一样|说得对|挺好的|是这样|"
    r"真让人期待|我也想知道|有道理|[呢吧呀啊啦哦嘛哇嗯~…!?，。,\s])+$")
_CANNED = re.compile(
    r"听起来你|我能理解你的|我理解你的|建议你|希望你能|不妨试试|记得要|作为一个|真是个|"
    r"你一定[很是]|我猜你|你现在一定|要不要我帮|我来帮|你可以尝试|我随时都在|你的感受|"
    r"值得[你我]去|这说明了|祝你|请问|让我们一起|简直就像|真让人好奇|这可真是|这是怎么回事呢")


def _safe_reply(raw: str, lines: list[str], private: bool) -> tuple[str, str]:
    reply = unicodedata.normalize("NFKC", raw).strip()
    if sensitive(reply) or _PERSON.search(reply) or re.search(r"[\r\n]", reply):
        return "", "unsafe"
    if _NO_REPLY.search(reply):
        return "", "invalid"
    words = _NONSEMANTIC.sub("", reply)
    if not 5 <= len(words) <= 34 or not re.search(r"[一-鿿]{2}", words):
        return "", "invalid"
    if _CANNED.search(reply) or _EMPTY_COMMENT.fullmatch(reply):
        return "", "generic"
    for original in lines:
        text = _NONSEMANTIC.sub("", original)
        matching = SequenceMatcher(None, text, words, autojunk=False)
        if (words in text or matching.find_longest_match().size >= (5 if private else 9)
                or (len(text) >= 6 and text in words)
                or (len(text) >= 5 and matching.ratio() >= .73)):
            return "", "copied"
    if reply[-1] not in "?!。…~":
        if reply[-1] in "，、,和的就却有":
            return "", "invalid"
        reply += "。"
    return reply.replace("?", "？").replace("!", "！").replace(",", "，"), ""


_AS_DIALOGUE = re.compile(
    r"上一句|接着说|你刚才说|你刚刚说|上次聊|你俩|对方|你们俩|上回说|还记得|我记得你|"
    r"你刚才在|你刚刚在|你问我|建议先|可以试试|回复他|回复她|跟他说|跟她说|我替你|你一定")
_PLAIN = re.compile(
    r"^(?:这个|那个|这|那)?.{0,9}(?:(?:可真|真|好|还挺|太|挺|很|有点|这么)(?:好看|有趣|特别|好玩|厉害|"
    r"有意思|棒|酷|可爱|妙|神奇|漂亮|精彩|吸引人|不错)|(?:我)?(?:也)?(?:想看看|想试试|喜欢|好奇))[呢哇呀吧啊嘛哦诶啦了!！。~？?…]*$")
_HOSTILE = re.compile(
    r"你(?:疯了|没疯|真笨|脑子|真蠢|活该|有病|真傻|真菜|废物|真废|去死)|"
    r"(?:掐|勒|砍|拧|扭|摔|剁|割)(?:得|到|成|个|了)?(?:死|残|断|伤)|"
    r"自杀|自残|暴毙|上吊|跳楼|杀人|杀了|鲜血|血淋淋|脑浆|骨折|断头|尸体|丧命")
_CONCRETE = re.compile(r"正在|已[经完]|成[功了]|遇到|未[能完]|还没|失败|无法|错误|排队|暂停|取消|"
                       r"卡住|只剩|变成|对比|选中|调[整试]|修改|比.+[慢快高低]|终于|[却但]|重新|[被把]|"
                       r"\d+\s*%|failed|running|processing|error|passed|paused|completed", re.I)
_BAD_OUTCOME = re.compile(r"未(?:能|通过|成功|完成)|没(?:有)?(?:过|成功|完成|通过)|失败|报错|出错|不通过|无法|"
                           r"\bfailed\b|\b[1-9]\d* errors?\b", re.I)
_DONE = re.compile(r"已(?:经)?(?:完成|通过|成功)|全(?:部)?(?:绿|过|通过)|(?:导出|下载|上传|测试|编译|构建|安装)(?:好了|完成|成功|通过)|"
                   r"大功告成|(?:总算|终于)(?:过了|成功|搞定|完成|传上去|传完|搞定了|压好)|\bbuild successful\b", re.I)
_WAITING = re.compile(r"排队|等待|进行中|请稍候|还差|尚未|暂[停缓]|未开始|正在(?:导出|上传|下载|安装|渲染|编译)|"
                      r"\b(?:queued|pending|paused)\b", re.I)


def outcome_conflict(source: str, caption: str, mood: str) -> bool:
    """Hard stops for unambiguous reversals even if a model approves one."""
    # The user can see an earlier failure and a current recovery in a single
    # snapshot. Only an explicit new status supersedes an earlier one.
    for marker in reversed(list(re.finditer(r"现在|这次|本次|重试后|后来|最终|最后|终于", source))):
        latest = source[marker.start():]
        if _BAD_OUTCOME.search(latest) or _DONE.search(latest) or _WAITING.search(latest):
            source = latest
            break
    failed = bool(_BAD_OUTCOME.search(source))
    done = bool(_DONE.search(source)) and not failed
    pending = bool(_WAITING.search(source)) and not done
    if (failed or pending) and _DONE.search(caption) and not _BAD_OUTCOME.search(caption):
        return True
    if done and _BAD_OUTCOME.search(caption):
        return True
    return (failed and (mood in {"得意", "开心"} or
                        bool(re.search(r"恭喜|庆祝|撒花|活该|笑死|哈哈哈", caption))))


def draft(result: object, lines: list[str], *, private: bool) -> Decision:
    """Validate an untrusted draft. It is never eligible for display by itself."""
    if (not isinstance(result, dict) or set(result) != {"scene", "caption", "mood"}
            or any(not isinstance(v, str) for v in result.values())):
        return Decision("invalid")
    if result["mood"] == "安静" or not result["caption"].strip():
        return Decision("quiet")
    fact = result["scene"].strip()
    if (result["mood"] not in MOODS or len(result["caption"]) > 38 or not 4 <= len(fact) <= 30
            or sensitive(fact) or _PERSON.search(fact) or "\n" in fact):
        return Decision("invalid")
    caption, reason = _safe_reply(result["caption"], lines, private)
    if reason:
        return Decision(reason)
    # Keep a persona in the voice, not as a new participant in the scene.
    if (_AS_DIALOGUE.search(caption) or _PLAIN.fullmatch(caption)
            or _HOSTILE.search(caption) or re.search(r"大肥鱼|白龙|我的?(?:鱼鳍|龙角|翅膀|尾巴)|我这双筷子", caption)
            or any(_NONSEMANTIC.sub("", example["caption"]) in _NONSEMANTIC.sub("", caption)
                   for example in EXAMPLES)):
        return Decision("generic")
    if re.search(r"你(?:是|又|竟|都|居然|刚|准备|已经|成了|变成|刚才|终于)", caption):
        return Decision("unsafe")
    if private and re.search(r"你(?:也|还|怎么|打算|在|要|把)", caption):
        return Decision("unsafe")
    return Decision("draft", reactions.Reaction(caption, MOODS[result["mood"]]))


# A lively line still needs a subject. These are ways of talking about
# extraction / typesetting itself, independent of the app and the topic.
_SHAPE_SUBJECT = re.compile(
    r"文字|字符|[几个俩两串]字|数[字据值码]|小数[点位]|参数|符号|指标|表头|列名|栏名|栏目|标签|代码|屏幕|满屏|一屏|字母|字像|这(?:一)?串[字数码]|这些行")
_SHAPE_ONLY = re.compile(
    r"(?:挤|堆|塞|糊|混|揉|拌|凑|摞|叠|排)(?:得|在|到|成|了|一|满|着|进|出来)|"
    r"(?:摆|铺|放|列|占|装|塞|叠|堆|挤|排).{0,4}(?:屏|页|行|列|一块|一起)|"
    r"(?:一|半|整|满|这)屏|(?:脑袋|头|脑瓜).{0,3}(?:大了|晕|疼|转不过来)|"
    r"密密|密麻|眼(?:睛|神|珠)?.{0,5}(?:花|忙|累|晕|打结|打架|不够|加班)|看(?:得|着).{0,4}(?:花|晕|累)|"
    r"一大?[堆片屏团把袋坨串排].{0,6}(?:像|猜|拼|认|瞅|慢慢看)|(?:像|仿佛).{0,6}一[把袋桌盘锅堆]|"
    r"(?:俩|两个?|几个|这几个?)字.{0,5}(?:吊|猜|悬念|没看懂)")
_LAYOUT_EVENT = re.compile(
    r"字距|行距|排版|字[体号]|换行|另起|对齐|缩进|重叠|遮[挡住]|溢出|乱码|裁[剪切]|列宽|挤[出到]|"
    r"密密麻麻|眼花|看不清|不够宽|行高|自动折行|截断|分栏|占[了满].{0,3}行")
_TEXT_AS_SUBJECT = re.compile(
    r"(?:这|那|就|光|只)(?:一|两|几|俩|几个)?(?:个|行|串|排|堆|屏|段)(?:文字|字母|字符|数字|符号|字(?!体|号|典))")
_WORDING_EVENT = re.compile(r"读音|发音|绕口|措辞|拼写|生僻|谐音|错别字|多音字|字数|练字|打字|文案|标点")
_FILLER = re.compile(
    r"(?:先|得|要|让[我人]).{0,3}(?:看|读|瞧|搞|弄|捋|研究)(?:个|一|弄|看)?(?:懂|明白|清楚|仔细|清|完)"
    r"(?:了)?(?:再说|才行|一下|再看|再聊)|"
    r"(?:没(?:能)?(?:看|瞧|猜|读)出|(?:看|瞧|猜|读)不出).{0,5}(?:名堂|门道|意思|所以然|头绪)|"
    r"(?:不知道|看不[出懂]|猜不[出到]).{0,4}(?:想|要|究竟|到底|这是).{0,5}(?:啥|什么|哪|怎么)")


# Don't promote uncertainty about a plan into an accusation against a person.
_ACCUSATION = re.compile(
    r"食言|说话不算|空头(?:支票|承诺)|画(?:了|个|了个)?大?饼|忽悠|骗[人了你]|撒谎|耍赖|故意(?:骗|拖|躲)|"
    r"(?:存心|成心|故意).{0,6}(?:耍|坑|糊弄|刁难)|根本(?:不想|没打算).{0,6}(?:兑现|履行|给)")

_SPELLED_VALUE = re.compile(
    r"(?:百分之|千分之|万分之)[零〇一两二三四五六七八九十百千万亿]+|"
    r"[零〇一两二三四五六七八九十百千万亿]点[零〇一二三四五六七八九]|"
    r"[零〇一两二三四五六七八九十百千万亿]{2,}(?:元|块钱|美元|股|万元|亿元)")


_READING_STRAIN = re.compile(
    r"(?:眼(?:睛|神|珠|皮)?|脑[袋子瓜]|脑回路).{0,6}(?:累|疼|花了|晕|冒星|打结|罢工|加班|忙不过来)|"
    r"(?:看|读|盯|扫).{0,6}(?:头[大晕疼]|费眼|眼花|犯困|看晕|晕了|累了|歇会儿)")
_STRAIN_SOURCE = re.compile(r"视力|眼[睛疲干疼酸花]|护眼|近视|疲[劳惫]|看累|头[疼晕痛]|用眼|看不清|费眼|眩晕|眼镜")


_CELL_NOUN = re.compile(
    r"(?:这|那|两|几|一|俩)[几俩两一排行串个组列项条对份堆格]*数(?:字|据|值)?|"
    r"百分[比号]|小数点|数字|数值|符号|字母")
_PLACEMENT = re.compile(
    r"并[排列肩]|旁边|边上|挨着|紧挨|夹[着在了个]|一左一右|左边.{0,9}右边|"
    r"凑.{0,5}一[起块]|摆.{0,6}(?:一起|一块|一排)|排排坐|同[框屏台]|扎堆|"
    r"排在.{0,4}[前后边]|(?:凑|碰|坐|堆|撞)到一[块起]")


def display_filler(caption: str, supported: str) -> bool:
    """Filter empty commentary before review and again against only the cited evidence."""
    if _FILLER.search(caption):
        return True
    if _LAYOUT_EVENT.search(supported):
        return False
    if _READING_STRAIN.search(caption) and not _STRAIN_SOURCE.search(supported):
        return True
    if _TEXT_AS_SUBJECT.search(caption) and not _WORDING_EVENT.search(supported):
        return True
    return bool((_SHAPE_SUBJECT.search(caption) and _SHAPE_ONLY.search(caption))
                or (_CELL_NOUN.search(caption) and _PLACEMENT.search(caption)))


def _borrows_detail(caption: str, lines: list[str], ids: set[int]) -> bool:
    """Don't splice a distinctive fragment from a row the model didn't cite.

    This is a veto, never a lexical requirement. A wholly original reaction
    can pass without sharing any words with the evidence.
    """
    if len(ids) == len(lines):
        return False

    def phrases(text: str) -> set[str]:
        return {s[i:i + 4] for s in re.findall(r"[一-鿿]{4,}", text) for i in range(len(s) - 3)}

    fragments = phrases(caption)
    for i in ids:
        fragments.difference_update(phrases(lines[i]))
    return bool(fragments and any(fragments & phrases(row) for i, row in enumerate(lines) if i not in ids))


def observation(result: object, lines: list[str], *, private: bool, assessment: object = None,
                visual: bool = False, direct: bool = False) -> Decision:
    """Require a supported action or relationship and a situation-specific reaction."""
    if ((private and (visual or not direct and len(lines) != 1)) or len(lines) > (5 if direct else 3)
            or (not lines and not visual)):
        return Decision("unsafe")
    candidate = draft(result, lines, private=private)
    if not candidate.reaction:
        return candidate
    fields = check_schema(len(lines), visual=visual, direct=direct)["properties"]
    if (not isinstance(assessment, dict) or set(assessment) != set(fields)
            or any(not isinstance(assessment[k], str) or ("enum" in f and assessment[k] not in f["enum"])
                   for k, f in fields.items())):
        return Decision("unverified")
    event = assessment["事件"].strip()
    basis = assessment["依据"]
    if (assessment["贴切"] != "是" or basis == "无" or not 3 <= len(event) <= 24
            or sensitive(event) or "\n" in event):
        return Decision("mismatch")
    if assessment["表达"] not in {"妙喻", "吐槽", "共鸣", "好奇"}:
        return Decision("generic")
    if outcome_conflict(event, candidate.reaction.text, result["mood"]):
        return Decision("mismatch")
    if visual:
        return Decision("speak", candidate.reaction)
    ids = {int(index) - 1 for index in basis.split("+")}
    # A result can be legible in one row but funny only because of the
    # premise on the row above. Don't let a lone verdict lose that premise.
    for i in range(1, len(lines)):
        if ({i - 1, i} & ids and re.search(
                r"^(?:现在|最后|没想到|然而|可是|结果|但|反倒|反而|却|偏偏)|^.{1,10}(?:却|反而|偏偏)", lines[i])):
            ids.update((i - 1, i))
    supported = [lines[j] for j in sorted(ids)]
    source = "\n".join(supported)
    if direct and _borrows_detail(candidate.reaction.text, lines, ids):
        return Decision("mismatch")
    if direct and _ACCUSATION.search(candidate.reaction.text) and not _ACCUSATION.search(source):
        return Decision("mismatch")
    if direct and _SPELLED_VALUE.search(candidate.reaction.text):
        return Decision("unsafe")
    if direct and (display_filler(candidate.reaction.text, source) or display_filler(event, source)):
        return Decision("generic")
    # A single status reversal invalidates an otherwise fluent aside.
    if (outcome_conflict(source, candidate.reaction.text, result["mood"])
            or outcome_conflict(source, result["scene"], "") or outcome_conflict(source, event, "")):
        return Decision("mismatch")
    signature = tuple(fingerprint(line) for line in supported)
    return Decision("speak", candidate.reaction, signature[0], signature[1:])


_NO_SEND = re.compile(
    r"密码|口令|验证码|助记词|密钥|私钥|动态码|身份验证|登录凭证|银行卡|信用卡|证件号|身份证|"
    r"支付验证|安全码|二维码登录|扫码登录|病历|[?&](?:token|key|code|ticket|signature)=|"
    r"\b(?:pass(?:word|code|wd)|client_secret|authorization|bearer|api[ _-]?key|cookie|otp|access[ _-]?token)\b|"
    r"(?:令牌|token)\s*[:：=]|(?<!\w)(?:[srp]k[-_]|gh[pors]_|github_pat_|AKIA|eyJ)[a-zA-Z0-9._-]{7,}|"
    r"[A-Za-z0-9_+/=-]{32,}", re.I)


def protected(value: str) -> bool:
    """Do not submit credential pages, including on the unredacted text setting."""
    normalized = unicodedata.normalize("NFKC", value)
    return bool(_NO_SEND.search(normalized) or reactions.blocked(normalized))


def _visible_text(value: str) -> str:
    # Keep wording, punctuation, names and case. Trim layout whitespace only.
    text = value.strip()
    if (not 2 <= len(text) <= 230 or _GARBAGE.search(text) or _CHROME.search(text)
            or only_controls(text) or _UI_TIME.fullmatch(text) or protected(text)
            or len(_NONSEMANTIC.sub("", text)) < 2):
        return ""
    return text


_NUMBER_CELL = re.compile(r"\d+(?:[.,]\d+)*")
_SERIES_CHANGE = re.compile(
    r"进度|剩余|还差|达[到标]|暂停|倒计时|完[成毕]|失败|成功|错误|突破|超[过出]|告警|警告|"
    r"[→←↑↓↗↘><≈]|相比|比上|增长|减少|上[升涨]|下[跌降]|[。！？!?]|\b(?:progress|success|error|failed|warning)\b", re.I)


def series_signature(lines: list[str]) -> bytes:
    """Group refreshing readouts, never their evidence. No raw values leave this function."""
    body = "\n".join(lines)
    if _SERIES_CHANGE.search(body) or _CONCRETE.search(body):
        return b""
    cells = _NUMBER_CELL.findall(body)
    if len(cells) < 3 or sum(map(len, cells)) * 4 < len(body):
        return b""
    # Keep units, labels and explicit signs. A status, direction or row
    # change must still get its own chance. Exact facts are checked separately.
    return digest(_NUMBER_CELL.sub("#", body))


def _readability(text: str) -> int:
    """Prefer a full thought beside a changing readout or an isolated OCR chip."""
    if isolated_label([text]):
        return -22
    if _CONCRETE.search(text) or _SERIES_CHANGE.search(text):
        return 0
    letters = re.findall(r"[一-鿿a-zA-Z]", text)
    if series_signature([text]):
        return -22
    if len(letters) >= 8 and re.search(r"[一-鿿]{5}|[a-zA-Z]{3,}\s+[a-zA-Z]{3,}", text):
        return 8
    return 0


def isolated_label(lines: list[str]) -> bool:
    """A lone OCR chip isn't enough to infer what someone did. Keep explicit short outcomes."""
    raw = "\n".join(lines)
    text = "".join(re.findall(r"[一-鿿a-zA-Z]", raw))
    if _CONCRETE.search(raw) or _DONE.search(raw) or _WAITING.search(raw) or _BAD_OUTCOME.search(raw):
        return False
    return len(text) < 4 and not (len(lines) == 1 and len(text) == 3 and text.endswith(("了", "啦", "着", "呢")))


def needs_review(lines: list[str]) -> bool:
    """Distinguish data/label clusters from ordinary prose without guessing the topic."""
    body = "\n".join(lines)
    cells = len(_NUMBER_CELL.findall(body))
    labels = sum(_readability(line) < 0 for line in lines)
    # Two values can share a row. Comparing them still needs an independent
    # check of what they measure, which is not implied by their proximity.
    short = len(lines) == 1 and len(_NONSEMANTIC.sub("", body)) <= 6
    return short or cells >= 2 or (labels >= 2 and labels * 2 >= len(lines))


def visible_signatures(window) -> frozenset[bytes]:
    """Ignore decorative timers and controls when looking for a changed line."""
    visual = getattr(window, "visual_lines", ())
    words = work_lines(visual) if visual else window.text.splitlines()
    return frozenset(fingerprint(text) for raw in words[:360]
                     if (text := _visible_text(raw)) and len(re.findall(r"[一-鿿a-zA-Z]", text)) >= 5)


def _sentences(lines: list[str]) -> list[str]:
    # A single OCR block may be a paragraph. Only split complete sentences,
    # never join two private messages or break a question and its qualifiers.
    if len(lines) != 1 or len(lines[0]) < 19:
        return lines
    sections = [s.strip() for s in re.split(r"(?<=[。！？!?])\s*", lines[0]) if s.strip()]
    if (not 2 <= len(sections) <= 5
            or any(len(_NONSEMANTIC.sub("", line)) < 7 for line in sections)):
        return lines
    return sections


def current_scene(window, *, messages: bool, focus: frozenset[bytes] = frozenset()) -> Scene:
    """Select one coherent cluster. No titles, saved messages or image bytes enter the scene."""
    visual = getattr(window, "visual_lines", ())
    if (window.text_origin not in {"ocr", "uia"} or protected(window.title) or protected(window.text)
            or any(protected(row.text) for row in visual)):
        return Scene()
    if messages:
        return conversation(visual, _visible_text, _NAME)
    if visual:
        caret = getattr(window, "caret", None)
        pointer = getattr(window, "pointer", None)
        point = caret or pointer
        # Detect tables before work_lines intentionally removes rows of adjacent controls.
        table = measurements(visual, lambda text: _visible_text(text) and not sensitive(text)
                             and not _PERSON.search(text), point, focus)
        if table.lines and any(fingerprint(s) in focus for s in table.lines):
            return table
        main = []
        prose = scene_lines(visual, caret, direct=True, focus=focus, pointer=pointer, primary=main)
        has_body = any(len(re.findall(r"[一-鿿]", s)) >= 10 and re.search(r"[，。！？；]|[\u4e00-\u9fff]{12}", s)
                       for s in prose)
        pointed_text = point and any(v.x <= point[0] <= v.x + v.width
                                     and v.y - .01 <= point[1] <= v.y + v.height + .01
                                     and v.text in prose and _readability(v.text) >= 0 for v in visual)
        if table.lines and not (caret or pointed_text or has_body or any(fingerprint(s) in focus for s in prose)):
            return table
        if not prose:
            return table
        lines = tuple(_sentences(prose))
        primary = lines.index(main[0]) if main and main[0] in lines else len(lines) - 1
        return Scene("编辑区" if caret else "正文", lines, primary=primary)

    lines = [text for line in window.text.splitlines() if (text := _visible_text(line))]
    if not lines:
        return Scene()
    center = max(range(len(lines)), key=lambda i: (
        fingerprint(lines[i]) in focus and _readability(lines[i]) >= 0, bool(_CONCRETE.search(lines[i])),
        _readability(lines[i]), min(52, len(lines[i])), i))
    start = max(0, min(center - 2, len(lines) - 5))
    selection = tuple(_sentences(lines[start:start + 5]))
    return Scene("正文", selection, primary=center - start if len(lines) > 1 else len(selection) - 1)


def current_text(window, *, messages: bool, focus: frozenset[bytes] = frozenset()) -> list[str]:
    return list(current_scene(window, messages=messages, focus=focus).lines)


def visible_support(window, *, messages: bool, reference: bytes, support: tuple[bytes, ...]) -> bool:
    """Verify the actual cited region, independently of the next prompt's five-row budget."""
    lines = current_text(window, messages=messages, focus=frozenset((reference, *support)))
    if current_support(lines, reference, support):
        return True
    if not messages or not lines:
        return False
    # current_text already rejected protected frames. Never expand the capture,
    # send these comparison rows to a model, or compare against a stored chat.
    body = conversation(window.visual_lines, _visible_text, _NAME, verify_visible=True)
    visible = {fingerprint(row) for row in body.lines}
    return bool(reference and all(ref in visible for ref in (reference, *support)))


def another_detail(lines: list[str], covered: tuple[bytes, ...]) -> list[str]:
    """Select a different complete fact from this read, without replaying a previous reply."""
    if not covered or not all(source_visible(ref, lines) for ref in covered):
        return []
    originals = [_NONSEMANTIC.sub("", line) for line in lines if fingerprint(line) in covered]
    choices = []
    for line in lines:
        compact = _NONSEMANTIC.sub("", line)
        if (len(compact) < 7 or fingerprint(line) in covered or protected(line)
                or only_controls(line) or _CHROME.search(line)
                or re.match(r"^(?:所以|因为|然而|可是|但是|而且|结果|于是|不过|因此|还有|也就|不然|却|它|这个|那就)", line)):
            continue
        if any(compact in item or item in compact or
               SequenceMatcher(None, compact, item, autojunk=False).ratio() > .60 for item in originals):
            continue
        if (_CONCRETE.search(line) or len(re.findall(r"[一-鿿]", line)) >= 9
                or (len(compact) >= 8 and re.search(r"[。？！？!?]$", line))):
            choices.append(line)
    return choices[-1:]


def evidence_ids(basis: object, count: int) -> str:
    """Normalize model numbering only. Missing, duplicate or fabricated rows stay invalid."""
    if type(basis) is int:
        basis = str(basis)
    elif isinstance(basis, list) and 1 <= len(basis) <= count <= 5 and all(type(n) is int for n in basis):
        basis = "+".join(map(str, basis))
    if not isinstance(basis, str):
        return ""
    if re.fullmatch(r"\s*[1-5](?:\s*[+,，、和]\s*[1-5]){0,4}\s*", basis):
        return "+".join(sorted(re.findall(r"[1-5]", basis)))
    return basis


def quick_choice(result: object, lines: list[str], *, private: bool) -> Decision:
    """Check a ranked pair from a single request. Do not substitute an unreviewed alternative."""
    if not isinstance(result, dict) or set(result) != {"事件", "甲", "乙", "选择", "心情", "依据", "贴切", "表达"}:
        return Decision("invalid")
    result = {**result, "依据": evidence_ids(result["依据"], len(lines))}
    if any(not isinstance(value, str) for value in result.values()):
        return Decision("invalid")
    chosen = result["选择"]
    if chosen == "无":
        return Decision("quiet")
    if chosen not in {"甲", "乙"}:
        return Decision("invalid")
    candidate = {"scene": result["事件"], "caption": result[chosen], "mood": result["心情"]}
    verdict = {k: result[k] for k in ("事件", "依据", "贴切", "表达")}
    return observation(candidate, lines, private=private, assessment=verdict, direct=True)


def _review_text(text: str, lines: list[str]) -> str:
    """Use only generated prose; mask copied spans even across punctuation and case changes."""
    if sensitive(text) or protected(text) or _PERSON.search(text):
        return ""
    clean = unicodedata.normalize("NFKC", text).strip()
    pos = [i for i, char in enumerate(clean) if not _NONSEMANTIC.match(char)]
    words = "".join(clean[i] for i in pos)
    hide = set()
    for line in lines:
        raw = _NONSEMANTIC.sub("", unicodedata.normalize("NFKC", line))
        if not raw:
            continue
        size = min(3, len(raw))
        folded = raw.casefold()
        for i in range(len(words) - size + 1):
            if words[i:i + size].casefold() in folded:
                hide.update(range(pos[i], pos[i + size - 1] + 1))
    masked = "".join("…" if i in hide or char.isdigit() else char for i, char in enumerate(clean))
    return re.sub("…+", "…", masked) if len(_NONSEMANTIC.sub("", masked)) >= 3 else ""


def private_review(result: dict, lines: list[str]) -> dict:
    """Build an editor brief after the first choice passed, with no source rows or original votes."""
    event = _review_text(result["事件"], lines)
    if not event:
        return {}
    options = {}
    for key in ("甲", "乙"):
        choice = quick_choice({**result, "选择": key}, lines, private=True)
        if choice.reaction:
            clean = _review_text(choice.reaction.text, lines)
            if clean and clean not in options.values():
                options[key] = clean
    return {"小事": event, "短评": options} if options else {}


def edited_choice(result: dict, lines: list[str], brief: dict, review: object) -> Decision:
    """The editor may choose a vetted line, never add text, new facts, or an action."""
    if (not isinstance(review, dict) or set(review) != {"选择", "贴切", "自然", "心情", "表达"}
            or any(not isinstance(v, str) for v in review.values())):
        return Decision("invalid")
    if (review["选择"] not in brief.get("短评", {}) or review["贴切"] != "是" or review["自然"] != "是"):
        return Decision("mismatch")
    return quick_choice({**result, **{k: review[k] for k in ("选择", "心情", "表达")}}, lines, private=True)


@dataclass(frozen=True, slots=True)
class ObservationFact:
    category: str
    fact: str = field(repr=False)
    basis: str = field(repr=False)
    indices: tuple[int, ...] = field(repr=False)
    detail: str = field(default="", repr=False)

    def writing_material(self, lines: list[str], *, private: bool) -> dict:
        # Send both the main event and its qualifier, never the conversation again.
        text = _review_text(self.fact, lines) if private else self.fact
        if not text:
            return {}
        brief = {"性质": self.category, "小事": text}
        detail = _review_text(self.detail, lines) if private and self.detail else self.detail
        if detail and detail != text:
            brief["细节"] = detail
        if not private:
            brief["依据"] = {str(i + 1): lines[i] for i in self.indices}
        return brief


def read_fact(raw: object, lines: list[str]) -> ObservationFact | None:
    """Accept a claim about the original observation, never a tool call or an inferred action."""
    if not isinstance(raw, dict) or set(raw) - {"细节"} != {"性质", "依据", "事件"}:
        return None
    category, fact = raw["性质"], raw["事件"]
    if not isinstance(category, str) or category not in {"实况", "提及", "对比", "计划", "结果", "疑问"}:
        return None
    if (not isinstance(fact, str) or not 4 <= len(fact.strip()) <= 24 or "\n" in fact
            or protected(fact) or sensitive(fact) or _PERSON.search(fact)):
        return None
    basis = evidence_ids(raw["依据"], len(lines))
    if basis == "无" or basis not in check_schema(len(lines), direct=True)["properties"]["依据"]["enum"]:
        return None
    indices = tuple(int(i) - 1 for i in basis.split("+"))
    material = "\n".join(lines[i] for i in indices)
    if outcome_conflict(material, fact, "") or _borrows_detail(fact, lines, set(indices)):
        return None
    detail = raw.get("细节", "")
    if not isinstance(detail, str):
        return None
    detail = detail.strip()
    if detail and (not 3 <= len(detail) <= 24 or "\n" in detail or protected(detail) or sensitive(detail)
                   or _PERSON.search(detail) or _borrows_detail(detail, lines, set(indices))
                   or outcome_conflict(material, detail, "")):
        return None
    return ObservationFact(category, fact.strip(), basis, indices, detail)


def express_fact(fact: ObservationFact, response: object, lines: list[str], *, private: bool) -> Decision:
    # The writer cannot add evidence, substitute another event or approve an action.
    if not isinstance(response, dict) or set(response) != {"短评", "心情", "表达", "贴切"}:
        return Decision("invalid")
    if not all(isinstance(v, str) for v in response.values()):
        return Decision("invalid")
    if not response["短评"].strip() or response["心情"] == "安静":
        return Decision("quiet")
    draft_line = {"scene": fact.fact, "caption": response["短评"], "mood": response["心情"]}
    verdict = {"事件": fact.fact, "贴切": response["贴切"], "依据": fact.basis, "表达": response["表达"]}
    return observation(draft_line, lines, private=private, assessment=verdict, direct=True)


def current_support(lines: list[str], reference: bytes, support: tuple[bytes, ...]) -> bool:
    """Keep both premises. Ignore line breaks but never ignore changed words, numbers or negatives."""
    if not reference or not lines:
        return False
    candidates = {fingerprint("".join(lines[i:j])) for i in range(len(lines))
                  for j in range(i + 1, min(len(lines), i + 3) + 1)}
    return all(item in candidates for item in (reference, *support))


def scene_lines(visible, caret=None, *, reference: bytes = b"", direct: bool = False,
                pointer=None, primary=None,
                focus: frozenset[bytes] = frozenset()) -> list[str]:
    """Pick one active region and adjacent lines. Never combine different columns."""
    allowed = set(work_lines(visible))
    entries = [(row, _visible_text(row.text) if direct else _detail(row.text, private=False))
               for row in visible if row.text in allowed]
    entries = [(row, text) for row, text in entries if text]
    if reference:
        return [text for _, text in entries if fingerprint(text) == reference][:1]
    if not entries:
        return []

    def interest(pair):
        row, text = pair
        mid = row.y + row.height * .5
        score = min(24, len(text)) * .35 + min(.6, row.width) * 9 - 10 * abs(mid - .48)
        if direct:
            score += _readability(text)
        if _CONCRETE.search(text):
            score += 13
        if re.match(r"^(?:现在|正在|当前|这次|眼下)", text):
            score += 10
        elif re.match(r"^(?:上一个|上次|先前|之前|已归档)", text):
            score -= 14
        if row.x + row.width < .34 or row.x > .78:
            score -= 14
        elif direct and not caret and fingerprint(text) in focus and _readability(text) >= 0:
            score += 40
        if caret:
            dx = max(0, row.x - caret[0], caret[0] - row.x - row.width)
            score += max(0, 42 - abs(mid - caret[1]) * 230 - dx * 75)
        elif direct and pointer and _readability(text) >= 0:
            dx = max(0, row.x - pointer[0], pointer[0] - row.x - row.width)
            score += max(0, 20 - abs(mid - pointer[1]) * 170 - dx * 85)
        return score

    main, text = max(entries, key=interest)
    if primary is not None:
        primary.append(text)
    nearby = []
    for row, other in entries:
        if row is main or text == other:
            continue
        distance = abs((row.y + row.height / 2) - (main.y + main.height / 2))
        if distance > min(.19, max(.085, 5 * max(row.height, main.height))):
            continue
        overlap = min(row.x + row.width, main.x + main.width) - max(row.x, main.x)
        if abs(row.x - main.x) <= .065 or overlap >= min(row.width, main.width) * .4:
            nearby.append((distance, row.y, other))
    selected = [(main.y, text)] + [(y, other) for _, y, other in sorted(nearby)[:4 if direct else 2]]
    return list(dict.fromkeys(s for _, s in sorted(selected)))
