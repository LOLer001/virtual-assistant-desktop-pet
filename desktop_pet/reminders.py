"""Private QQ reminders sharing the companion's SQLite store and local clock."""

from datetime import datetime, timedelta
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

from .command_language import FollowUp, guarded, minutes, number, simple_request
from .connectors import ConnectorError, DeliveryUncertain
from .workflows import daily_time, private_input


_DAYS = "一二三四五六日"
_LIST = re.compile(r"(?:请|帮我)?(?:看看|查一下|查看|查询|列出)?(?:我的)?提醒(?:列表|清单|有哪些|有什么)?")
_CANCEL = re.compile(r"(?:请|帮我)?(?:取消|删除|删掉|关掉)提醒(?:编号)?\s*#?\s*([1-9][0-9]{0,16})(?:号)?")
_NUMBER = r"(?:[0-9]{1,5}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_DURATION = rf"(?:(?:{_NUMBER}个?)?半个?(?:小时|钟头)|{_NUMBER}个?(?:小时|钟头)(?:{_NUMBER}分(?:钟)?)?|{_NUMBER}(?:分钟|分|天|刻钟))"
_DELAY = rf"(?:{_DURATION}[之以]?后|再?过{_DURATION}(?:[之以]?后)?)"
_DAY = r"(?:今天|明天|后天|今|明|后|每天|每日|(?:每个?)?工作日|(?:每|下)?(?:周|星期)[一二三四五六日天])"
_PERIOD = r"(?:凌晨|早上|上午|中午|下午|傍晚|晚上|早|晚)"
_HOUR_MINUTE = r"[0-9零一二三四五六七八九十两]{1,3}(?::[0-9]{2}|点(?:半|一刻|三刻|整|[0-9零一二三四五六七八九十]{1,3}分?)?)"
_WALL_TIME = re.compile(rf"(?P<day>{_DAY})?(?P<period>{_PERIOD})?(?P<clock>{_HOUR_MINUTE})")
_WHEN = rf"(?:{_DELAY}|{_WALL_TIME.pattern})"
_PREFIX = r"(?:(?:大肥鱼|鱼鱼|白龙娘|白龙)[, ]*)?(?:(?:麻烦你?|请你?|帮我|你|记得|记住|记着|到时候)[ ,]*){0,4}"
_CUE = r"(?:提醒(?:我一下|一下我|我一声|我)|喊我(?:一声|一下)?|叫我一声|通知我)"
_ADJUST = re.compile(rf"(?:那|还是|不对,?|算了,?)?(?:把)?(?:(?:刚才|上面|这|那)(?:的|条|个)?(?:提醒)?)?"
                     rf"(?:改到|改成|改为|挪到|调整到|换到|推迟到|提前到)({_WHEN})")
_ID = rf"(?:第\s*)?#?\s*({_NUMBER})\s*(?:号|条|个)?"
_BY_ID = re.compile(rf"(?:把|将)?(?:提醒\s*{_ID}|{_ID}提醒)(?:的时间)?(?:改到|改成|改为|挪到|调整到|推迟到)\s*({_WHEN})")
_DROP = re.compile(rf"(?:把|将)?(?:取消|删除|删掉|关掉)(?:提醒\s*{_ID}|{_ID}提醒)")
_BEFORE = re.compile(rf"{_PREFIX}在?(?P<when>.{{1,30}}?)[ ,]*(?:记得)?(?:{_CUE}|叫我)\s*[:,]?\s*(?P<text>.*)")
_AFTER = re.compile(rf"{_PREFIX}(?:{_CUE}|设(?:置)?(?:一?个)?提醒)\s*[:,]?\s*在?(?P<when>{_WHEN})[ ,:]*(?P<text>.*)")
_TRAILING = re.compile(rf"{_PREFIX}{_CUE}\s*(?P<text>.+?)[, ]*(?:时间(?:是|定在)?|定在)?(?P<when>{_WHEN})")
_MISSING_TIME = re.compile(rf"{_PREFIX}{_CUE}\s*[:,]?\s*(.+)")
_CREDENTIAL = re.compile(r"(?<![a-z0-9])(?:sk|rk|pk)[_-][a-z0-9_-]{8,}|[a-z]+://[^/\s]+@|\[已隐藏\]", re.I)
_HELP = "告诉我具体时间和内容吧，比如「20分钟后提醒我喝水」或「每周一上午9点提醒我开会」。"


