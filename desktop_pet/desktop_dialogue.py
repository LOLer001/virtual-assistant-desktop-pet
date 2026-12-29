"""A single visible detail for an automatic desktop observation.

The local reader sees only this sample. A display receipt has no raw window
text, title, contact, speaker attribution or access to a conversation store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
import os
import re
import sys
import time
import unicodedata

from . import desktop_reactions as reactions
from .desktop_attention import digest
from .workflows import private_input


@dataclass(frozen=True)
class Decision:
    reason: str
    reaction: reactions.Reaction | None = field(default=None, repr=False)
    reference: bytes = field(default=b"", repr=False)


MOODS = {"认真": "curious", "好奇": "curious", "开心": "happy", "想笑": "amused", "惊讶": "surprised",
         "心疼": "comfort", "得意": "proud", "喜欢": "love", "困了": "sleepy"}


def snapshot_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "detail": {"type": "string", "maxLength": 14},
            "caption": {"type": "string", "maxLength": 36},
            "mood": {"type": "string", "enum": [*MOODS, "安静"]},
        },
        "required": ["detail", "caption", "mood"],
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
                     "generic", "speak", "remembered"})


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
        if line and not _UI_TIME.fullmatch(line) and not _CHROME.search(line):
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
    ranked = sorted(range(len(usable)), key=lambda i: min(56, len(usable[i])), reverse=True)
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
    _, chosen = max(items, key=lambda pair: min(28, len(pair[1])) - 20 * abs(.5 - pair[0].y))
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
    if not 4 <= len(words) <= 32 or not re.search(r"[一-鿿]{2}", words):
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


def observation(result: object, lines: list[str], *, private: bool) -> Decision:
    """The pet may name a short visible object, never quote a message or send evidence."""
    if (not isinstance(result, dict) or set(result) != {"detail", "caption", "mood"}
            or any(not isinstance(v, str) for v in result.values())):
        return Decision("invalid")
    if result["mood"] == "安静" or not result["caption"].strip():
        return Decision("quiet")
    if result["mood"] not in MOODS or len(result["caption"]) > 36:
        return Decision("invalid")
    detail = _NONSEMANTIC.sub("", unicodedata.normalize("NFKC", result["detail"]))
    if not 2 <= len(detail) <= 14 or sensitive(detail) or detail.isdigit():
        return Decision("unsupported")
    source = next((line for line in lines if detail in _NONSEMANTIC.sub("", line)), "")
    if not source:
        return Decision("unsupported")
    caption, reason = _safe_reply(result["caption"], lines, private)
    if reason:
        return Decision(reason)
    if re.search(r"上一句|接着说|你刚才说|你刚刚说|上次聊|你俩|对方|你们俩|上回说|还记得|我记得你", caption):
        return Decision("invalid")
    # Bind the caption to the actual selected object. An unrelated word from
    # another part of the same sentence cannot stand in for it.
    if re.fullmatch(r"[一-鿿]+", detail):
        if (len(detail) > 4 or detail not in caption or re.search(r"[我你他她它吗吧啊呢呀]", detail)
                or detail in {"这边", "那个", "这个", "今天", "现在", "刚才", "时候", "什么", "一下",
                              "怎么", "还是", "可以", "感觉", "真的", "好像", "已经", "东西", "事情"}):
            return Decision("unsupported")
    elif private:
        return Decision("unsupported")
    return Decision("speak", reactions.Reaction(caption, MOODS[result["mood"]]), fingerprint(source))
