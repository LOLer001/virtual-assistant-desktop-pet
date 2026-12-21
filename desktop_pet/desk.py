"""Local focus, saved works and cross-channel summaries shared by QQ and the desktop."""
from __future__ import annotations

from datetime import datetime
import re
import time

from .command_language import guarded, minutes, number, simple_request
from .continuity import CompanionJournal
from .video_context import VideoContext
from .workflows import PUBLIC_WORK, private_input, source_text, verified_work


_FOCUS = re.compile(r"(?:帮我|我要|我想|让我|开始|开启|进入|打开|先|给我|设置|设个|来个){0,4}"
                    r"(?:专注|勿扰|免打扰|番茄钟)(?:模式)?(?:时间)?(?:设为|设成|改成|改为|开|给我)?(.{0,16})")
_BOOKMARK_ID = re.compile(
    r"(?:把|将)?(?:刚才|上面|那组里)?(?:收藏|存下|保存)?第([一二两三四五六七八九十0-9]{1,3})(?:条|个|部|期)"
    r"(?:视频|作品|解说)?(?:给我)?(?:放进|加入|加到|放到)?(?:本地)?(?:收藏夹|收藏|存起来|保存|留着)?(?:一下|起来)?"
)
_CANCEL = re.compile(r"(?:把)?(?:(?:结束|关掉|关闭|取消|退出)(?:专注|勿扰|免打扰|番茄钟)(?:模式)?|"
                     r"(?:专注|勿扰|免打扰|番茄钟)(?:模式)?(?:结束|关掉|关闭|取消|退出)(?:了)?)")
_TITLE = re.compile(r"《(.{1,160})》")
_SUMMARY = re.compile(r"(?:今天|今日)(?:的)?(?:小结|总结|活动|足迹|动态|你?(?:都)?(?:干|做)了(?:什么|啥))")
_FAVORITES = re.compile(r"(?:我的|本地|查看|看看|打开)?(?:收藏夹|收藏列表|收藏的视频|稍后再看列表|本地收藏)")
_BOOKMARK = re.compile(r"(?:帮我|给我|把|先)*(?:这条|这个|刚才那条)?(?:视频|作品)?(?:加入)?(?:收藏|存起来|稍后再看)(?:一下|这条|这个|起来|吧|视频|到本地)?")
_COMMENT_HISTORY = re.compile(r"(?:查查|查看|看看|最近|刚才|今天|你的)*(?:B\s*站)?(?:最近|刚才|的)?(?:评论记录|评论情况|评论状态|评论可见性|评论公开了吗|评论看得到吗|有没有@我|有没有艾特我|评论了什么)", re.I)


def focus_until(store) -> float:
    until = store.get("focus_until", 0)
    return until if type(until) in (float, int) and until > time.time() else 0


def set_focus(store, minutes: int) -> float:
    if type(minutes) is not int or not 0 <= minutes <= 720:
        raise ValueError("专注时长请设为 1 至 720 分钟。")
    until = time.time() + 60 * minutes if minutes else 0
    store.set("focus_until", until)
    return until


def set_reset_watch(store, hours: int, *, since: float | None = None) -> dict:
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError("检查间隔请设为 1 到 168 个小时。")
    old = store.get("codex_reset_watch")
    if old and old["interval_hours"] == hours:
        return old
    now = time.time()
    watch = {"interval_hours": hours, "since": old["since"] if old else min(now, since or now),
             "next_check_at": now}
    if old and "last_checked_at" in old:
        watch["last_checked_at"] = old["last_checked_at"]
    store.set("codex_reset_watch", watch)
    return watch


def daily_counts(db, zone) -> dict:
    start = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    counts = {"discoveries": 0, "shares": 0, "comments": 0, "replies": 0, "reminders": 0}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='companion_event'").fetchone():
        categories = {("qq", "share"): "shares", ("bilibili", "discovery"): "discoveries",
                      ("bilibili", "observed"): "discoveries", ("bilibili", "comment"): "comments",
                      ("qq", "reply"): "replies", ("qq", "reminder"): "reminders"}
        for channel, kind, total in db.execute(
            "SELECT channel,kind,COUNT(*) FROM companion_event WHERE created_at>=? GROUP BY channel,kind", (start,)
        ):
            key = categories.get((channel, kind))
            if key:
                counts[key] += total
    return counts


