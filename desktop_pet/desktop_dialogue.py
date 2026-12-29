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


MOODS = {"好奇": "curious", "开心": "happy", "想笑": "amused", "惊讶": "surprised",
         "心疼": "comfort", "得意": "proud", "喜欢": "love", "困了": "sleepy"}
SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "string", "maxLength": 10},
        "reply": {"type": "string", "maxLength": 44},
        "mood": {"type": "string", "enum": [*MOODS, "安静"]},
    },
    "required": ["evidence", "reply", "mood"],
    "additionalProperties": False,
}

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
_METADATA = re.compile(r"^(?:[^，。！？\n]{1,18}[:：]\s*|(?:[上下]午\s*)?\d{1,2}[:：]\d{2}\s*)")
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
_WEAK = re.compile(r"^(?:我也|真的|我们|他们|你们|还有|没事|然后|什么|已经|应该|你说|是的|感觉|事情|问题|"
                   r"知道|现在|刚才|今天|明天|大家|可以|就是|这个|那个|好像|一个|一起|时候|这样|有点|看到|好的|怎么|这里)$")
_NONSEMANTIC = re.compile(r"[\W_]+", re.UNICODE)


_TRACE_UNTIL = time.monotonic() + 600 if os.getenv("DESKTOP_PET_OBSERVATION_TRACE") == "1" else 0
_EVENTS = frozenset({"decide", "changed", "no_material", "dedup", "protected", "newer_text", "ready",
                     "invalid", "unsafe", "quiet", "unavailable", "unsupported", "copied", "repeat",
                     "peek", "cancelled", "displayed", "rewrite", "stale", "hidden", "no_frame", "timeout"})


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


def clean_line(raw: str, *, private: bool) -> str:
    text = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not text or _CHROME.search(text) or sensitive(text):
        return ""
    if private:
        text = _METADATA.sub("", text).strip()
        if _PERSON.search(text) or _CHROME.search(text):
            return ""
    if len(_NONSEMANTIC.sub("", text)) < 2 or re.search(r"[\ufffd\u200b]|[=|<>{}]{3,}", text):
        return ""
    return text[-160:]


def excerpt(lines: list[str], *, private: bool) -> list[str]:
    """One clear message can be enough. Bound by recent turns, not by a dictionary."""
    usable = []
    for value in lines[-9:]:
        for part in value.splitlines()[-4:]:
            item = clean_line(part, private=private)
            if item and (not usable or item != usable[-1]):
                usable.append(item)
    recent = usable[-4:]
    if not recent or len(_NONSEMANTIC.sub("", "".join(recent))) < 3:
        return []
    # Never exceed a small, in-memory view of the most recent exchange.
    while len(recent) > 1 and sum(map(len, recent)) > 340:
        recent.pop(0)
    return recent


def active_chat(window, rows: list[dict]) -> list[str]:
    """Never fall back to the whole chat window, which can include contacts and drafts."""
    visible = list(getattr(window, "visual_lines", ()))
    if not visible:
        return excerpt([r["文字"] for r in rows if "位置" in r], private=True)
    lanes = []
    middle = []
    for row in sorted(visible, key=lambda x: (x.y, x.x)):
        mid = row.x + row.width * .5
        if row.lane in {"incoming", "outgoing"} and .115 < row.y < .87 and row.x < .95 and mid > .20:
            lanes.append(row)
        elif (.225 <= row.x < .88 and .14 < row.y < .80 and row.width >= .033
              and mid > .26 and len(_NONSEMANTIC.sub("", row.text)) >= 3):
            middle.append(row)
    # A single detected bubble (sometimes only a sticker) must not mask later
    # messages. Keep central text beyond it, excluding timestamps and the draft.
    positioned = excerpt([row.text for row in lanes], private=True)
    if positioned:
        last_y = lanes[-1].y + lanes[-1].height
        tail = [row.text for row in middle if row.y >= last_y and len(row.text.strip()) >= 6]
        return excerpt([*positioned, *tail], private=True)
    # Central-only evidence is less reliable. Require a sentence or a coherent
    # set of short lines rather than a single unlabelled name in a sidebar.
    fallback = excerpt([row.text for row in middle], private=True)
    if (len(fallback) == 1 and len(_NONSEMANTIC.sub("", fallback[0])) < 6
            and not re.search(r"[?？!！。]", fallback[0])):
        return []
    return fallback


def anchor(lines: list[str]) -> str:
    """A changing clock or the upper edge scrolling must not invalidate the last turn."""
    return "\n".join(re.sub(r"[\s，,。！？?!…]+", "", s) for s in lines[-2:])


def _common_fragments(reply: str, source: str) -> set[str]:
    return {pair for pair in re.findall(r"(?=([一-鿿]{2}))", source) if pair in reply and not (
        _WEAK.fullmatch(pair) or re.search(r"[的这那你我是了他她它在个着也很吗呢啊呀吧就把]", pair))}


