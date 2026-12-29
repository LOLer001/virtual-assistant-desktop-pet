"""Local conversation input, open-ended topic selection and short-lived decisions.

Only visible message text enters the offline reader. Titles, contact lists, draft
boxes, identifying fields and screenshots are not model context for a chat.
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


# Describe the situation before writing. These are conversational functions,
# not topic keywords or stock replies.
INTENTS = ("分享", "倾诉", "求助", "讨论", "纠正", "玩笑", "进展", "阅读", "略过")
FEELINGS = ("平静", "高兴", "好奇", "无奈", "难过", "焦虑", "生气", "释然", "不明")
MOODS = {"认真": "curious", "好奇": "curious", "开心": "happy", "想笑": "amused", "惊讶": "surprised",
         "心疼": "comfort", "得意": "proud", "喜欢": "love", "困了": "sleepy"}
DISTRESS = {"难过", "焦虑", "生气"}
SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "feeling": {"type": "string", "enum": list(FEELINGS)},
        "reply": {"type": "string", "maxLength": 34},
        "alternative": {"type": "string", "maxLength": 34},
        "mood": {"type": "string", "enum": [*MOODS, "安静"]},
    },
    "required": ["intent", "feeling", "reply", "alternative", "mood"],
    "additionalProperties": False,
}
# After a switch, draft a single line to cut latency. Still review it.
SINGLE_SCHEMA = {
    **SCHEMA,
    "properties": {k: v for k, v in SCHEMA["properties"].items() if k != "alternative"},
    "required": [k for k in SCHEMA["required"] if k != "alternative"],
}
VERDICTS = ("合适", "离题", "语气不合", "生硬", "复述", "认错人", "多余追问", "猜测", "信息不足")


def review_schema(count: int, size: int, *, exchange: bool = False) -> dict:
    if count not in (1, 2) or not 1 <= size <= 6:
        raise ValueError("review size")
    properties = {}
    for key in ("甲", "乙")[:count]:
        properties[key + "据"] = {"type": "string", "enum": [str(i + 1) for i in range(size)] + ["无"]}
        if exchange:
            properties[key + "承接"] = {"type": "string", "enum":
                                        ["接得上", "只接旧话", "认错人", "猜测", "复述", "信息不足"]}
            properties[key + "语气"] = {"type": "string", "enum":
                                        ["自然", "生硬", "语气不合", "多余追问", "信息不足"]}
        else:
            properties[key] = {"type": "string", "enum": list(VERDICTS)}
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def assess(options: list[reactions.Reaction], result: object, lines: list[str],
           speakers: tuple[str, ...], *, exchange: bool = False) -> tuple[Decision, tuple[str, ...]]:
    """Tie each verdict to a visible, attributed source. Only its digest leaves the worker."""
    if (not isinstance(result, dict) or len(lines) != len(speakers)
            or not 1 <= len(lines) <= 6 or len(options) not in (1, 2)):
        return Decision("invalid"), ()
    specs = review_schema(len(options), len(lines), exchange=exchange)["properties"]
    if set(result) != set(specs) or any(result[k] not in v["enum"] for k, v in specs.items()):
        return Decision("invalid"), ()
    verdict = {}
    for key in ("甲", "乙")[:len(options)]:
        if result[key + "据"] == "无":
            verdict[key] = "信息不足"
        elif exchange:
            fit, tone = result[key + "承接"], result[key + "语气"]
            if fit == "接得上":
                verdict[key] = "合适" if tone == "自然" else tone
            else:
                verdict[key] = "离题" if fit == "只接旧话" else fit
        else:
            verdict[key] = result[key]
    decision = reviewed(options, verdict)
    if decision.reaction:
        # Prefer the more recent source only when both replies have already
        # passed the checks. A short correction can refer to an earlier turn.
        eligible = [k for k in verdict if verdict[k] == "合适"]
        key = max(eligible, key=lambda k: int(result[k + "据"])) if exchange else eligible[0]
        index = int(result[key + "据"]) - 1
        reference = digest(anchor([lines[index]], (speakers[index],)))
        decision = Decision("speak", options[("甲", "乙").index(key)], reference)
    return decision, tuple(verdict.values())


def source_visible(reference: bytes, lines: list[str], speakers: tuple[str, ...]) -> bool:
    return bool(reference and len(lines) == len(speakers) and any(
        digest(anchor([text], (speaker,))) == reference for speaker, text in zip(speakers, lines)))


# These are interface and privacy exclusions. They do not decide the topic or mood.
_CHROME = re.compile(
    r"^(?:对话|消息|联系人|通讯录|工作台|工作区|收藏|搜索|返回|复制|分享|转发|引用|回复|发送|编辑|"
    r"删除|重新生成|更多|查看详情|查看原图|已读|未读|已撤回|正在输入|正在思考|工具栏|新对话|"
    r"置顶|全部|输入消息|表情|图片|语音|文件|粘贴|侧边栏|自动|建议|手记|待机|探头看看|"
    r"发送给|重新发送|打开侧边栏|新建会话|昨天|今天|发送消息|[上下午晚]+|"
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
_EVENTS = frozenset({"decide", "changed", "no_material", "dedup", "protected", "newer_text", "ready",
                     "invalid", "unsafe", "quiet", "unavailable", "unsupported", "copied", "repeat",
                     "peek", "cancelled", "displayed", "rewrite", "stale", "hidden", "no_frame", "timeout",
                     "draft", "generic", "mismatch", "review", "accepted", "continued", "verdict", "compact", "abstain"})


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


@dataclass(frozen=True)
class Turn:
    """One visible bubble, not one OCR row. Do not include its text in diagnostics."""
    speaker: str
    text: str = field(repr=False)


SPEAKERS = {"incoming": "对方", "outgoing": "用户", "unknown": "未辨明", "body": "正文"}
_ATOM = re.compile(r"^(?:[一-鿿]|[?!…]{1,6}|[😅😂😭🙃😓😞😡😔😳😄🤔🥲🤣👍😬❤️]{1,5})$")
_GARBAGE = re.compile(r"[\ufffd\u200b亻忄讠冫氵扌纟礻衤犭饣钅辶]|[=|<>{}]{3,}")
_TIMESTAMPS = re.compile(r"^(?:(?:上午|下午|昨天|今天|前天)\s*)?\d{1,2}:\d{2}(?::\d{2})?(?:\s+|$)")
_UI_TIME = re.compile(r"^(?:(?:星期|周)[一二三四五六日天]|(?:\d{1,2}月)?\d{1,2}日)(?:[ \d:]+)?$")
_NAME = re.compile(r"^[^\s:，。！？!?]{1,12}:\s+")
_MAX_CHARS = 360
_MAX_TURNS = 6


def _clean_parts(raw: str, private: bool) -> list[str]:
    parts = []
    for source in raw.splitlines()[-6:]:
        part = " ".join(unicodedata.normalize("NFKC", source).split())
        if not part:
            continue
        part = _TIMESTAMPS.sub("", part)
        if private:
            part = _NAME.sub("", part)
        if not part or _UI_TIME.fullmatch(part):
            continue
        # Preserve a short correction, reaction, or a question mark attached to
        # a real conversation. A standalone interjection cannot start a topic.
        if _ATOM.fullmatch(part) and part not in {"图", "文", "发"}:
            parts.append(part)
        elif not _CHROME.search(part) and not _GARBAGE.search(part):
            parts.append(part)
    return parts


def collect(items: list[tuple[str, str]], *, private: bool) -> list[Turn]:
    """Bound the exchange, keeping punctuation, speaker changes and short reversals."""
    result: list[Turn] = []
    for speaker, raw in items[-12:]:
        # A hidden message is a boundary. Never speak to an earlier request
        # after its answer was suppressed for privacy or unreadable OCR.
        if sensitive(raw):
            result.clear()
            continue
        parts = _clean_parts(raw, private)
        if not parts:
            if _GARBAGE.search(raw):
                result.clear()
            continue
        text = "".join(parts)
        if sensitive(text) or _PERSON.search(text) or len(text) > 240:
            result.clear()
            continue
        if speaker not in SPEAKERS:
            speaker = "unknown"
        if _ATOM.fullmatch(text) and (not result or speaker == "unknown" and not private):
            continue
        turn = Turn(speaker, text)
        if not result or result[-1] != turn:
            result.append(turn)
    result = result[-_MAX_TURNS:]
    while result and sum(len(row.text) for row in result) > _MAX_CHARS:
        result.pop(0)
    if not any(len(_NONSEMANTIC.sub("", row.text)) >= 3 for row in result):
        return []
    return result


def excerpt(lines: list[str], *, private: bool) -> list[str]:
    speaker = "unknown" if private else "body"
    return [t.text for t in collect([(speaker, line) for line in lines], private=private)]


def chat_turns(window, rows: list[dict]) -> list[Turn]:
    """Prefer actual bubbles. Loose text may never assign an identity to a sentence."""
    visible = getattr(window, "visual_lines", ())
    if not visible:
        labels = {"对方（左侧）": "incoming", "当前账号（右侧）": "outgoing"}
        return collect([(labels.get(r["位置"], "unknown"), r["文字"]) for r in rows if "位置" in r],
                       private=True)
    lanes, middle = [], []
    for row in sorted(visible, key=lambda x: (x.y, x.x)):
        mid = row.x + row.width * .5
        if row.lane in {"incoming", "outgoing"} and .115 < row.y < .87 and row.x < .95 and mid > .20:
            lanes.append(row)
        elif (.23 <= row.x < .88 and .145 < row.y < .78 and row.width >= .035
              and mid > .27 and len(_NONSEMANTIC.sub("", row.text)) >= 3):
            middle.append(row)
    if lanes:
        positioned = collect([(row.lane, row.text) for row in lanes], private=True)
        if positioned:
            return positioned
        # A colored icon or a timestamp can be the sole "bubble" even
        # when a full text message is visible. Only use later, central
        # sentences. Never infer their speaker or backtrack across a redaction.
        bottom = max(row.y + row.height for row in lanes)
        middle = [row for row in middle if row.y >= bottom and len(row.text.strip()) >= 6]
    fallback = collect([("unknown", row.text) for row in middle], private=True)
    if (len(fallback) == 1 and len(_NONSEMANTIC.sub("", fallback[0].text)) < 6
            and not re.search(r"[?？!！。]", fallback[0].text)):
        return []
    return fallback


def active_chat(window, rows: list[dict]) -> list[str]:
    return [turn.text for turn in chat_turns(window, rows)]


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


def anchor(lines: list[str], speakers: tuple[str, ...] = ()) -> str:
    """Speaker attribution and a change from a statement to a question matter."""
    if speakers and len(speakers) != len(lines):
        raise ValueError("speaker count")
    pairs = zip(speakers or ("unknown",) * len(lines), lines)
    # A workbench can end with fixed controls even when its passage changes.
    limit = _MAX_TURNS if speakers and all(side == "body" for side in speakers) else 3
    return "\n".join(speaker + "|" + re.sub(r"[\s，,。]+", "", unicodedata.normalize("NFKC", line))
                     for speaker, line in list(pairs)[-limit:])


def continuing(original: list[str], roles: tuple[str, ...], current: list[str], now_roles: tuple[str, ...]) -> bool:
    """A short continuation is eligible for a fresh review, never for automatic approval."""
    if not original or not current or len(roles) != len(original) or len(now_roles) != len(current):
        return False
    if anchor(original, roles) == anchor(current, now_roles):
        return True
    # Streaming editors can append words to the same visible sentence. The
    # second pass must see that extension, including a possible correction.
    if all(side == "body" for side in (*roles, *now_roles)):
        # A ticker, code output or line wrap can move the previous last
        # sentence into the middle. Permit re-evaluation on the NEW passage
        # if a substantial stretch of content remains, never direct reuse.
        old = re.sub(r"\s+", "", "".join(original))
        new = re.sub(r"\s+", "", "".join(current))
        match = SequenceMatcher(None, old, new, autojunk=False).find_longest_match()
        shared = old[match.a:match.a + match.size]
        if len(_NONSEMANTIC.sub("", shared)) >= 12 and re.search(r"[一-鿿]{3}|[a-zA-Z]{5}", shared):
            return True
    # A fast exchange can add several short messages while drafting.
    # Require two substantive adjacent turns with both speakers in order.
    if len(original) >= 2 and len(current) >= 4:
        pair = original[-2:]
        if sum(len(_NONSEMANTIC.sub("", line)) for line in pair) >= 12:
            for i in range(len(current) - 2):
                if anchor(pair, roles[-2:]) == anchor(current[i:i+2], now_roles[i:i+2]):
                    return True
    # Permit an overlapping exchange even if a new message arrived while drafting.
    # Never join two conversations on a lone short acknowledgement.
    for extra in range(min(2, len(current) - 1) + 1):
        end = len(current) - extra
        for count in (2, 1):
            if min(end, len(original)) < count:
                continue
            overlap = current[end-count:end]
            if sum(len(_NONSEMANTIC.sub("", text)) for text in overlap) < (7 if count == 1 else 5):
                continue
            if anchor(original[-count:], roles[-count:]) == anchor(overlap, now_roles[end-count:end]):
                return True
    return False


def support(lines: list[str], caption: str, speakers: tuple[str, ...] = ()) -> tuple[bytes, ...]:
    """Store only signatures for revalidation. Never carry the transcript to the UI."""
    if (not lines or (speakers and all(role == "body" for role in speakers))
            or len(_NONSEMANTIC.sub("", lines[-1])) < 5):
        return ()
    # Keep neighbouring turns, too. Two unrelated exchanges can end in
    # the same sentence, especially when it only refers to "that one".
    roles = speakers or ("unknown",) * len(lines)
    return tuple(digest(anchor([text], (role,))) for role, text in zip(roles[-3:], lines[-3:]))


def still_supported(proof: tuple[bytes, ...], lines: list[str], caption: str,
                    speakers: tuple[str, ...] = ()) -> bool:
    if not proof or not lines:
        return False
    if len(lines) >= 2 and re.fullmatch(r"(?:[嗯哦]{2,3}|[👍]{1,2})", lines[-1]):
        lines, speakers = lines[:-1], speakers[:-1]
    current = support(lines, caption, speakers)
    # Scrolling the oldest lines out of view is fine. A changed speaker
    # or conflicting previous question still in view invalidates the reply.
    common = min(len(proof), len(current))
    return common > 0 and proof[-common:] == current[-common:]


_EMPTY_COMMENT = re.compile(
    r"^(?:哇|哎|嗯|诶|哈+|嘿|确实|原来如此|加油|真好|好耶|太棒了|我懂|辛苦了|替你开心|有点意思|"
    r"真不容易|好奇|真好奇|看着就|我也觉得|太有意思了|真有趣|感觉不错|我也一样|说得对|挺好的|是这样|"
    r"真让人期待|我也想知道|有道理|[呢吧呀啊啦哦嘛哇嗯~…!?，。,\s])+$")
_INAPPROPRIATE = re.compile(r"哈哈|笑死|好耶|太好笑|活该|可喜可贺|恭喜|庆祝|好玩|小丑|真有趣|幸灾乐祸")
_CANNED = re.compile(
    r"听起来你|我能理解你的|我理解你的|建议你|希望你能|不妨试试|记得要|作为一个|真是个|"
    r"你一定[很是]|我猜你|你现在一定|要不要我帮|我来帮|你可以尝试|我随时都在|你的感受|"
    r"值得[你我]去|这说明了|祝你|请问|让我们一起|简直就像|真让人好奇|这可真是|这是怎么回事呢")


def _safe_reply(raw: str, lines: list[str], private: bool) -> tuple[str, str]:
    reply = unicodedata.normalize("NFKC", raw).strip()
    if sensitive(reply) or _PERSON.search(reply) or re.search(r"[\r\n]", reply):
        return "", "unsafe"
    if _NO_REPLY.search(reply):
        # Drop an unwanted quote on its own. A sensitive field above
        # invalidates the entire draft.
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


def is_safe_against(option: reactions.Reaction, lines: list[str], private: bool) -> bool:
    return not _safe_reply(option.text, lines, private)[1]


def candidates(value: object, lines: list[str], *, private: bool) -> tuple[list[reactions.Reaction], str]:
    """Check safety and expression separately from semantic review. A shared word earns no credit."""
    if not isinstance(value, dict) or not lines:
        return [], "invalid"
    if value.get("intent") == "略过" or value.get("mood") == "安静":
        event("abstain", int(value.get("intent") == "略过"), int(value.get("mood") == "安静"))
        return [], "quiet"
    if not all(isinstance(value.get(k), str) for k in SCHEMA["required"]):
        return [], "invalid"
    if value["intent"] not in INTENTS or value["feeling"] not in FEELINGS or value["mood"] not in MOODS:
        return [], "invalid"
    feeling = value["feeling"]
    mood = MOODS[value["mood"]]
    if feeling in DISTRESS or (feeling == "无奈" and value["intent"] == "倾诉"):
        mood = "comfort"
    elif feeling == "释然" and mood in {"amused", "proud"}:
        mood = "happy"
    options = []
    reason = "quiet"
    for raw in (value["reply"], value["alternative"]):
        if not raw.strip():
            continue
        line, issue = _safe_reply(raw, lines, private)
        if issue == "unsafe":
            return [], issue
        if issue:
            reason = issue
            continue
        if mood == "comfort" and _INAPPROPRIATE.search(line):
            reason = "mismatch"
            continue
        if any(SequenceMatcher(None, line, other.text, autojunk=False).ratio() > .76 for other in options):
            continue
        options.append(reactions.Reaction(line, mood))
    return options, "draft" if options else reason


def reviewed(options: list[reactions.Reaction], verdict: object) -> Decision:
    """A separate pass sees only the actual scene and safe candidate captions."""
    if not isinstance(verdict, dict) or not 1 <= len(options) <= 2:
        return Decision("invalid")
    fields = ("甲", "乙")[:len(options)]
    if set(verdict) != set(fields) or any(verdict[k] not in VERDICTS for k in fields):
        return Decision("invalid")
    event("verdict", *(VERDICTS.index(verdict[k]) for k in fields))
    for key, option in zip(fields, options):
        if verdict[key] == "合适":
            return Decision("speak", option)
    return Decision("mismatch")
