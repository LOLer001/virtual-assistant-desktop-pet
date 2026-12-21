"""Shared Chinese command framing. Keep user text for payloads and evidence."""

from __future__ import annotations

from dataclasses import dataclass
import re
import time
from unicodedata import normalize


_CALL = re.compile(r"^(?:大肥鱼|白龙娘|白龙|鱼鱼)(?:[,!:\s]+|(?=请|帮我|麻烦|把|给我|你))")
_POLITE = re.compile(r"^(?:(?:麻烦你?|请你?|劳驾|帮我|给我|拜托你?|你帮我|你给我)[, ]*){1,4}")
_REPORTED = re.compile(
    r"^(?:如果|要是|比如|假设|假如|举例|示例|测试一下|转发|引用|复述|怎么|如何|为什么|"
    r"能不能|可不可以|能否|要不要|你能不能|你会不会|假装|别执行|先别执行|不要执行|例如|说说|"
    r"讲讲|解释|我只想问|我在研究|教我|我不希望|我不想让|我没有让|不允许|我没说)|"
    r"举例|示例|这条消息|这句话|什么时候说|再考虑|是什么意思|怎么又|是不是|(?:我|你)没(?:有)?让|"
    r"(?:(?:我|你|别人|有人|朋友|[他她])(?:刚才|刚刚|刚|以前|之前|曾经)?|刚才|之前|上次)"
    r"(?:说过?(?!话)|问过?|提到|让我|叫我)|(?:要怎么|如何|怎么才能|为什么|是否应该|你觉得|能否|怎样才能)|"
    r"(?:解释|翻译|复述|演示|讨论)(?:一下)?(?:这句|这个|[“「])|[“”「」『』\"‘’]|"
    r"(?:什么情况|有没有|是不是|是否|怎么回事|为何|到底|为什么|教程|好不好|行不行|行吗|可以吗|了吗|了没|没有)[呀啊]?$"
)
_INHIBIT = re.compile(r"(?:别|不要|不想|不用|不必|不准|不需要|没让你|无需|禁止|拒绝|先不|还没让你|不要再|别再)"
                      r"(?:给我|帮我|去|再|把|替我|擅自|自动|直接|继续|随便|现在|这个)*"
                      r"(?:改|变|换|设|调|关|取消|删|移除|忘|停|开|恢复|启用|记|存|执行|重置|清空)")
_NUMBER = r"(?:[0-9]{1,5}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_DURATION = re.compile(
    rf"(?:(?P<hour>{_NUMBER})个?)?(?P<half>半个?)?(?:小时|钟头)(?:(?P<rest>{_NUMBER})分(?:钟)?)?"
    rf"|(?P<amount>{_NUMBER})(?P<unit>分钟|分|天|刻钟)"
)


def text_of(raw: str) -> str:
    """Remove address/polite framing only. Never strip a question mark before testing intent."""
    return _CALL.sub("", normalize("NFKC", raw.strip())).strip()


def simple_request(raw: str) -> str:
    text = _POLITE.sub("", text_of(raw)).strip(" ,")
    return re.sub(r"(?:吧|呗|呀|啊)?[。!?.]*$", "", text).strip()


def guarded(raw: str) -> bool:
    """A question, reported example or request *not* to perform a change is read-only."""
    text = _POLITE.sub("", text_of(raw)).strip(" 。!")
    if re.match(r"^(?:你|请|先|暂时|以后|今后)*(?:别|不要|不用|无需|不必|不准|不要再)"
                r"(?:再|给我|帮我|让我|去)*(?:以后|今后|我不|不想|别|不要|不再|不用|禁止|不要再|不许)", text):
        return True
    if re.search(r"(?:先|暂时|这次|其实|还是)?(?:别|不要|不用|无需|不必)(?:再|帮我|给我|真的|真|替我|去)*"
                 r"(?:执行|操作|提交|保存|照做|设置|改|动)", text):
        return True
    return (len(text) > 360 or any(c in text for c in "?\r\n")
            or text.endswith(("吗", "么", "呢", "嘛"))
            or bool(_REPORTED.search(text) or _INHIBIT.search(text)))


def whole_request(raw: str, evidence: object) -> bool:
    """Validate model proposals against the full turn, not a convenient substring.

    An omitted polite address or punctuation is harmless. Dropping even one
    meaningful qualifier (especially a negation) is not.
    """
    if not isinstance(evidence, str) or not evidence.strip() or evidence not in raw or guarded(raw):
        return False
    return simple_request(evidence) == simple_request(raw)


def fresh(event: str) -> bool:
    if not hasattr(event, "sent_at"):
        return True
    return bool(event.standalone and -30 <= time.time() - event.sent_at <= 300)


def number(raw: str) -> int:
    if not re.fullmatch(_NUMBER, raw):
        return 0
    if raw.isdecimal():
        return int(raw)
    digits = "零一二三四五六七八九"
    a, ten, b = raw.replace("两", "二").partition("十")
    if not ten:
        return digits.index(a)
    return (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0)


def minutes(raw: str) -> int | None:
    m = _DURATION.fullmatch(re.sub(r"\s", "", normalize("NFKC", raw)))
    if not m:
        return None
    if m["amount"]:
        return number(m["amount"]) * {"分钟": 1, "分": 1, "天": 1440, "刻钟": 15}[m["unit"]]
    if not (m["hour"] or m["half"]) or (m["rest"] and (m["half"] or number(m["rest"]) >= 60)):
        return None
    return number(m["hour"] or "") * 60 + (30 if m["half"] else number(m["rest"] or ""))


@dataclass(frozen=True)
class FollowUp:
    """One recent, local subject. Never derive write permission from stored dialogue."""

    kind: str
    value: str
    expires: float

    @classmethod
    def start(cls, kind: str, value: str = "") -> FollowUp:
        return cls(kind, value, time.monotonic() + 300)

    def active(self) -> bool:
        return time.monotonic() < self.expires
