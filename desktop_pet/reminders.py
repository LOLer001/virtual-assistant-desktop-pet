"""Private QQ reminders sharing the companion's SQLite store and local clock."""

from datetime import datetime, timedelta
import re
import sqlite3
import time
import unicodedata
from zoneinfo import ZoneInfo

from .connectors import ConnectorError, DeliveryUncertain
from .workflows import _clock_number, daily_time, private_input


_DAYS = "一二三四五六日"
_LIST = re.compile(r"(?:请|帮我)?(?:看看|查一下|查看|查询|列出)?(?:我的)?提醒(?:列表|清单|有哪些|有什么)?")
_CANCEL = re.compile(r"(?:请|帮我)?(?:取消|删除|删掉|关掉)提醒(?:编号)?\s*#?\s*([1-9][0-9]{0,16})(?:号)?")
_NUMBER = r"(?:[0-9]{1,5}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_DURATION = rf"(?:(?:{_NUMBER}个?)?半个?小时|{_NUMBER}(?:个?小时|分钟|分|天))"
_DELAY = rf"(?:{_DURATION}之?后|再?过{_DURATION}(?:之?后)?)"
_DAY = r"(?:今天|明天|后天|今|明|后|每天|每日|(?:每个?)?工作日|(?:每|下)?(?:周|星期)[一二三四五六日天])"
_PERIOD = r"(?:凌晨|早上|上午|中午|下午|傍晚|晚上|早|晚)"
_HOUR_MINUTE = r"[0-9零一二三四五六七八九十两]{1,3}(?::[0-9]{2}|点(?:半|[0-9零一二三四五六七八九十]{1,3}分?)?)"
_WALL_TIME = re.compile(rf"(?P<day>{_DAY})?(?P<period>{_PERIOD})?(?P<clock>{_HOUR_MINUTE})")
_WHEN = rf"(?:{_DELAY}|{_WALL_TIME.pattern})"
_PREFIX = r"(?:(?:大肥鱼|鱼鱼|白龙娘)[, ]*)?(?:麻烦你?|请你?|帮我|你)?\s*"
_BEFORE = re.compile(rf"{_PREFIX}在?(?P<when>.{{1,30}}?)[ ,]*(?:记得)?提醒我\s*[:,]?\s*(?P<text>.*)")
_AFTER = re.compile(rf"{_PREFIX}(?:提醒我|设置提醒|设个提醒)\s*[:,]?\s*在?(?P<when>{_WHEN})[ ,:]*(?P<text>.*)")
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
        number = re.search(_NUMBER, when)
        units = _clock_number(number[0]) if number else 0
        minutes = units * (1440 if "天" in when else 60 if "小时" in when else 1)
        if "半" in when:
            minutes += 30
        return (now.timestamp() + minutes * 60, "一次") if minutes else None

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
        """Leave unrelated conversation and commands for the other service handlers."""
        message = unicodedata.normalize("NFKC", incoming).strip().rstrip("。！？!?.")
        if match := _CANCEL.fullmatch(message):
            rid = int(match[1])
            return f"已取消提醒 #{rid}。" if self.cancel(rid) else f"没有找到提醒 #{rid}。"
        if _LIST.fullmatch(message) or message in {"有哪些提醒", "你有什么提醒", "我有哪些提醒"}:
            rows = self.upcoming()
            if not rows:
                return "现在没有待办提醒。"
            return "\n".join(f"#{r['id']}  {self._label(r['due_at'], r['repeat'])}  {r['text']}" for r in rows)
        return self.create(message)

    def create(self, incoming: str) -> str:
        message = unicodedata.normalize("NFKC", incoming).strip().rstrip("。！？!?.")
        message = re.sub(r"^(?:每)?周一[到至]周?五", "工作日", message)
        match = _AFTER.fullmatch(message) or _BEFORE.fullmatch(message)
        if not match:
            return ""
        schedule = _schedule(match["when"], datetime.fromtimestamp(time.time(), self.zone))
        if not schedule:
            if re.match(r"^(?:[0-9一二三四五六七八九十两半]|今天|明天|今[早晚]|明[早晚]|后天|每[天日周]|工作日)", match["when"]):
                return _HELP
            return ""
        text = match["text"].strip()
        if not text:
            return _HELP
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
