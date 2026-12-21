"""Numbered references to the last set of videos delivered over the paired QQ chat."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata

from .workflows import private_input, safe_public_line, source_text, verified_work


_NUM = r"[1-9][0-9]?|[一二两三四五六七八九十]"
_REFERENCE = re.compile(
    rf"(?:第(?P<number>{_NUM})(?=$|[、,与和跟条个部期支]|视频|作品|来源|解说|链接)|[\[【](?P<label>{_NUM})[\]】])"
    r"(?:条|个|部|期|支)?(?:视频|作品|来源|解说|链接)?"
)
_PREAMBLE = re.compile(
    r"^(?:(?:请你?|麻烦你?|你|帮我|给我|能不能|把|将|再|刚才|刚刚|之前|前面|上面|刚|"
    r"分享的|发的|提到的|说的|推荐的|列的|那组里|的|B站|,)){0,10}", re.I
)
_EXPLAIN = re.compile(r"讲|说|解读|总结|分析|解释|展开|内容|意思|细节|看看|看一下|介绍|聊聊|拆解")
_RECALL = re.compile(r"链接|地址|网址|发我|发给我|重发|再发|分享|原片|标题|名字|BV号", re.I)
_UNRELATED = re.compile(
    r"提醒|任务|闹钟|新闻|记忆|备忘|日程|清单|指令|评论|热评|消息|条款|设置|规则|选项|"
    r"删除|取消|停掉|别再|不要|不用|https?://|BV[a-z0-9]{10}|法规|法律|订单|问题|建议|歌词", re.I
)
_COMPARE = re.compile(r"对比|比较|区别|差异|不同|不一样|异同|矛盾|哪(?:个|条)更")
_GROUP = re.compile(rf"(?:前|这|那)(?P<count>{_NUM}|几|些)(?:个|条|部|期)?(?:视频|作品|解说|说法|来源|(?<=条))")
_MEMBER = re.compile(rf"(?<=[、,和与跟])({_NUM})(?=条|个|部|期|[、,和与跟])")


def _ordinal(number: str) -> int:
    return int(number) if number.isdecimal() else " 一二三四五六七八九十".index(number.replace("两", "二"))


def _normalized(message: str) -> str:
    text = "".join(unicodedata.normalize("NFKC", message).split()).strip("。！？!?.,")
    return "" if _UNRELATED.search(text) else _PREAMBLE.sub("", text)


def _reference(raw: object) -> dict | None:
    work = verified_work(raw)
    if not work or work["kind"] != "video":
        return None
    for name, limit in (("title", 160), ("summary", 650), ("subtitle_excerpt", 900),
                        ("speech_excerpt", 600), ("part_title", 90)):
        value = work.get(name, raw.get(name))
        if value:
            text = safe_public_line(private_input(source_text(value, limit)), limit)
            if name == "title" and not text:
                return None
            if text or name == "summary":
                work[name] = text
            else:
                work.pop(name, None)
    if raw.get("source_kind") in ("解说", "例子", "explainer", "example"):
        work["source_kind"] = raw["source_kind"]
    return work


class VideoContext:
    """One host-local reference set. Replace only after a successful QQ delivery."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS video_reference (position INTEGER PRIMARY KEY, work TEXT NOT NULL)"
        )

    def remember(self, works: list[dict]) -> None:
        # Preserve positions even when one entry is invalid. [3] must never become [2].
        rows = [(position, json.dumps(item, ensure_ascii=False))
                for position, source in enumerate(works, 1) if (item := _reference(source))]
        with self.db:
            self.db.execute("DELETE FROM video_reference")
            self.db.executemany("INSERT INTO video_reference VALUES (?, ?)", rows)

    def _by_position(self) -> dict[int, dict]:
        result = {}
        for index, data in self.db.execute("SELECT position, work FROM video_reference ORDER BY position"):
            try:
                item = _reference(json.loads(data))
            except (ValueError, TypeError, RecursionError):
                continue
            if item:
                result[index] = item
        return result

    def items(self) -> list[dict]:
        return list(self._by_position().values())

    def at(self, position: int) -> dict | None:
        return self._by_position().get(position)

    def get(self, url: str) -> dict | None:
        return next((work for work in self.items() if work["url"] == url), None)

    def resolve(self, incoming: str) -> dict | None:
        text = _normalized(incoming)
        if "最后一" in text and (items := self._by_position()):
            text = re.sub(r"最后一(?=条|个|部|期)", f"第{max(items)}", text)
        refs = list(_REFERENCE.finditer(text))
        if len(refs) != 1 or _COMPARE.search(text):
            return None
        match = refs[0]
        prefix, suffix = text[:match.start()], text[match.end():]
        if prefix and not re.fullmatch(r"(?:说说|讲讲|讲解|解读|总结|分析|解释|展开|看看?|聊聊|介绍|拆解|"
                                       r"重发|发给我|发我|发|分享|链接发我|链接给我|原片发我)(?:一下|下)?", prefix):
            return None
        request = prefix + suffix
        if _EXPLAIN.search(request):
            kind = "read"
        elif _RECALL.search(text) or re.fullmatch(r"(?:呢|吧|呀|发一下)?", suffix):
            kind = "recall"
        else:
            return None
        index = _ordinal(match["number"] or match["label"])
        item = self._by_position().get(index)
        if item:
            return {"kind": kind, "value": item["url"], "evidence": incoming}
        return None

    def comparison(self, incoming: str) -> list[dict]:
        text = _normalized(incoming)
        if not _COMPARE.search(text):
            return []
        # Accept both “第一条和第二条” and compact lists such as “第1、2条”.
        expanded = _MEMBER.sub(r"第\1", text)
        indices = [_ordinal(m["number"] or m["label"]) for m in _REFERENCE.finditer(expanded)]
        videos = self._by_position()
        if not indices and (group := _GROUP.search(text)):
            count = group["count"]
            number = len(videos) if count in ("几", "些") else _ordinal(count)
            if group[0][0] in "这那" and number != len(videos):
                return []
            indices = list(range(1, number + 1))
        if not 2 <= len(indices) <= 4 or any(index not in videos for index in indices):
            return []
        selected = [videos[index] for index in indices]
        return selected if len({video["url"].rstrip("/") for video in selected}) == len(indices) else []
