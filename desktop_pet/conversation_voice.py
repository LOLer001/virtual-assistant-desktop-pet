"""Local context for a companion's speaking rhythm and short-lived reactions."""

from difflib import SequenceMatcher
import re


_CUES = (
    ("care", re.compile(r"难受|好累|累死|心情不好|心里堵|委屈|想哭|有点崩溃|撑不住|有点烦|烦透|很丧|好焦虑")),
    ("bright", re.compile(r"好耶|好消息|终于.{0,10}(?:搞定|做完|修好|成功|过了)|搞定了|修好了|成功啦|过关了")),
    ("amused", re.compile(r"哈哈|笑死|笑鼠|绷不住|太好笑|乐死|2333", re.I)),
    ("focused", re.compile(r"帮我.{0,12}(?:排查|核对|分析|修复)|怎么复现|报错了|启动失败|认真说")),
)
_FEELINGS = {
    "care": (28 * 60, "先接住对方这句里的难处。话放轻，等对方需要再提办法。"),
    "bright": (18 * 60, "有件事做成了，可以跟着高兴一下。说具体是哪件事。"),
    "amused": (12 * 60, "正聊得有笑点，顺着那个细节接一拍，梗说到有意思就收。"),
    "focused": (12 * 60, "现在聊的是正事。先把判断、已知情况或者下一步说清楚。"),
}
_NEUTRAL = "像回对方当下发来的私聊，先接话，再看有没有值得多说的。"
_FORMULA = re.compile(r"^(?:当然可以[！!。，, ]|我完全理解你|下面(?:是|我来为你)|作为(?:一个)?(?:AI|人工智能)|很高兴为你服务)", re.I)


def turn_delivery(incoming: str, previous: object, last_user_at: object, now: float) -> tuple[str, dict | None]:
    """Apply this turn's cues before any feeling carried from earlier turns."""
    immediate = next((mode for mode, pattern in _CUES if pattern.search(incoming)), "")
    if immediate:
        state = {"mode": immediate, "since": now}
        tone = _FEELINGS[immediate][1]
    else:
        saved = previous if isinstance(previous, dict) else {}
        mode, since = saved.get("mode"), saved.get("since")
        feeling = _FEELINGS.get(mode) if isinstance(mode, str) else None
        if feeling and type(since) in (int, float) and 0 <= now - since < feeling[0]:
            state = {"mode": mode, "since": since}
            tone = f"上一轮的气氛可以淡淡延续。{feeling[1]} 对方换话题就跟着换。"
        else:
            state = None
            tone = _NEUTRAL
    if type(last_user_at) in (int, float) and 0 <= now - last_user_at < 100:
        tone += " 正在来回聊，不用重新打招呼。"
    return tone, state


def _signature(line: str) -> str:
    return "".join(character for character in line.casefold() if character.isalnum())


def needs_fresh_reply(draft: str, recent_assistant: list[str]) -> bool:
    if not draft or _FORMULA.match(draft):
        return True
    body = _signature(draft)
    for previous in recent_assistant[-5:]:
        old = _signature(previous)
        if len(body) >= 3 and body == old:
            return True
        if min(len(body), len(old)) >= 10 and SequenceMatcher(None, body, old).ratio() >= 0.87:
            return True
    return False
