"""Windows recovery snapshots. A failed SSH check never changes the active owner."""
from __future__ import annotations

import asyncio
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time

from .cloud_link import LINK, LinkError, compose, read_link, ssh
from .cloud_state import MAX_DATABASE, SAVED, TABLES
from .settings import read_json, write_bytes, write_json

CACHE = "cloud-recovery.dpapi"
INTERVAL = 300
LIMIT = MAX_DATABASE + 65536
REQUIRED = {"setting", "action", "memory_card", "reminder"}
ALLOWED = TABLES - {"turn", "companion_event", "video_reference"}


def _encrypt(raw: bytes) -> bytes:
    if os.name != "nt":
        raise LinkError("加密恢复副本需要 Windows 用户凭据。")
    import win32crypt
    return win32crypt.CryptProtectData(raw, "Desktop Pet Recovery", None, None, None, 1)


def _decrypt(raw: bytes) -> bytes:
    if os.name != "nt":
        raise LinkError("请使用保存副本的 Windows 账号恢复。")
    import win32crypt
    return win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1]


def pairing(home: Path, link: dict) -> str:
    """Bind a recovery record to one pair without exporting their numbers."""
    from .cloud_state import portable_settings
    settings = portable_settings(read_json(home / "settings.json"))
    if settings["host"] != link["host"]:
        raise LinkError("助手配置不匹配。")
    qq = settings["qq"]
    value = f'{link["node"]}:{link["host"]}:{qq["bot_id"]}:{qq["peer_id"]}'
    return sha256(value.encode()).hexdigest()


def _validate(home: Path, link: dict, record: dict) -> dict:
    if (not isinstance(record, dict) or set(record) != {"host", "node", "tables", "saved_at", "pairing"}
            or record["host"] != link["host"] or record["node"] != link["node"]
            or record["pairing"] != pairing(home, link)
            or type(record["saved_at"]) is not int or not 0 < record["saved_at"] <= time.time() + 300):
        raise LinkError("恢复副本不属于当前助手或时间不正确。")
    tables = record["tables"]
    if not isinstance(tables, dict) or not REQUIRED <= tables.keys() <= ALLOWED:
        raise LinkError("恢复副本的数据范围有误。")
    uri = (home / "state.sqlite3").resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
        schemas = {name: [r[1] for r in db.execute(f"PRAGMA table_info({name})")] for name in tables}
    for name, table in tables.items():
        if (not isinstance(table, dict) or set(table) != {"columns", "rows"}
                or not schemas[name] or table["columns"] != schemas[name]
                or not isinstance(table["rows"], list)):
            raise LinkError("恢复副本的表结构无效。")
        for row in table["rows"]:
            if not isinstance(row, list) or len(row) != len(table["columns"]):
                raise LinkError("恢复副本的记录格式无效。")
            if name == "setting" and row[0] not in SAVED:
                raise LinkError("恢复副本包含非迁移设置。")
            if name == "comment_reply_receipt" and row[table["columns"].index("response")]:
                raise LinkError("恢复副本包含不应保存的旧回复。")
    return record


def read_cache(home: Path, link: dict) -> dict:
    path = home / CACHE
    try:
        if path.is_symlink() or path.stat().st_size > LIMIT + 65536:
            raise ValueError
        data = _decrypt(path.read_bytes())
        if len(data) > LIMIT:
            raise ValueError
        return _validate(home, link, json.loads(data))
    except Exception as exc:
        raise LinkError("恢复副本缺失、损坏或身份不符。本机原数据仍保留。") from exc


def save(home: Path, host: str) -> int:
    from .__main__ import instance_lock
    from .cloud import checked_remote
    link = read_link(home, host)
    if link.get("returning"):
        raise LinkError("已开始回迁，不再更新副本。")
    command = f"{compose(host)} exec -T assistant python -B -m desktop_pet.cloud_node checkpoint"
    raw = checked_remote(link, command, timeout=50)
    if len(raw) > LIMIT:
        raise LinkError("副本超过容量限制，已保留旧副本。")
    record = _validate(home, link, json.loads(raw))
    protected = _encrypt(raw)
    if _decrypt(protected) != raw:
        raise LinkError("新副本无法解密，已保留旧副本。")
    with instance_lock(home / "recovery.lock") as own:
        if not own or read_link(home, host) != link or record["pairing"] != pairing(home, link):
            raise LinkError("运行位置变化，未改写副本。")
        if (home / CACHE).is_file():
            try:
                prior = read_cache(home, link)
            except LinkError:
                prior = None
            if prior and prior["saved_at"] >= record["saved_at"]:
                return prior["saved_at"]
        write_bytes(home / CACHE, protected)
    return record["saved_at"]


async def refresh(home: Path, host: str) -> bool:
    """Only the desktop calls this. A failed backup must never stop QQ or the mirror."""
    try:
        await asyncio.to_thread(save, home, host)
        return True
    except Exception:
        return False


def status(home: Path, host: str) -> dict:
    local = (home / "state.sqlite3").is_file() and (home / "settings.json").is_file()
    result = {"local_data": local, "backup_verified": False}
    try:
        link = read_link(home, host)
        data = read_cache(home, link)
    except (OSError, ValueError, LinkError):
        return result
    return {**result, "backup_verified": True, "saved_at": data["saved_at"],
            "age_seconds": max(0, int(time.time()) - data["saved_at"])}


def _require_retired(link: dict) -> None:
    # A working SSH connection takes precedence over a mistaken operator flag.
    # Unreachability by itself is NEVER proof of retirement.
    try:
        p = subprocess.run(ssh(link["target"], "true"), stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=16,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return
    except OSError as exc:
        raise LinkError("本机 SSH 客户端不可用，未切换。") from exc
    if p.returncode != 255:
        raise LinkError("仍能连接这台主机，请用 return-local 停止云端再回迁。")


def recover(home: Path, host: str, *, retired: bool, original: bool = False) -> None:
    from .__main__ import _start, _stop, instance_lock
    from .cloud import CANDIDATE, merge_return
    if retired is not True:
        raise LinkError("请先在云控制台确认旧实例已释放，或已关机且不会再启动。仅断网请勿接管。")
    link = read_link(home, host)
    if (not (home / "state.sqlite3").is_file()
            or read_json(home / "settings.json").get("host") != host):
        raise LinkError("本机原始配置或数据库不可用，未切换。")
    if not original:
        read_cache(home, link)
    _require_retired(link)
    _stop(home)
    with instance_lock(home / "service.lock") as own, instance_lock(home / "recovery.lock") as free:
        if not own or not free or read_link(home, host) != link:
            raise LinkError("后台或运行位置发生变化，请检查状态再试。")
        # Do not delete the owner marker until the local transaction is committed.
        if not original:
            record = read_cache(home, link)
            merge_return(home, link, record)
        write_json(home / "cloud-previous.json", {**link, "retired": True})
        (home / CANDIDATE).unlink(missing_ok=True)
        (home / LINK).unlink()
    _start(home, host, False)
    restored = "本机原有数据" if original else "最近的加密副本"
    print(f"已从{restored}启动本机。未同步的变更无法找回。不要重新启动旧云端。QQ 可能需要扫码。")