class Desk:
    def __init__(self, store, journal: CompanionJournal, zone, checks):
        self.store, self.journal, self.zone, self.checks = store, journal, zone, checks
        self.db = store.db
        self.videos = VideoContext(self.db)
        self.db.execute("""CREATE TABLE IF NOT EXISTS saved_work (
            id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL, created_at REAL NOT NULL)""")

    def recent(self, limit: int = 24) -> list[dict]:
        works = {}
        for event in reversed(self.journal.recent(100, channel="bilibili")):
            url = event["url"]
            if event["kind"] not in ("discovery", "observed") or url in works or not PUBLIC_WORK.fullmatch(url):
                continue
            title = _TITLE.search(event["text"])
            if not title:
                continue
            note = event["text"][title.end():].strip() if event["kind"] == "discovery" else ""
            works[url] = {"url": url, "title": title[1], "note": note, "created_at": event["created_at"]}
            if len(works) == limit:
                break
        return list(works.values())

    def saved(self) -> list[dict]:
        return [{"id": wid, "url": url, "title": title, "created_at": created}
                for wid, url, title, created in self.db.execute(
                    "SELECT id,url,title,created_at FROM saved_work ORDER BY id DESC")
                if PUBLIC_WORK.fullmatch(url)]

    def save(self, url: str) -> str:
        if not isinstance(url, str) or not PUBLIC_WORK.fullmatch(url):
            raise ValueError("请先选一条查到的作品。")
        known = [item for key in ("last_work", "last_seen_work") if (item := verified_work(self.store.get(key)))]
        work = next((entry for entry in known + self.recent() if entry["url"] == url), None) or self.videos.get(url)
        if not work:
            raise ValueError("这条作品已经不在最近记录里了。")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO saved_work(url,title,created_at) VALUES (?,?,?)",
                            (url, private_input(source_text(work["title"], 160)), time.time()))
        return f"《{work['title']}》放进本地收藏夹了。"

    def remove(self, wid: int) -> bool:
        with self.db:
            return bool(self.db.execute("DELETE FROM saved_work WHERE id=?", (wid,)).rowcount)

    def overview(self) -> str:
        stats = daily_counts(self.db, self.zone)
        return (f"今天逛了 {stats['discoveries']} 条作品，分享给你 {stats['shares']} 条，"
                f"提交了 {stats['comments']} 条评论，发了 {stats['reminders']} 次提醒。")

    def handle(self, incoming: str) -> str:
        text = re.sub(r"\s+", "", simple_request(incoming))
        readonly = guarded(incoming)
        if re.fullmatch(r"(?:我|你|现在|还|目前)*(?:专注|勿扰|免打扰|番茄钟)(?:模式)?(?:还剩多久|到几点|结束了吗|开着吗|状态|还有多久)", text):
            until = focus_until(self.store)
            return (f"专注到 {datetime.fromtimestamp(until, self.zone):%H:%M}。" if until else "现在没有开专注。")
        if not readonly and _CANCEL.fullmatch(text):
            set_focus(self.store, 0)
            return "专注结束啦。"
        match = _FOCUS.fullmatch(text)
        if not readonly and match and text not in {"专注", "勿扰"}:
            duration = match[1]
            length = 25 if not duration else number(duration) or minutes(duration)
            if length is not None:
                if not 1 <= length <= 720:
                    return "专注时长请设为 1 至 720 分钟。"
                until = datetime.fromtimestamp(set_focus(self.store, length), self.zone)
                return f"好，专注到 {until:%H:%M}。到点的提醒照常发，你找我我也会回。"
        if re.fullmatch(r"(?:你)?(?:今天|最近|刚刚|刚才)(?:在)?(?:B站)?(?:都)?(?:评了啥|评论过什么|发了哪些评论|有(?:没有)?@我|有(?:没有)?艾特我)(?:了|吗)?", text, re.I):
            text = "最近评论记录"
        if _COMMENT_HISTORY.fullmatch(text):
            recent = self.checks.recent(4)
            if not recent:
                return "最近还没有收到 B 站的评论回执。"
            return "\n\n".join(f"{r['label']}  {r['title']}\n{r['url']}" for r in recent)
        if _SUMMARY.fullmatch(text) or re.fullmatch(r"(?:你)?(?:今天|今日)(?:都)?(?:做了啥|忙了什么|干了啥|在忙什么|有什么动态)", text):
            return self.overview()
        if _FAVORITES.fullmatch(text) or re.fullmatch(r"(?:把|翻翻|看看|列出|给我看看)?(?:我|我的|之前|我之前)?(?:都)?(?:收藏|存下)(?:过|了|的)?(?:什么|哪些|哪些视频|视频|作品|啥)(?:发我|给我看看)?", text):
            rows = self.saved()[:10]
            return "\n".join(f"#{r['id']} 《{r['title']}》\n{r['url']}" for r in rows) or "本地收藏夹还是空的。"
        if not readonly and (match := re.fullmatch(r"(?:取消|移除|删除)(?:本地)?收藏(?:夹)?(?:里)?(?:第|#)?([0-9一二两三四五六七八九十]{1,10})(?:号|条|个)?", text)):
            wid = int(match[1]) if match[1].isdecimal() else number(match[1])
            return "从本地收藏夹移除了。" if self.remove(wid) else "没找到这条收藏。"
        if not readonly and re.search(r"收藏|存下|保存|留着|存起来", text) and (match := _BOOKMARK_ID.fullmatch(text)):
            item = self.videos.at(number(match[1]))
            return self.save(item["url"]) if item else "刚才的列表里没有这个编号，收藏夹没动。"
        if not readonly and (_BOOKMARK.fullmatch(text) or re.fullmatch(
                r"(?:把)?(?:这个|这条|刚刚那条|刚才那个|上一个)(?:视频|作品)?(?:给我)?(?:放进|放到|加到|加入)(?:我的|本地)?收藏夹", text)):
            item = verified_work(self.store.get("last_work"))
            return self.save(item["url"]) if item else "还没有可以收藏的作品。先发一条 B 站视频给我吧。"
        if re.fullmatch(r"(?:你)?(?:最近|刚刚|刚才|今天)(?:都|在|又)*(?:看|刷|浏览)(?:了|过|到|的|了哪些|过哪些)?(?:什么|啥|哪些)?(?:视频|作品|有趣的)?", text):
            return "\n".join(f"《{r['title']}》\n{r['url']}" for r in self.recent(5)) or "最近还没刷到视频。"
        return ""
