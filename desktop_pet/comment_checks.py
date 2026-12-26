"""Verify submitted Bilibili comments from a visitor's point of view."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from http.client import HTTPException
import json
import re
import sqlite3
import time
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .connectors import BilibiliError, _API, _BV, _NoRedirect, _PUBLIC_BASE, _VIDEO, _account, _bili_data, _clean, _http
from .workflows import safe_public_line


_DETAIL = _API + "/x/v2/reply/detail"
_MAX_BYTES = 256 * 1024
_RETRY_DELAYS = (120, 900, 3600)
_LABELS = {
    "pending": "待核对",
    "visible": "公开可见",
    "missing": "访客暂未查到评论",
    "unavailable": "暂时无法核对",
}


@dataclass(frozen=True)
class _Result:
    status: str
    title: str = ""
    published_at: int | None = None
    mention_verified: bool = False


def _has_mention(content: object, recipient: int | None) -> bool:
    if not recipient or not isinstance(content, dict):
        return False
    mapping = content.get("at_name_to_mid")
    if isinstance(mapping, str):
        try:
            mapping = json.loads(mapping)
        except (ValueError, RecursionError):
            return False
    message = content.get("message")
    if not isinstance(mapping, dict) or not isinstance(message, str):
        return False
    for name, uid in mapping.items():
        if _account(uid) == recipient and isinstance(name, str) and re.fullmatch(r"[\w.\-·]{1,40}", name):
            if re.search(rf"[@＠]{re.escape(name)}(?![\w·-])", message):
                return True
    return False


def _check_public(bvid: str, rpid: int, recipient: int | None,
                  video_lookup: Callable[[str], dict] | None = None) -> _Result:
    """Only accept the requested root comment on its original video, without login cookies."""
    if not isinstance(bvid, str) or not _BV.fullmatch(bvid) or not _account(rpid):
        return _Result("unavailable")
    # Metadata may require a signed-in viewer. The comment itself must always
    # come from a fresh visitor request, without cookies or shared openers.
    video = video_lookup(bvid) if video_lookup else _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}))
    if not isinstance(video, dict):
        return _Result("unavailable")
    aid = _account(video.get("aid"))
    if not aid or video.get("bvid") != bvid:
        return _Result("unavailable")
    title = safe_public_line(_clean(video.get("title"), 160), 160)
    query = urlencode({"type": 1, "oid": aid, "root": rpid, "ps": 1})
    request = Request(f"{_DETAIL}?{query}", headers={
        "Referer": f"{_PUBLIC_BASE}/video/{bvid}", "User-Agent": "Mozilla/5.0", "Accept": "application/json",
    })
    with build_opener(_NoRedirect()).open(request, timeout=8) as response:
        raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        return _Result("unavailable", title)
    payload = json.loads(raw)
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        return _Result("unavailable", title)
    if payload["code"] == 12006:
        return _Result("missing", title)
    root = _bili_data(payload).get("root")
    if (not isinstance(root, dict) or _account(root.get("rpid") or root.get("rpid_str")) != rpid
            or _account(root.get("oid")) != aid or root.get("type", 1) != 1
            or root.get("parent", 0) not in (0, "0")):
        return _Result("unavailable", title)
    posted = _account(root.get("ctime"))
    if posted and posted > time.time() + 600:
        posted = None
    return _Result("visible", title, posted, _has_mention(root.get("content"), recipient))


class CommentChecks:
    """Check recent root receipts once, with bounded retries for missing or incomplete results."""

    def __init__(self, db: sqlite3.Connection, mention_uid: int | str | None, *,
                 video_lookup: Callable[[str], dict] | None = None):
        self.db = db
        self.video_lookup = video_lookup
        self.mention_uid = _account(mention_uid)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS comment_check (
                rpid INTEGER PRIMARY KEY, status TEXT NOT NULL, title TEXT NOT NULL, published_at REAL,
                mention_verified INTEGER NOT NULL, checked_at REAL NOT NULL, attempts INTEGER NOT NULL,
                retry_at REAL
            )
        """)

    async def check_due(self) -> bool:
        # A receipt can survive a crash just before its companion_event is written.
        # Its rowid still orders it correctly, including when a logged timestamp is unavailable.
        row = self.db.execute("""
            SELECT r.target, r.rpid, r.mention_requested, COALESCE(c.attempts, 0)
            FROM (SELECT rowid AS sequence, * FROM comment_receipt ORDER BY rowid DESC LIMIT 12) AS r
            LEFT JOIN comment_check AS c ON c.rpid=r.rpid
            WHERE c.rpid IS NULL OR c.retry_at <= ?
            ORDER BY r.sequence DESC LIMIT 1
        """, (time.time(),)).fetchone()
        if not row:
            return False
        target, rpid, requested, attempts = row
        try:
            lookup = partial(_check_public, video_lookup=self.video_lookup) if self.video_lookup else _check_public
            report = await asyncio.to_thread(lookup, target, rpid, self.mention_uid if requested else None)
        except (BilibiliError, HTTPException, OSError, ValueError, RecursionError):
            report = _Result("unavailable")
        now = time.time()
        retry_at = None
        if attempts < len(_RETRY_DELAYS) and (report.status != "visible" or (requested and not report.mention_verified)):
            retry_at = now + _RETRY_DELAYS[attempts]
        with self.db:
            self.db.execute("""
                INSERT INTO comment_check VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rpid) DO UPDATE SET
                    status=excluded.status, title=COALESCE(NULLIF(excluded.title, ''), comment_check.title),
                    published_at=COALESCE(excluded.published_at, comment_check.published_at),
                    mention_verified=excluded.mention_verified, checked_at=excluded.checked_at,
                    attempts=excluded.attempts, retry_at=excluded.retry_at
            """, (rpid, report.status, report.title, report.published_at, int(report.mention_verified), now,
                  attempts + 1, retry_at))
        return True

    def recent(self, limit: int = 10) -> list[dict]:
        """Return newest first, omitting account names and identifiers."""
        journal = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='companion_event'"
        ).fetchone()
        # The journal is initialized lazily and may not exist for an older profile.
        events = "companion_event" if journal else "(SELECT NULL url, NULL created_at, NULL text, NULL channel, NULL kind)"
        rows = self.db.execute(f"""
            SELECT r.target, r.mention_requested, c.status, c.title, c.mention_verified, c.checked_at,
                   COALESCE(c.published_at, e.created_at, 0), e.text
            FROM (SELECT rowid AS sequence, * FROM comment_receipt ORDER BY rowid DESC LIMIT ?) AS r
            LEFT JOIN comment_check AS c ON c.rpid=r.rpid
            LEFT JOIN {events} AS e ON e.channel='bilibili' AND e.kind='comment' AND e.url=?||r.target
            ORDER BY r.sequence DESC
        """, (max(0, min(limit, 100)), _PUBLIC_BASE + "/video/"))
        reports = []
        for target, requested, status, title, verified, checked_at, posted, text in rows:
            if not isinstance(target, str) or not _BV.fullmatch(target):
                continue
            local_title, _, body = (text or "").rpartition("》留言：")
            status = status or "pending"
            label = _LABELS[status]
            if status == "visible" and requested:
                label += " · 已确认 @ 你" if verified else " · 提及未核实"
            reports.append({
                "url": f"{_PUBLIC_BASE}/video/{target}",
                "title": title or safe_public_line(local_title.removeprefix("在《"), 160),
                "body": safe_public_line(body, 95), "created_at": posted,
                "mention_requested": bool(requested), "mention_verified": bool(verified),
                "status": status, "label": label, "checked_at": checked_at or 0,
            })
        return reports
