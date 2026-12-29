"""Private desktop connection to the single cloud owner. Never open an inbound port."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from .continuity import WINDOW_ASIDE, safe_window_caption
from .settings import PERSONAS, read_json, write_json

LINK = "cloud-link.json"
MAX_LINE = 2 * 1024 * 1024
PREFIX = ".local/share/desktop-pet-cloud"


class LinkError(RuntimeError):
    pass


def check_target(target: str) -> str:
    # A pre-verified OpenSSH hostname, user@hostname or an SSH config alias.
    if not isinstance(target, str) or not re.fullmatch(
            r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,40}@)?[A-Za-z0-9][A-Za-z0-9_.-]{0,180}", target):
        raise LinkError("请填写已经验证的 SSH 主机或别名。")
    return target


def check_link(link: dict, host: str) -> dict:
    if (host not in PERSONAS or not isinstance(link, dict) or link.get("host") != host
            or not isinstance(link.get("node"), str) or not re.fullmatch("[a-f0-9]{32}", link["node"])):
        raise LinkError("云端身份与当前助手不一致。")
    check_target(link.get("target"))
    return link


def linked(home: Path) -> bool:
    # Fail closed even when a user has truncated the file. A broken link must
    # never cause a second QQ dispatcher to start on the desktop.
    return os.path.lexists(home / LINK)


def read_link(home: Path, host: str) -> dict:
    return check_link(read_json(home / LINK), host)


def ssh(target: str, command: str) -> list[str]:
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=2", "-o", "StrictHostKeyChecking=yes", "-o", "ClearAllForwardings=yes",
            "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "RequestTTY=no",
            check_target(target), command]


def remote_dir(host: str) -> str:
    if host not in PERSONAS:
        raise LinkError("未知宿主。")
    return f'"$HOME/{PREFIX}/{host}"'


def compose(host: str) -> str:
    return f"docker compose -p pet-{host} -f compose.yaml"


def channel(link: dict) -> list[str]:
    host = link["host"]
    check_link(link, host)
    if link.get("returning"):
        raise LinkError("正在回迁，暂时不能访问云端。")
    command = (f"cd {remote_dir(host)} && {compose(host)} exec -T assistant "
               "python -B -m desktop_pet.cloud_node rpc")
    return ssh(link["target"], command)


def message(link: dict, op: str, data: dict | None = None) -> bytes:
    frame = json.dumps({"node": link["node"], "host": link["host"], "op": op, "data": data or {}},
                       ensure_ascii=False, allow_nan=False).encode() + b"\n"
    if len(frame) > 65536:
        raise LinkError("请求过长。")
    return frame


def unpack(link: dict, line: bytes) -> dict:
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise LinkError("没有收到完整的云端响应。")
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        raise LinkError("云端响应格式不正确。") from None
    if (not isinstance(obj, dict) or obj.get("node") != link["node"] or obj.get("host") != link["host"]
            or not isinstance(obj.get("result"), dict)):
        raise LinkError("未能核对云端身份或确认本次操作。")
    return obj["result"]


class Session:
    """Serialize desktop requests on a bounded, reconnectable SSH stdio stream."""

    def __init__(self, home: Path, host: str):
        self.home, self.host = home, host
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pet-ssh")
        self._process = None
        self._link = None
        self._closed = False

    def _disconnect(self):
        proc, self._process = self._process, None
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    @staticmethod
    def _exchange(proc, frame):
        proc.stdin.write(frame)
        proc.stdin.flush()
        return proc.stdout.readline(MAX_LINE + 1)

    def request(self, op: str, data: dict | None = None) -> dict:
        with self._lock:
            if self._closed:
                raise LinkError("会话已结束。")
            try:
                link = read_link(self.home, self.host)
                frame = message(link, op, data)
                if self._link != link or self._process is None or self._process.poll() is not None:
                    self._disconnect()
                    self._process = subprocess.Popen(
                        channel(link), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self._link = link
                line = self._pool.submit(self._exchange, self._process, frame).result(timeout=22)
                return unpack(link, line)
            except (OSError, ValueError, TimeoutError, LinkError):
                # A lost response may follow a successful write. Never replay it.
                self._disconnect()
                raise LinkError("没有收到云端确认，未重发请求。") from None

    def close(self):
        with self._lock:
            self._closed = True
            self._disconnect()
            self._pool.shutdown(wait=False, cancel_futures=True)


def request(home: Path, host: str, op: str, data: dict | None = None) -> dict:
    """Interactive requests are never automatically retried, including on lost replies."""
    try:
        link = read_link(home, host)
        result = subprocess.run(channel(link), input=message(link, op, data), capture_output=True,
                                timeout=22, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise LinkError("云端连接中断，未重发请求。")
        return unpack(link, result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise LinkError("暂时无法连接云端，未重发请求。") from None


def mirror(home: Path, host: str, node: str, data: dict, store, journal) -> None:
    from .workflows import PUBLIC_WORK
    from .__main__ import _status

    live = data.get("status")
    if not isinstance(live, dict) or live.get("host") != host:
        raise LinkError("云端状态无效。")
    # The cloud PID has no meaning on the desktop. Use the local mirror PID.
    activity = str(live.get("activity", "offline"))[:40]
    state = _status(host, activity, str(live.get("detail", ""))[:260])
    url = live.get("url")
    state.update(qq_connected=live.get("qq_connected") is True, qq_link=str(live.get("qq_link", ""))[:32],
                 url=url if isinstance(url, str) and PUBLIC_WORK.fullmatch(url) else "", cloud=True)
    if not data.get("healthy"):
        state.update(activity="offline", detail="云端服务心跳超时，正在重新检查。", qq_connected=False, qq_link="")
    write_json(home / "status.json", state)
    sync = data.get("preferences", {})
    if isinstance(sync, dict):
        for key in ("tone", "tone_preset", "focus_until"):
            if key in sync and store.get(key) != sync[key]:
                store.set(key, sync[key])
    routes = data.get("models", {})
    if isinstance(routes, dict) and routes.get("verified") and routes.get("host") == host:
        try:
            old = read_json(home / "cloud-models.json")
        except (OSError, ValueError):
            old = {}
        if old != routes:
            write_json(home / "cloud-models.json", routes)
    event = data.get("bubble")
    if (state["qq_connected"] and isinstance(event, dict) and type(event.get("id")) is int
            and event.get("channel") in ("qq", "bilibili") and isinstance(event.get("text"), str)
            and type(event.get("created_at")) in (int, float) and abs(time.time() - event["created_at"]) <= 180):
        journal.record(event["channel"], event.get("kind"), event["text"], url=event.get("url", ""),
                       mood=event.get("mood", ""), bubble=True, event_key=f"cloud/{node}/{event['id']}")


DESKTOP_FACTS = {"rice": "刚才在桌面吃了口白饭。", "app_opened": "刚才在桌面打开了一个允许使用的软件。"}


def desktop_activity(journal, last_id: int) -> list[dict]:
    """Forward actions by type, plus only the screened caption of a displayed observation."""
    events = []
    for row in journal.recent(8, max_age_seconds=180, channel="desktop"):
        if row["id"] <= last_id:
            continue
        item = {"id": row["id"], "kind": row["kind"], "at": int(row["created_at"])}
        if row["kind"] == WINDOW_ASIDE:
            caption = safe_window_caption(row["text"])
            if not caption or row.get("url") or row.get("bubble"):
                continue
            item["caption"] = caption
        elif row["kind"] not in DESKTOP_FACTS:
            continue
        events.append(item)
    return events


_log = logging.getLogger(__name__)


def _permission_notice(stage: str, error: PermissionError) -> None:
    # OS exceptions can contain private paths. Record only a fixed stage and a numeric code.
    code = getattr(error, "winerror", None) or error.errno or 0
    _log.warning("桌面同步将重试（%s，系统错误 %d）", stage, code)


async def _write_view(operation, *args) -> None:
    """Retry local writes only, without replaying requests or closing a good connection."""
    for delay in (0, .08, .24):
        if delay:
            await asyncio.sleep(delay)
        try:
            operation(*args)
            return
        except PermissionError as error:
            if not delay:
                _permission_notice("同步本机状态" if operation is mirror else "保存连接状态", error)
    # A later heartbeat will bring a fresh view. Never write the old one out of order.


async def follow(home: Path, host: str) -> None:
    """Keep the existing service lock and cloud ownership through transient access failures."""
    delay = 1
    while True:
        started = time.monotonic()
        try:
            await _follow_session(home, host)
            return
        except PermissionError as error:
            _permission_notice("重建本机同步连接", error)
            if time.monotonic() - started > 60:
                delay = 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 45)


async def _follow_session(home: Path, host: str) -> None:
    """A broken desktop connection is not a reason to run the service twice."""
    from .__main__ import _status
    from .continuity import CompanionJournal
    from .cloud_recovery import INTERVAL, refresh
    from .core import Store
    link = read_link(home, host)
    delay = 1
    journal = CompanionJournal(home)
    last_sent, check_after = 0, 0.0
    backup_after, backup = 0.0, None
    with closing(Store(home / "state.sqlite3")) as store:
        while True:
            process = None
            try:
                process = await asyncio.create_subprocess_exec(
                    *channel(link), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=MAX_LINE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                while True:
                    events = desktop_activity(journal, last_sent) if time.monotonic() >= check_after else []
                    process.stdin.write(message(link, "state", {"desktop": events} if events else {}))
                    await asyncio.wait_for(process.stdin.drain(), 10)
                    line = await asyncio.wait_for(process.stdout.readline(), 25)
                    data = unpack(link, line)
                    await _write_view(mirror, home, host, link["node"], data, store, journal)
                    if (os.name == "nt" and data.get("healthy") and time.monotonic() >= backup_after
                            and (backup is None or backup.done())):
                        backup = asyncio.create_task(refresh(home, host))
                        backup_after = time.monotonic() + INTERVAL
                    if events:
                        last_sent = events[-1]["id"]
                    if time.monotonic() >= check_after:
                        check_after = time.monotonic() + 1.8
                    delay = 1
                    await asyncio.sleep(2)
            except (OSError, ValueError, LinkError, TimeoutError):
                state = _status(host, "offline", "暂时连不上云端，还无法确认 QQ 是否在线。正在重连。")
                await _write_view(write_json, home / "status.json", {**state, "cloud": True, "qq_connected": False})
            finally:
                if process and process.returncode is None:
                    if process.stdin is not None:
                        process.stdin.close()
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                    await process.wait()
            await asyncio.sleep(delay)
            delay = min(45, delay * 2)


class RemoteLogin:
    """The desktop still validates and renders the official QR URL locally."""

    def __init__(self, home: Path, host: str):
        self.home, self.host = home, host
        self.runtime = home / "unused-cloud-cache"
        self.session = Session(home, host)

    def close(self):
        self.session.close()

    def state(self) -> tuple[str, str]:
        result = self.session.request("qq")
        return result["phase"], result.get("url", "")

    def refresh(self, *, verified=False):
        self.session.request("refresh", {"verified": verified})
