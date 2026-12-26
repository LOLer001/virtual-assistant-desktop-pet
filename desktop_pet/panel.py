"""On-demand local desktop journal. Both pet hosts use their own SQLite file."""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import time
import webbrowser
from zoneinfo import ZoneInfo

from . import cloud_link
from .comment_checks import CommentChecks
from .connectors import BiliClient
from .continuity import CompanionJournal
from .core import Store, _STYLES
from .desk import Desk, daily_counts, focus_until, set_focus, set_reset_watch
from .journal_icon import favicon, watch_window
from .memory import MemoryBook
from .overlay import read_status
from .reminders import Reminders
from .settings import PERSONAS, read_json
from .workflows import PUBLIC_WORK, daily_time, public_topic


_ROOT = Path(__file__).resolve().parent
_log = logging.getLogger(__name__)
_FILES = {
    "/": ("text/html; charset=utf-8", _ROOT / "panel/index.html"),
    "/journal.css": ("text/css; charset=utf-8", _ROOT / "panel/journal.css"),
    "/journal.js": ("text/javascript; charset=utf-8", _ROOT / "panel/journal.js"),
}
_ACTIVITIES = {
    "share": "分享到 QQ", "discovery": "刷到视频", "observed": "查看作品", "comment": "已提交评论",
    "comment_reply": "回复了评论", "proactive": "主动搭话", "news": "发送新闻表",
    "reminder": "已发送提醒", "reset_alert": "发送重置提醒", "app_opened": "打开了允许的应用",
}