def _next_day(start: datetime, repeat: str) -> datetime:
    """First eligible date on or after start, retaining the requested local wall time."""
    if repeat == "工作日" and start.weekday() >= 5:
        return start + timedelta(days=7 - start.weekday())
    if repeat.startswith("每周"):
        return start + timedelta(days=(_DAYS.index(repeat[-1]) - start.weekday()) % 7)
    return start


def _schedule(when: str, now: datetime) -> tuple[float, str] | None:
    when = re.sub(r"\s+", "", when)
    if re.fullmatch(_DELAY, when):
        length = minutes(re.sub(r"^(?:再?过)|[之以]?后$", "", when))
        return (now.timestamp() + length * 60, "一次") if length else None

    match = _WALL_TIME.fullmatch(when)
    if not match or not (clock := daily_time(match["clock"])):
        return None
    day = (match["day"] or "").replace("星期", "周").replace("周天", "周日")
    period = match["period"] or ""
    hour, minute = map(int, clock.split(":"))
    midnight = hour == 12 and period in {"晚上", "晚"}
    if midnight:
        hour = 0
    elif (period in {"下午", "傍晚", "晚上", "晚"} and hour < 12) or (period == "中午" and hour < 6):
        hour += 12

    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    repeat = "一次"
    if day.startswith(("今", "明", "后")):
        due += timedelta(days={"今": 0, "明": 1, "后": 2}[day[0]] + int(midnight))
    elif day.startswith("下周"):
        due += timedelta(days=7 - now.weekday() + _DAYS.index(day[-1]) + int(midnight))
    else:
        if day in {"每天", "每日"}:
            repeat = "每天"
        elif day.endswith("工作日"):
            repeat = "工作日"
        elif day.startswith("每周"):
            repeat = day
        if due <= now:
            due += timedelta(days=1)
        due = _next_day(due, "每" + day if day.startswith("周") else repeat)
    return (due.timestamp(), repeat) if due > now else None