def support(lines: list[str], caption: str) -> tuple[bytes, ...]:
    """Evidence that survives an unrelated change to the penultimate line."""
    if not lines:
        return ()
    last = anchor(lines[-1:])
    if len(last) < 5 or not _common_fragments(caption, last):
        return ()
    return (digest(last),)


def still_supported(proof: tuple[bytes, ...], lines: list[str], caption: str) -> bool:
    if not proof or not lines:
        return False
    if support(lines, caption) == proof:
        return True
    # A short acknowledgement can follow a visible turn; do not treat
    # new questions, negations, numbers or changed topics as punctuation.
    return (len(lines) >= 2 and re.fullmatch(r"(?:[嗯哦哈啊噢呀唉嘿]{2,4}|[!！。…]+)", lines[-1]) is not None
            and support(lines[:-1], caption) == proof)


def retry_terms(lines: list[str], previous: object) -> list[str]:
    """Derive optional constraints from the visible turn, never a topic catalog."""
    latest = "\n".join(lines[-2:])
    clue = previous.get("evidence") if isinstance(previous, dict) else ""
    if (isinstance(clue, str) and re.fullmatch(r"[一-鿿]{2,4}", clue)
            and clue in latest and not _WEAK.fullmatch(clue) and not _PERSON.search(clue) and not sensitive(clue)):
        return [clue]
    # The reader occasionally paraphrases its evidence. Let it choose a literal
    # span from the recent message on the second attempt.
    options = []
    for line in reversed(lines[-2:]):
        if sensitive(line) or _PERSON.search(line):
            continue
        for fragment in re.findall(r"(?=([一-鿿]{2}))", line):
            if (fragment not in options and not _WEAK.fullmatch(fragment)
                    and not re.search(r"[你他她我的是着在和这那了就把吗啊呢也很]|(.)\1", fragment)):
                options.append(fragment)
    return options[:80]


def statement_schema(lines: list[str]) -> dict:
    """Constrain spelling to the current passage, never predefined subjects."""
    spans = retry_terms(lines, {})
    if not spans:
        return SCHEMA
    # Retain longer terms as well as bigrams, without sending a second prompt.
    fragments = set(spans)
    longer = [token for part in reversed(lines[-2:]) for size in (3, 4)
              for token in re.findall(r"(?=([一-鿿]{" + str(size) + r"}))", part)
              if token[:2] in fragments and token[-2:] in fragments and not _PERSON.search(token)]
    choices = list(dict.fromkeys(spans + longer))[:128]
    return {**SCHEMA, "properties": {**SCHEMA["properties"],
                                     "evidence": {"type": "string", "enum": choices + [""]}}}


def validate(value: object, lines: list[str], *, private: bool) -> Decision:
    """Test the model's evidence against the actual last utterance, regardless of topic."""
    if not isinstance(value, dict) or not lines:
        return Decision("invalid")
    if value.get("action") == "安静" or value.get("mood") == "安静" or value.get("reply") == "":
        return Decision("quiet")
    if value.get("action", "接话") != "接话" or not all(isinstance(value.get(k), str) for k in ("evidence", "reply", "mood")):
        return Decision("invalid")
    key, reply, mood = (unicodedata.normalize("NFKC", value[k]).strip() for k in ("evidence", "reply", "mood"))
    if mood not in MOODS or not 6 <= len(reply) <= 46 or not 2 <= len(key) <= 10:
        return Decision("invalid")
    if (sensitive(reply) or sensitive(key) or _PERSON.search(reply) or _NO_REPLY.search(reply)
            or re.search(r"[\r\n]", reply) or not re.search(r"[一-鿿]{3}", reply)):
        return Decision("unsafe")
    # A pronoun or a question can refer to the preceding turn. Keep the
    # neighboring sentence, without silently reaching back to older topics.
    latest = "\n".join(lines[-2:])
    if _WEAK.fullmatch(key) or not re.search(r"[\u3400-\u9fff]{2}", key):
        return Decision("unsupported")
    if key not in latest or key not in reply:
        # The model may paraphrase its evidence field. A neighboring noun in
        # the same turn or two independent literal anchors can still support it.
        linked = False
        for part in lines[-2:]:
            common = _common_fragments(reply, part)
            if ((key in part and common)
                    or any(a != b and a[-1] != b[0] and b[-1] != a[0] for a in common for b in common)):
                linked = True
                break
        if not linked:
            return Decision("unsupported")
    normalized = _NONSEMANTIC.sub("", reply)
    for original in lines:
        text = _NONSEMANTIC.sub("", original)
        longest = SequenceMatcher(None, text, normalized, autojunk=False).find_longest_match().size
        if (normalized in text or longest >= (5 if private else 9)
                or (len(text) >= 6 and text in normalized)):
            return Decision("copied")
    if reply[-1] not in "？?！!。…~～":
        if reply[-1] in "，、,和的就却有":
            return Decision("invalid")
        reply += "。"
    reply = reply.replace("?", "？").replace("!", "！").replace(",", "，")
    return Decision("speak", reactions.Reaction(reply, MOODS[mood]))
