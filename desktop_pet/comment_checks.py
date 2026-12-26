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
    missing_aid: int | None = None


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


def _detail(bvid: str, aid: int, rpid: int, *, author_headers: dict | None = None) -> dict:
    query = urlencode({"type": 1, "oid": aid, "root": rpid, "ps": 1})
    request = Request(f"{_DETAIL}?{query}", headers={
        "Referer": f"{_PUBLIC_BASE}/video/{bvid}", "User-Agent": "Mozilla/5.0", "Accept": "application/json",
    })
    if author_headers:
        request.add_unredirected_header("Cookie", author_headers["Cookie"])
    with build_opener(_NoRedirect()).open(request, timeout=8) as response:
        raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        return {}
    payload = json.loads(raw)
    return payload if isinstance(payload, dict) and type(payload.get("code")) is int else {}


def _matching_root(payload: dict, aid: int, rpid: int) -> dict | None:
    root = _bili_data(payload).get("root")
    if (not isinstance(root, dict) or _account(root.get("rpid") or root.get("rpid_str")) != rpid
            or _account(root.get("oid")) != aid or root.get("type", 1) != 1
            or root.get("parent", 0) not in (0, "0")):
        return None
    return root


def _author_confirmation(bvid: str, aid: int, rpid: int, recipient: int | None, cookies: dict) -> bool | None:
    """Return an author-side tag match, or None when ownership cannot be confirmed."""
    from .connectors import _cookie_header

    owner = _account(cookies.get("DedeUserID"))
    if not owner or not cookies.get("SESSDATA") or not _BV.fullmatch(bvid) or not _account(aid) or not _account(rpid):
        return None
    payload = _detail(bvid, aid, rpid, author_headers=_cookie_header(cookies))
    if payload.get("code") != 0:
        return None
    root = _matching_root(payload, aid, rpid)
    if not root or _account(root.get("mid")) != owner:
        return None
    return _has_mention(root.get("content"), recipient)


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
    payload = _detail(bvid, aid, rpid)
    if not payload:
        return _Result("unavailable", title)
    if payload["code"] == 12006:
        return _Result("missing", title, missing_aid=aid)
    root = _matching_root(payload, aid, rpid)
    if root is None:
        return _Result("unavailable", title)
    posted = _account(root.get("ctime"))
    if posted and posted > time.time() + 600:
        posted = None
    return _Result("visible", title, posted, _has_mention(root.get("content"), recipient))


class CommentChecks:
    """Check recent root receipts once, with bounded retries for missing or incomplete results."""

    def __init__(self, db: sqlite3.Connection, mention_uid: int | str | None, *,
                 video_lookup: Callable[[str], dict] | None = None,
                 author_lookup: Callable[[str, int, int, int | None], bool | None] | None = None):
        self.db = db
        self.video_lookup = video_lookup
        self.author_lookup = author_lookup
        self.mention_uid = _account(mention_uid)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS comment_check (
                rpid INTEGER PRIMARY KEY, status TEXT NOT NULL, title TEXT NOT NULL, published_at REAL,
                mention_verified INTEGER NOT NULL, checked_at REAL NOT NULL, attempts INTEGER NOT NULL,
                retry_at REAL
            )
        """)

        # This local, disposable cache never changes the public result. No comment
        # text, account number or cookie is stored in it.
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS comment_author_check (
                rpid INTEGER PRIMARY KEY, checked_at REAL NOT NULL, tag_matched INTEGER NOT NULL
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
        return await self._verify(*row)

    async def recheck(self, video_id: str) -> bool:
        """Refresh an existing receipt without posting or resetting its automatic retry budget."""
        row = self.db.execute("""
            SELECT r.target, r.rpid, r.mention_requested, COALESCE(c.attempts, 0)
            FROM comment_receipt AS r LEFT JOIN comment_check AS c ON c.rpid=r.rpid
            WHERE r.target=?
        """, (video_id,)).fetchone()
        return bool(row and await self._verify(*row, manual=True))

    async def _verify(self, target, rpid, requested, attempts, *, manual=False) -> bool:
        try:
            lookup = partial(_check_public, video_lookup=self.video_lookup) if self.video_lookup else _check_public
            report = await asyncio.to_thread(lookup, target, rpid, self.mention_uid if requested else None)
        except (BilibiliError, HTTPException, OSError, ValueError, RecursionError):
            report = _Result("unavailable")
        author_tag = None
        if (self.author_lookup and report.status == "missing" and report.missing_aid
                and (manual or attempts >= 1)):
            try:
                author_tag = await asyncio.to_thread(self.author_lookup, target, report.missing_aid, rpid,
                                                     self.mention_uid if requested else None)
            except (BilibiliError, HTTPException, OSError, ValueError, RecursionError):
                pass  # An owner lookup cannot change the visitor's result.
        now = time.time()
        retry_at = None
        if manual and (report.status != "visible" or (requested and not report.mention_verified)):
            previous = self.db.execute("SELECT retry_at FROM comment_check WHERE rpid=?", (rpid,)).fetchone()
            retry_at = previous[0] if previous else now + _RETRY_DELAYS[0]
        elif attempts < len(_RETRY_DELAYS) and (report.status != "visible" or (requested and not report.mention_verified)):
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
                  attempts if manual else attempts + 1, retry_at))
            self.db.execute("DELETE FROM comment_author_check WHERE rpid=?", (rpid,))
            if type(author_tag) is bool:
                self.db.execute("INSERT INTO comment_author_check VALUES (?, ?, ?)", (rpid, now, int(author_tag)))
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
                   COALESCE(c.published_at, e.created_at, 0), e.text, a.tag_matched
            FROM (SELECT rowid AS sequence, * FROM comment_receipt ORDER BY rowid DESC LIMIT ?) AS r
            LEFT JOIN comment_check AS c ON c.rpid=r.rpid
            LEFT JOIN comment_author_check AS a ON a.rpid=r.rpid AND a.checked_at=c.checked_at
            LEFT JOIN {events} AS e ON e.channel='bilibili' AND e.kind='comment' AND e.url=?||r.target
            ORDER BY r.sequence DESC
        """, (max(0, min(limit, 100)), _PUBLIC_BASE + "/video/"))
        reports = []
        for target, requested, status, title, verified, checked_at, posted, text, author_tag in rows:
            if not isinstance(target, str) or not _BV.fullmatch(target):
                continue
            local_title, _, body = (text or "").rpartition("》留言：")
            status = status or "pending"
            label = _LABELS[status]
            author_seen = status == "missing" and author_tag is not None
            if author_seen:
                label = "作者端可见，访客未查到"
            if status == "visible" and requested:
                label += " · 已确认 @ 你" if verified else " · 提及未核实"
            reports.append({
                "url": f"{_PUBLIC_BASE}/video/{target}",
                "title": title or safe_public_line(local_title.removeprefix("在《"), 160),
                "body": safe_public_line(body, 95), "created_at": posted,
                "mention_requested": bool(requested), "mention_verified": bool(verified),
                "author_visible": author_seen, "author_mention_verified": author_seen and bool(author_tag),
                "status": status, "label": label, "checked_at": checked_at or 0,
            })
        return reports