class Reminders:
    def __init__(self, db: sqlite3.Connection, zone: ZoneInfo):
        self.db, self.zone = db, zone
        self.follow_up: FollowUp | None = None
        with self.db:
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS reminder (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, due_at REAL,
                    recurrence TEXT NOT NULL, retry_at REAL NOT NULL DEFAULT 0
                )
            """)

    def upcoming(self, limit: int = 20) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, text, due_at, recurrence FROM reminder WHERE due_at IS NOT NULL "
            "ORDER BY due_at, id LIMIT ?", (max(0, limit),)
        )
        return [{"id": rid, "text": text, "due_at": due, "repeat": repeat} for rid, text, due, repeat in rows]

    def cancel(self, id: int) -> bool:
        if type(id) is not int or not 0 < id < 2**63:
            return False
        with self.db:
            return bool(self.db.execute("DELETE FROM reminder WHERE id=? AND due_at IS NOT NULL", (id,)).rowcount)

    def _label(self, due_at: float, repeat: str) -> str:
        due = datetime.fromtimestamp(due_at, self.zone)
        return due.strftime("%m月%d日 %H:%M") if repeat == "一次" else f"{repeat} {due:%H:%M}"

    def handle(self, incoming: str) -> str:
        """A follow-up can fill or correct exactly one immediately preceding reminder."""
        previous, self.follow_up = self.follow_up, None
        message = simple_request(incoming)
        if (_LIST.fullmatch(message) or re.fullmatch(
                r"(?:现在|我|你|我现在|目前)?(?:还有|都有哪些|有哪些|有什么|还有哪些|有啥|都有什么)(?:没到的|待办)?提醒"
                r"|(?:把)?(?:我的)?提醒(?:都)?(?:列出来|发给我|给我看看|列一下)", message)):
            rows = self.upcoming()
            if not rows:
                return "现在没有待办提醒。"
            return "\n".join(f"#{r['id']}  {self._label(r['due_at'], r['repeat'])}  {r['text']}" for r in rows)
        if guarded(incoming):
            return ""
        if match := _CANCEL.fullmatch(message):
            return self._cancel_reply(int(match[1]))
        if match := _DROP.fullmatch(message):
            return self._cancel_reply(number(match[1] or match[2]))
        if match := _BY_ID.fullmatch(message):
            return self._move(number(match[1] or match[2]), match[3])
        if previous and previous.active():
            if message in {"算了", "取消", "不用了", "不设了", "先不设了"} and previous.kind != "saved":
                return "好，没有新建提醒。"
            if previous.kind == "saved":
                if match := _ADJUST.fullmatch(message):
                    return self._move(int(previous.value), match[1])
                if re.fullmatch(r"(?:取消|删掉|删除)(?=刚才|刚刚|上面|这|那)(?:刚才|刚刚|上面)?(?:的|这|那)?(?:一?条|一个|个)?提醒"
                                r"|(?:取消|删掉|删除)(?:刚才|刚刚|上面)?(?:这|那)一?条", message):
                    return self._cancel_reply(int(previous.value))
            if previous.kind == "when":
                when = re.sub(r"^(?:就|定在|改到|那就|时间是)", "", message).replace(" ", "")
                if re.fullmatch(_WHEN, when):
                    return self._save(when, previous.value)
            if previous.kind == "what" and re.fullmatch(r"(?:提醒我|就|内容是).{1,150}", message):
                return self._save(previous.value, re.sub(r"^(?:提醒我|就|内容是)", "", message))
        return self.create(message)

    def _cancel_reply(self, rid: int) -> str:
        return f"已取消提醒 #{rid}。" if self.cancel(rid) else f"没有找到提醒 #{rid}。"

    def _move(self, rid: int, when: str) -> str:
        row = self.db.execute("SELECT due_at, recurrence FROM reminder WHERE id=? AND due_at IS NOT NULL",
                              (rid,)).fetchone()
        if not row:
            return f"没有找到提醒 #{rid}。"
        now = datetime.fromtimestamp(time.time(), self.zone)
        clock = _WALL_TIME.fullmatch(when)
        updated = _schedule(when, now)
        if not updated:
            return "这个时间没认准，原提醒没动。"
        due, repeat = updated
        if clock and not clock["day"]:
            # A time-only correction keeps the previous date or recurrence.
            old = datetime.fromtimestamp(row[0], self.zone)
            chosen = datetime.fromtimestamp(due, self.zone)
            due = old.replace(hour=chosen.hour, minute=chosen.minute).timestamp()
            repeat = row[1]
            if due <= now.timestamp():
                if repeat == "一次":
                    return "那个时间已经过去了，原提醒没动。"
                due = _schedule(repeat + when, now)[0]
        with self.db:
            self.db.execute("UPDATE reminder SET due_at=?,recurrence=?,retry_at=0 WHERE id=?", (due, repeat, rid))
        self.follow_up = FollowUp.start("saved", str(rid))
        return f"提醒 #{rid} 改到{self._label(due, repeat)}了。"

    def create(self, incoming: str) -> str:
        if guarded(incoming):
            return ""
        message = simple_request(incoming)
        message = re.sub(r"^(?:每)?周一[到至]周?五", "工作日", message)
        message = re.sub(r"^明儿(?:个)?", "明天", message)
        message = re.sub(r"^每早", "每天早上", message)
        message = re.sub(r"^每晚", "每天晚上", message)
        match = _AFTER.fullmatch(message) or _BEFORE.fullmatch(message) or _TRAILING.fullmatch(message)
        if not match:
            if (pending := _MISSING_TIME.fullmatch(message)) and not re.search(r"时间|几点|有没有|了没", pending[1]):
                text = pending[1].strip()
                if len(text) > 150 or private_input(text) != text or _CREDENTIAL.search(text):
                    return "请去掉敏感信息，再用一句短话告诉我提醒内容。"
                self.follow_up = FollowUp.start("when", text)
                return "想让我什么时候提醒你？"
            return ""
        return self._save(match["when"], match["text"].strip())

    def _save(self, when: str, text: str) -> str:
        schedule = _schedule(when, datetime.fromtimestamp(time.time(), self.zone))
        if not schedule:
            if re.match(r"^(?:[0-9一二三四五六七八九十两半]|今天|明天|今[早晚]|明[早晚]|后天|每[天日周]|工作日)", when):
                return _HELP
            return ""
        if not text:
            self.follow_up = FollowUp.start("what", when)
            return "到时提醒你什么？直接说「提醒我」加上要做的事就好。"
        if len(text) > 150:
            return "提醒内容请控制在 150 字以内。"
        if private_input(text) != text or _CREDENTIAL.search(text):
            return "请去掉提醒里的敏感信息再发给我。"
        due_at, repeat = schedule
        with self.db:
            # Exact duplicates (including repeated daily requests) keep their original number.
            self.db.execute(
                "INSERT INTO reminder(text,due_at,recurrence) SELECT ?,?,? WHERE NOT EXISTS "
                "(SELECT 1 FROM reminder WHERE text=? AND due_at=? AND recurrence=?)",
                (text, due_at, repeat, text, due_at, repeat),
            )
            rid = self.db.execute("SELECT id FROM reminder WHERE text=? AND due_at=? AND recurrence=?",
                                  (text, due_at, repeat)).fetchone()[0]
        self.follow_up = FollowUp.start("saved", str(rid))
        return f"记好了，{self._label(due_at, repeat)} 提醒你{text}。编号 #{rid}。"

    async def deliver(self, qq) -> str:
        """Claim one occurrence before sending. Only a definite rejection may be retried."""
        if not qq.connected:
            return ""
        now = time.time()
        row = self.db.execute(
            "SELECT id, text, due_at, recurrence FROM reminder WHERE due_at<=? AND retry_at<=? "
            "ORDER BY due_at, id LIMIT 1", (now, now)
        ).fetchone()
        if row is None:
            return ""
        rid, text, due_at, repeat = row
        next_due = None
        due = datetime.fromtimestamp(due_at, self.zone)
        if repeat != "一次":
            # Catch up once after time offline, skipping duplicate past occurrences.
            current = datetime.fromtimestamp(now, self.zone)
            next_day = current.replace(hour=due.hour, minute=due.minute, second=0, microsecond=0)
            if next_day <= current:
                next_day += timedelta(days=1)
            next_due = _next_day(next_day, repeat).timestamp()
        with self.db:
            claimed = self.db.execute(
                "UPDATE reminder SET due_at=?, retry_at=0 WHERE id=? AND due_at=? AND retry_at<=?",
                (next_due, rid, due_at, now),
            ).rowcount
        if not claimed:
            return ""
        label = f"补提醒（原定 {due:%m月%d日 %H:%M}）" if now - due_at >= 120 else "到点啦"
        reply = f"{label}，{text}。"
        try:
            await qq.send(reply)
        except DeliveryUncertain:
            reply = ""
        except (ConnectorError, OSError):
            with self.db:
                self.db.execute("UPDATE reminder SET due_at=?, retry_at=? WHERE id=? AND due_at IS ?",
                                (due_at, now + 60, rid, next_due))
            return ""
        if next_due is None:
            with self.db:
                self.db.execute("DELETE FROM reminder WHERE id=? AND due_at IS NULL", (rid,))
        return reply