class PanelData:
    def __init__(self, home: Path, settings: dict, store: Store):
        self.home, self.store = home, store
        self.host = settings["host"]
        self.zone = ZoneInfo(settings.get("news", {}).get("timezone", "Asia/Shanghai"))
        self.bili = settings.get("bilibili", {})
        self.sharing = settings.get("sharing", {}).get("enabled", True)
        self.qq_paired = all(settings.get("qq", {}).get(k) for k in ("bot_id", "peer_id"))
        self.reminders = Reminders(store.db, self.zone)
        self.memories = MemoryBook(store.db)
        self.checks = CommentChecks(store.db, self.bili.get("mention_uid"))
        self.journal = CompanionJournal(home)
        self.desk = Desk(store, self.journal, self.zone, self.checks)

    def _timeline(self) -> list[dict]:
        result = []
        events = self.journal.recent(18, channel="bilibili") + self.journal.recent(30, channel="qq")
        events.extend(self.journal.recent(5, channel="desktop", kind="app_opened"))
        for event in sorted(events, key=lambda item: item["id"], reverse=True):
            kind = event["kind"]
            if kind not in _ACTIVITIES:
                continue
            visible = event["channel"] == "bilibili" or kind in ("share", "news")
            url = event.get("url")
            text = event["text"] if visible else ""
            if url:
                text = text.replace(url, "").strip()
            result.append({"label": _ACTIVITIES[kind], "at": event["created_at"], "kind": kind,
                           "text": text,
                           "url": url if url and PUBLIC_WORK.fullmatch(url) else ""})
            if len(result) >= 5:
                break
        return result

    def _controls(self) -> dict:
        allow_comments = self.bili.get("allow_comments") is True
        allow_mentions = bool(allow_comments and self.bili.get("allow_mentions") and self.bili.get("mention_uid"))
        comments = allow_comments and self.store.get("comments", True) is True
        return {"sharing": self.store.get("sharing", self.sharing) is True,
                "proactive": self.store.get("proactive", True) is True,
                "comments": comments, "mentions": comments and allow_mentions and self.store.get("mentions", True) is True,
                "can_comment": allow_comments, "can_mention": allow_mentions and comments}

    def snapshot(self, *, private: bool = False) -> dict:
        status = read_status(self.home)
        try:
            live = read_json(self.home / "status.json")
        except (OSError, ValueError):
            live = {}
        online = bool(live.get("qq_connected") and status.activity not in ("offline", "stopped", "waiting_configuration"))
        from .model_routes import saved_status
        from .cloud_node import healthy
        cloud = (self.home / "node.json").is_file()
        if cloud and not healthy(self.home):
            online = False
        try:
            provider = read_json(self.home / "settings.json").get("provider", {})
        except (OSError, ValueError):
            provider = {}
        models = saved_status(self.home, self.host, provider)
        session = self.bili.get("session_path") or "bilibili-session.json"
        cards = self.memories.items() if private else []
        current = self.store.get("news")
        if current:
            now = datetime.now(self.zone)
            issued = self.store.has_attempt("news", now.date().isoformat())
            earliest = now.date() + timedelta(days=int(issued))
            date = max(earliest, datetime.fromisoformat(current["first"]).date())
            due = datetime.fromisoformat(f"{date}T{current['time']}").replace(tzinfo=self.zone)
            current = {"time": current["time"], "due_at": due.timestamp()}
        return {
            "name": PERSONAS[self.host][1], "host": self.host, "online": online, "paired": self.qq_paired,
            "mode": "cloud" if cloud else "local", "service_ok": healthy(self.home) if cloud else online,
            "models": {key: models.get(key) for key in ("mode", "verified", "chat", "model", "background", "next_check", "check_ok")},
            "updated_at": live.get("updated_at", ""),
            "bili_saved": (self.home / session).is_file(), "activity": status.caption, "detail": status.detail,
            "url": status.url if PUBLIC_WORK.fullmatch(status.url) else "", "timezone": self.zone.key,
            "focus_until": focus_until(self.store), "counts": daily_counts(self.store.db, self.zone),
            "timeline": self._timeline(), "checks": self.checks.recent(12), "recent": self.desk.recent(),
            "saved": self.desk.saved(), "memories": cards,
            "card_count": self.store.db.execute("SELECT count(*) FROM memory_card").fetchone()[0],
            "reminders": self.reminders.upcoming(100), "news": current, "reset": self.store.get("codex_reset_watch"),
            "tone": self.store.get("tone_preset") or self.store.get("tone") or "默认",
            "tones": ["默认", *_STYLES], "topics": self.store.get("topics", []), "controls": self._controls(),
        }

    def change(self, request: dict) -> str:
        action, value = request.get("action"), request.get("value")
        rid = request.get("id")
        valid_id = type(rid) is int and 0 < rid < 2**53
        if action == "recheck":
            # Only review the assistant's own recent receipts. No arbitrary URLs,
            # no retries of the original write and no changes to posting controls.
            item = next((x for x in self.checks.recent(12) if x["url"] == value), None)
            if not item or not isinstance(value, str):
                raise ValueError("请从最近的评论中选择。")
            if time.time() - item["checked_at"] < 60:
                return "刚核验过这条评论，稍后再试。"
            path = self.home / (self.bili.get("session_path") or "bilibili-session.json")
            client = BiliClient(path, self.bili.get("mention_uid"))
            self.checks.video_lookup = client.comment_video
            self.checks.author_lookup = client.comment_author_view
            if not asyncio.run(self.checks.recheck(value.rsplit("/", 1)[-1])):
                raise ValueError("没有找到这条评论的回执。")
            current = next((x for x in self.checks.recent(12) if x["url"] == value), None)
            return current["label"] if current else "已更新评论核验结果。"
        if action == "focus":
            set_focus(self.store, value)
            return "已开始专注。" if value else "专注已结束。"
        if action == "switch":
            key = request.get("key")
            if key not in ("comments", "mentions", "sharing", "proactive") or type(value) is not bool:
                raise ValueError
            if value and key in ("comments", "mentions"):
                enabled = self._controls()["can_comment" if key == "comments" else "can_mention"]
                if not enabled:
                    raise ValueError("请先在本机配置对应的 B 站权限。")
            self.store.set(key, value)
            return "设置已保存。"
        if action == "tone" and value in ["默认", *_STYLES]:
            style = value if value != "默认" else None
            self.store.set_many({"tone": style, "tone_preset": style})
            return "聊天语气已更新。"
        if action == "topics" and isinstance(value, list) and len(value) <= 8:
            topics = [public_topic(item) for item in value]
            if any(not item for item in topics):
                raise ValueError("请输入公开的题材名称，每项 2 到 28 个字。")
            self.store.set("topics", list(dict.fromkeys(topics)))
            return "分享偏好已更新。"
        if action == "news":
            if value is None:
                self.store.set("news", None)
                return "已取消每日新闻表。"
            scheduled = daily_time(value)
            if scheduled:
                now = datetime.now(self.zone)
                first = now.date() + timedelta(days=int(scheduled <= now.strftime("%H:%M")))
                self.store.set("news", {"time": scheduled, "first": first.isoformat()})
                return f"新闻表已设为每天 {scheduled}。"
        if action == "reset":
            if value is None:
                self.store.set("codex_reset_watch", None)
                return "重置提醒已关闭。"
            set_reset_watch(self.store, value)
            return f"每隔 {value} 小时检查一次。"
        if action == "reminder" and isinstance(value, str) and 0 < len(value) <= 220:
            reply = self.reminders.create(value)
            if reply:
                return reply
            raise ValueError("请写明时间，如「明天上午九点提醒我开会」。")
        if action == "cancel" and valid_id:
            return "已取消提醒。" if self.reminders.cancel(rid) else "找不到这条提醒。"
        if action == "remember" and isinstance(value, str):
            if rid is None:
                return self.memories.add(value)
            if valid_id:
                return self.memories.edit(rid, value)
        if action == "forget" and valid_id:
            return "已经忘掉这条记忆。" if self.memories.forget(rid) else "没有这条记忆。"
        if action == "save":
            return self.desk.save(value)
        if action == "unsave" and valid_id:
            return "已移出收藏。" if self.desk.remove(rid) else "没有这条收藏。"
        raise ValueError("请检查输入内容。")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _write(self, payload: bytes, mime: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "private, max-age=3600" if mime == "image/png" else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, data: dict, status: int = 200) -> None:
        self._write(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def _authorized(self) -> bool:
        key = self.headers.get("X-Pet-Key", "")
        return (self.headers.get("Host") == self.server.address and key.isascii()
                and secrets.compare_digest(key, self.server.key)
                and self.headers.get("Origin", self.server.origin) == self.server.origin)

    def do_GET(self):
        if self.headers.get("Host") != self.server.address:
            return self._json({}, 403)
        if self.path in ("/journal.ico", "/favicon.ico"):
            return self._write(favicon(self.server.settings["host"]), "image/x-icon")
        if self.path in self.server.files:
            mime, path = self.server.files[self.path]
            return self._write(path.read_bytes(), mime)
        if self.path not in ("/api/overview", "/api/private") or not self._authorized():
            return self._json({}, 403)
        self._access()

    def do_POST(self):
        if (self.path != "/api/action" or not self._authorized()
                or self.headers.get_content_type() != "application/json"):
            return self._json({}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._json({"error": "请求格式有误。"}, 400)
        self._access(request)

    def _access(self, request: dict | None = None):
        self.server.last_request = time.monotonic()
        try:
            if cloud_link.linked(self.server.home):
                op = "action" if request is not None else "private" if self.path == "/api/private" else "overview"
                try:
                    result = self.server.remote.request(op, request)
                except cloud_link.LinkError:
                    return self._json({"error": "云端尚未确认操作，请刷新核对，避免重复提交。"}, 503)
                self._json(result)
                self.server.ready = True
                return
            with closing(Store(self.server.home / "state.sqlite3")) as store:
                panel = PanelData(self.server.home, self.server.settings, store)
                if request is None:
                    result = panel.snapshot(private=self.path == "/api/private")
                    self._json(result)
                    self.server.ready = True
                    return
                return self._json({"message": panel.change(request)})
        except ValueError as exc:
            return self._json({"error": str(exc) or "请检查输入。"}, 400)
        except (sqlite3.Error, OSError):
            return self._json({"error": "暂时读不到本机记录，请稍后刷新。"}, 503)


class PanelServer(ThreadingHTTPServer):
    def __init__(self, home: Path, settings: dict):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.home, self.settings = home, settings
        self.remote = cloud_link.Session(home, settings["host"])
        self.address = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.address}"
        self.key = secrets.token_urlsafe(32)
        self.ready = False
        pet = PERSONAS[settings["host"]][0]
        self.files = {**_FILES, "/portrait.png": ("image/png", _ROOT / "assets" / f"{pet}.png")}
        self.last_request = time.monotonic()
        self.timeout = 2

    def server_close(self):
        if hasattr(self, "remote"):
            self.remote.close()
        super().server_close()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(8)
        return connection, address


def open_panel(home: Path, settings: dict) -> None:
    with PanelServer(home, settings) as server:
        url = f"{server.origin}/#{server.key}"
        edge = Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe"
        app_icon = None
        launched = False
        if os.name == "nt" and edge.is_absolute() and edge.is_file():
            app_icon = watch_window(settings["host"])
            try:
                subprocess.Popen([str(edge), f"--app={url}", "--window-size=1180,818"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                launched = True
            except OSError:
                app_icon = None
        if not launched and not webbrowser.open_new_tab(url):
            raise RuntimeError("无法打开手记，请检查本机浏览器。")
        initial = time.monotonic()
        try:
            while time.monotonic() - server.last_request < 180:
                server.timeout = .25 if time.monotonic() - initial < 12 else 2
                server.handle_request()
                if app_icon and server.ready:
                    try:
                        app_icon.update()
                    except Exception as exc:
                        _log.warning("无法应用手记窗口图标 (%s)", type(exc).__name__)
                        app_icon.close()
                        app_icon = None
        finally:
            if app_icon:
                app_icon.close()
