"""Compact, transport-independent handover of a single paired assistant."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from .settings import PERSONAS, initial_settings
from .workflows import public_topic

MAX_DATABASE = 32 * 1024 * 1024
SAVED = frozenset({
    "tone", "tone_preset", "topics", "news", "codex_reset_watch", "focus_until", "sharing", "proactive",
    "mentions", "comments", "avatar_style_QQ", "avatar_style_B站", "last_sticker_id", "next_browse_at",
    "browse_index", "last_sticker_attempt", "next_proactive_at", "last_qq_user_at", "last_qq_interaction", "profile_events", "recent_qq_fingerprints",
})
TABLES = frozenset({
    "setting", "action", "turn", "memory_card", "reminder", "companion_event", "saved_work",
    "comment_receipt", "comment_reply_receipt", "comment_check", "video_reference",
})


def bili_identity(node: str, uid: str | int) -> str:
    return sha256(f"{node}:{uid}".encode()).hexdigest()


def portable_settings(settings: dict) -> dict:
    """Do not serialize local paths, ports, login configurations or arbitrary settings."""
    host = settings["host"]
    if host not in PERSONAS:
        raise ValueError("未知助手")
    out = initial_settings(host)
    for group, keys in {
        "provider": ("auto_models", "model", "vision", "vision_model"),
        "qq": ("bot_id", "peer_id"), "news": ("timezone",),
        "bilibili": ("allow_comments", "allow_mentions", "mention_uid"),
        "sharing": ("enabled", "interval_min", "interval_max", "quiet_after_chat"),
    }.items():
        for key in keys:
            if key in settings.get(group, {}):
                out[group][key] = settings[group][key]
    qq = out["qq"]
    numbers = [str(qq[key]) for key in ("bot_id", "peer_id")]
    if not all(re.fullmatch(r"[1-9]\d{4,18}", x, re.ASCII) for x in numbers) or numbers[0] == numbers[1]:
        raise ValueError("请先完成 QQ 配对。")
    if out["bilibili"].get("mention_uid") and not re.fullmatch(
            r"[1-9][0-9]{0,18}", str(out["bilibili"]["mention_uid"])):
        raise ValueError("B 站提及对象无效。")
    return out


def snapshot(path: Path, *, include_history: bool = False) -> dict:
    """Use SQLite backup for a consistent view, including WAL. Send rows, never executable SQL."""
    if not path.is_file():
        return {}
    result = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db, \
            closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("本机数据库自检没有通过。")
        names = {r[0] for r in copy.execute("select name from sqlite_master where type='table'")}
        for name in sorted(TABLES & names):
            if name in {"turn", "companion_event", "video_reference"} and not include_history:
                continue
            cursor = copy.execute(f"SELECT * FROM {name}")
            cols = [item[0] for item in cursor.description]
            rows = []
            for row in cursor:
                if name == "setting":
                    if row[0] not in SAVED and not (include_history and row[0] in {
                        "last_work", "last_seen_work", "conversation_feeling",
                    }):
                        continue
                    if row[0] == "topics" and not all(public_topic(t) for t in json.loads(row[1])):
                        raise ValueError("分享题材需要检查。")
                if name == "companion_event" and row[cols.index("channel")] == "desktop":
                    continue
                if name == "comment_reply_receipt" and not include_history:
                    # Preserve the thread IDs for replies to old comments without their text.
                    row = tuple("" if col == "response" else value for col, value in zip(cols, row))
                rows.append(row)
            result[name] = {"columns": cols, "rows": rows}
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_DATABASE:
        raise ValueError("迁移数据超过 32 MiB。")
    return result


def initialize(home: Path, settings: dict, tables: dict) -> None:
    """Initialize real schemas first, then commit all validated inserts in one transaction."""
    from .core import ActivityDisplay, Service, Store
    from .continuity import CompanionJournal
    if not isinstance(tables, dict) or not set(tables) <= TABLES:
        raise ValueError("迁移数据格式无效。")
    db_file = home / "state.sqlite3"
    if db_file.exists():
        raise ValueError("目标已有状态库，拒绝覆盖。")
    with closing(Store(db_file)) as store:
        Service(home, settings, store, ActivityDisplay(home, settings["host"]), None, None, None)
        CompanionJournal(home).recent(1)
        with store.db:
            # The Service constructor may have just seeded a browsing deadline.
            if "setting" in tables:
                store.db.execute("DELETE FROM setting")
            for name, table in tables.items():
                expected = [r[1] for r in store.db.execute(f"PRAGMA table_info({name})")]
                if not expected or expected != table["columns"]:
                    raise ValueError("两端的数据结构不同，请先更新插件。")
                slots = ",".join("?" for _ in expected)
                store.db.executemany(f"INSERT INTO {name} VALUES ({slots})", table["rows"])
