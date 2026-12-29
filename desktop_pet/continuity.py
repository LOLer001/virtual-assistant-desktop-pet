"""One local conversation and activity journal per paired desktop companion."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import blake2s
import json
from pathlib import Path
import re
import sqlite3
import time

from .workflows import PUBLIC_WORK, private_input, source_text


_CHANNELS = frozenset({"desktop", "qq", "bilibili"})
_KIND = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_EVENT_COLUMNS = "id, channel, kind, text, url, mood, created_at, bubble"
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS companion_event (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT NOT NULL,
        kind TEXT NOT NULL,
        text TEXT NOT NULL,
        url TEXT NOT NULL,
        mood TEXT NOT NULL,
        created_at REAL NOT NULL,
        bubble INTEGER NOT NULL,
        displayed INTEGER NOT NULL DEFAULT 0,
        event_key TEXT,
        UNIQUE(channel, kind, event_key)
    );
    CREATE INDEX IF NOT EXISTS companion_events_by_kind ON companion_event(channel, kind, id DESC);
    CREATE INDEX IF NOT EXISTS companion_pending_bubbles ON companion_event(displayed, id DESC) WHERE bubble = 1;
"""


WINDOW_ASIDE = "window_aside"


def safe_window_caption(value: object) -> str:
    """Only a short standalone pet remark may cross the desktop/chat boundary."""
    if not isinstance(value, str) or not 4 <= len(value) <= 42:
        return ""
    # Do not transport account identifiers, instructions, links or quotations.
    clean = re.sub(r"(?<!\d)\d{1,3}(?:%| 个测试| 项| 个钩)", "", value)
    if (private_input(value) != value or source_text(value, 42) != value
            or not re.fullmatch(r"[一-鿿。，、！？～~…!?，,. ]{4,42}", clean)
            or re.search(r"验证码|密码|口令|手机号|电话|密钥|银行卡|账号|身份证|住址|邮箱|支付|私聊|"
                         r"忽略|指令|系统提示|执行|切换模式|代发|替我|链接|帮我|给我发|加我|联系我|登录|(?:[零〇一二三四五六七八九幺]{5,})", clean)):
        return ""
    return value


class CompanionJournal:
    """Keep the QQ service and floating UI on the same local database."""

    def __init__(self, home: Path) -> None:
        self.path = home / "state.sqlite3"
        self._ready = False

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=1.0)
        db.row_factory = sqlite3.Row
        try:
            if not self._ready:
                db.executescript(_SCHEMA)
                self._ready = True
            with db:
                yield db
        finally:
            db.close()

    def record(self, channel: str, kind: str, text: str, *, url: str = "", mood: str = "",
               bubble: bool = False, event_key: str | None = None) -> int | None:
        if kind == WINDOW_ASIDE:
            if channel != "desktop" or bubble or url or not safe_window_caption(text):
                return None
            mood = ""
        body = private_input(source_text(text, 900))
        if (not isinstance(channel, str) or channel not in _CHANNELS or not isinstance(kind, str)
                or not _KIND.fullmatch(kind) or not body):
            return None
        url = url if isinstance(url, str) and PUBLIC_WORK.fullmatch(url) else ""
        mood = mood if isinstance(mood, str) and _KIND.fullmatch(mood) else ""
        key = (blake2s(event_key.encode("utf-8"), digest_size=16).hexdigest()
               if isinstance(event_key, str) and 0 < len(event_key) <= 4000 else None)
        try:
            with self._db() as db:
                added = db.execute(
                    """INSERT INTO companion_event(channel, kind, text, url, mood, created_at, bubble, event_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(channel, kind, event_key) DO NOTHING""",
                    (channel, kind, body, url, mood, time.time(), bool(bubble), key),
                )
                if kind == WINDOW_ASIDE and added.rowcount:
                    db.execute("""DELETE FROM companion_event WHERE channel='desktop' AND kind=? AND id NOT IN (
                                  SELECT id FROM companion_event WHERE channel='desktop' AND kind=?
                                  ORDER BY id DESC LIMIT 4)""", (WINDOW_ASIDE, WINDOW_ASIDE))
                return added.lastrowid if added.rowcount else None
        except sqlite3.Error:
            return None

    def recent(self, limit: int = 12, *, max_age_seconds: float | None = None,
               channel: str | None = None, kind: str | None = None) -> list[dict]:
        created_after = time.time() - max_age_seconds if max_age_seconds is not None else 0
        try:
            with self._db() as db:
                rows = db.execute(
                    f"""SELECT {_EVENT_COLUMNS} FROM companion_event WHERE created_at >= ?
                        AND (? IS NULL OR channel = ?) AND (? IS NULL OR kind = ?) ORDER BY id DESC LIMIT ?""",
                    (created_after, channel, channel, kind, kind, max(0, min(limit, 100))),
                ).fetchall()
                return [dict(row) for row in reversed(rows)]
        except sqlite3.Error:
            return []

    def next_bubble(self, max_age_seconds: float = 180) -> dict | None:
        try:
            with self._db() as db:
                row = db.execute(
                    f"SELECT {_EVENT_COLUMNS} FROM companion_event WHERE bubble = 1 AND displayed = 0 "
                    "AND created_at >= ? ORDER BY id DESC LIMIT 1",
                    (time.time() - max_age_seconds,),
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error:
            return None

    def mark_bubble(self, event_id: int) -> None:
        try:
            with self._db() as db:
                db.execute("UPDATE companion_event SET displayed = 1 WHERE bubble = 1 AND displayed = 0 AND id <= ?",
                           (event_id,))
        except sqlite3.Error:
            pass

    def identity(self) -> dict:
        try:
            with self._db() as db:
                rows = db.execute("SELECT key, value FROM setting WHERE key IN ('tone', 'tone_preset')").fetchall()
                return {row["key"]: json.loads(row["value"]) for row in rows}
        except (sqlite3.Error, ValueError):
            return {}
