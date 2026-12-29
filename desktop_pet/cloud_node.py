"""Headless companion. Only stdio over the owner's SSH session is used for control."""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import sys
import tempfile
import time

from .cloud_link import DESKTOP_FACTS, MAX_LINE, check_link
from .continuity import WINDOW_ASIDE, safe_window_caption
from .cloud_state import MAX_DATABASE, bili_identity, initialize, portable_settings
from .settings import PERSONAS, PROVIDER_KEYS, read_json, write_json, write_bytes

TRANSFER = Path("/transfer")
DATA = Path("/data")
GATE = Path("/srv/gateway")
KEYS = Path("/srv/keys")
READY = "node.json"


def provision(home: Path, gate: Path, keys: Path, payload: dict) -> None:
    """One-time, offline initialization in a networkless container."""
    os.umask(0o077)
    settings = portable_settings(payload["settings"])
    host = settings["host"]
    node = payload["node"]
    key = payload["key"]
    if not re.fullmatch(r"[0-9a-f]{32}", node) or not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
        raise ValueError("云端身份或模型配置不正确。")
    if payload.get("bili_id"):
        if not re.fullmatch("[0-9a-f]{64}", payload["bili_id"]):
            raise ValueError("B 站身份格式有误。")
        settings["bilibili"]["expected_account"] = payload["bili_id"]
    cfg = gate / "config"
    for directory in (home, cfg, keys):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or any(directory.iterdir()):
            raise ValueError("目标已有文件，未覆盖云端数据。")
    initialize(home, settings, payload.get("tables", {}))
    token = secrets.token_urlsafe(36)
    write_bytes(keys / "onebot", token.encode("ascii"))
    write_bytes(keys / "provider", key.encode("ascii"))
    bot = str(settings["qq"]["bot_id"])
    # The gateway shares only a network namespace with the application.
    # No host ports are published and both interfaces bind to loopback.
    onebot = {"network": {"httpServers": [], "httpClients": [], "websocketClients": [],
                          "websocketServers": [{"name": "pet", "enable": True, "host": "127.0.0.1",
                                                "port": 3001, "token": token, "reportSelfMessage": False,
                                                "enableForcePushEvent": False, "messagePostFormat": "array",
                                                "heartInterval": 30000}]}, "enableLocalFile2Url": False}
    write_json(cfg / "onebot11.json", onebot)
    write_json(cfg / f"onebot11_{bot}.json", onebot)
    write_json(cfg / "webui.json", {"host": "127.0.0.1", "port": 6099, "token": secrets.token_urlsafe(36),
                                    "disableWebUI": False, "enable2FA": False, "enableXForwardedFor": False,
                                    "autoLoginAccount": bot})
    write_json(home / "settings.json", settings)
    write_json(home / "qq-recovery.json", {"runtime": str(gate), "webui_port": 6099})
    write_json(home / READY, {"host": host, "node": node})


def load(home: Path = DATA, keys: Path = KEYS) -> tuple[dict, dict]:
    info = read_json(home / READY)
    settings = read_json(home / "settings.json")
    host = settings["host"]
    check_link({**info, "target": "local"}, host)
    for variable, name in ((PROVIDER_KEYS[host], "provider"), ("DESKTOP_PET_QQ_TOKEN", "onebot")):
        secret = (keys / name).read_text("ascii").strip()
        if not secret or not re.fullmatch(r"[\x21-\x7e]{8,512}", secret):
            raise ValueError("凭据不可用。")
        os.environ[variable] = secret
    engine, model = Path("/srv/models/whisper-cli"), Path("/srv/models/ggml-base.bin")
    if engine.is_file() and os.access(engine, os.X_OK) and model.is_file():
        settings["bilibili"]["transcription"] = {
            "ffmpeg": "/usr/bin/ffmpeg", "whisper": str(engine), "model": str(model)}
    return info, settings


def healthy(home: Path, *, now=None) -> bool:
    try:
        heartbeat = read_json(home / "heartbeat.json")
        owner = read_json(home / "service-meta.json")
        return (owner["run_id"] == heartbeat["run_id"] and
                -5 <= (time.time() if now is None else now) - heartbeat["at"] <= 65)
    except (OSError, KeyError, ValueError, TypeError):
        return False


async def serve(home: Path, settings: dict) -> None:
    from .__main__ import _run
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(_run(home, settings["host"], settings))
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=3)
            if task.done():
                break
            try:
                current = read_json(home / "service-meta.json")
                if current["pid"] == os.getpid():
                    write_json(home / "heartbeat.json", {"at": time.time(), "run_id": current["run_id"]})
            except (OSError, ValueError, KeyError):
                continue
        if not task.cancelled():
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Control:
    def __init__(self, home: Path, settings: dict, info: dict):
        from .core import Store
        from .continuity import CompanionJournal
        self.home, self.settings, self.info = home, settings, info
        self.store = Store(home / "state.sqlite3")
        self.journal = CompanionJournal(home)
        self.login = None

    def close(self):
        self.store.close()

    def process(self, frame: dict) -> dict:
        if (not isinstance(frame, dict) or frame.get("host") != self.info["host"]
                or frame.get("node") != self.info["node"] or not isinstance(frame.get("data"), dict)):
            raise ValueError("云端身份不一致。")
        return {**self.info, "result": self.dispatch(frame["op"], frame["data"])}

    def dispatch(self, op: str, data: dict) -> dict:
        from .model_routes import saved_status
        host = self.info["host"]
        if op == "state":
            events = data.get("desktop", [])
            if not isinstance(events, list) or len(events) > 8:
                raise ValueError
            for item in events:
                if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
                    continue
                aside = item["kind"] == WINDOW_ASIDE
                fields = {"id", "kind", "at", "caption"} if aside else {"id", "kind", "at"}
                if (set(item) != fields or type(item["id"]) is not int or item["id"] <= 0
                        or type(item["at"]) is not int or abs(item["at"] - time.time()) > 240):
                    continue
                text = safe_window_caption(item["caption"]) if aside else DESKTOP_FACTS.get(item["kind"])
                if text:
                    self.journal.record("desktop", item["kind"], text,
                                        event_key=f"desktop/{item['id']}/{item['at']}")
            try:
                state = read_json(self.home / "status.json")
            except (FileNotFoundError, ValueError):
                state = {"host": host, "activity": "offline"}
            preferences = {key: self.store.get(key) for key in ("tone", "tone_preset", "focus_until")}
            return {"status": {key: state[key] for key in ("host", "activity", "detail", "url", "qq_link",
                                                          "qq_connected", "updated_at") if key in state},
                    "healthy": healthy(self.home), "preferences": preferences,
                    "bilibili_session_saved": (self.home / "bilibili-session.json").is_file(),
                    "audio_ready": bool(self.settings.get("bilibili", {}).get("transcription")),
                    "models": {"host": host, **saved_status(self.home, host, self.settings.get("provider", {}))},
                    "bubble": self.journal.next_bubble()}
        if op in ("overview", "private", "action"):
            from .panel import PanelData
            panel = PanelData(self.home, self.settings, self.store)
            if op == "action":
                return {"message": panel.change(data)}
            return panel.snapshot(private=op == "private")
        if op in ("qq", "refresh"):
            from .qq_recovery import NapCat
            from .settings import qq_token
            if not self.login:
                self.login = NapCat(self.home, self.settings["qq"], qq_token(self.home))
            if op == "refresh":
                self.login.refresh(verified=data.get("verified") is True)
                return {"refreshed": True}
            phase, url = self.login.state()
            if phase == "checking" and healthy(self.home) and read_json(self.home / "status.json").get("qq_connected"):
                phase = "online"
            return {"phase": phase, "url": url if phase == "scan" else ""}
        raise ValueError("不支持的云端操作。")


def rpc(input_stream, output_stream, service):
    while True:
        line = input_stream.readline(65537)
        if not line or len(line) > 65536 or not line.endswith(b"\n"):
            return
        try:
            result = service.process(json.loads(line))
            payload = json.dumps(result, allow_nan=False, ensure_ascii=False).encode() + b"\n"
            if len(payload) > MAX_LINE:
                raise ValueError
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error, RecursionError):
            # Never echo a protocol message or traceback containing private inputs.
            payload = b'{"error":"unavailable"}\n'
        output_stream.write(payload)
        output_stream.flush()


def stage(root: Path, payload: dict) -> None:
    """Prepare a complete tree privately. Only resume is allowed to promote it."""
    if (root / "live").exists():
        raise ValueError("云端已经接管。")
    pending = root / "pending"
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-") as folder:
        base = Path(folder)
        dest = base / "node"
        provision(dest / "state", dest, dest / "keys", payload)
        # The runtime sees the final read-only gateway mount, not this temporary build directory.
        write_json(dest / "state/qq-recovery.json", {"runtime": str(GATE), "webui_port": 6099})
        for name in ("qq", "cache", "reports"):
            (dest / name).mkdir(mode=0o700)
        write_bytes(dest / "owner", payload["node"].encode("ascii"))
        if pending.exists():
            # Only a never-promoted staging tree from our own interrupted attempt
            # can be superseded. A running or retired node is never overwritten.
            if (pending.is_symlink() or (pending / "owner").read_text("ascii") != payload["node"]
                    or (pending / "state/service-meta.json").exists()):
                raise ValueError("待切换环境的身份不匹配。")
            pending.rename(base / "previous")
        dest.rename(pending)


def probe(payload: dict) -> None:
    from .model_routes import ModelRouter
    host, key = payload["host"], payload["key"]
    if host not in PERSONAS or not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
        raise ValueError
    with tempfile.TemporaryDirectory() as temp:
        os.environ[PROVIDER_KEYS[host]] = key
        router = ModelRouter(Path(temp), host, payload["provider"])
        asyncio.run(router.refresh(probe=True, persist=False))
    print("ok", flush=True)


def main(mode: str) -> int:
    os.umask(0o077)
    if mode == "init":
        raw = sys.stdin.buffer.read(MAX_DATABASE + 65537)
        if len(raw) > MAX_DATABASE + 65536:
            raise ValueError
        stage(TRANSFER, json.loads(raw))
        return 0
    if mode == "probe":
        probe(json.loads(sys.stdin.buffer.read(16384)))
        return 0
    if mode == "checkpoint":
        from .cloud_recovery import pairing
        from .cloud_state import snapshot
        info = read_json(DATA / READY)
        if not healthy(DATA):
            raise ValueError("本次云端心跳无效，保留上一份本地副本。")
        print(json.dumps({"host": info["host"], "node": info["node"], "saved_at": int(time.time()),
                          "pairing": pairing(DATA, info), "tables": snapshot(DATA / "state.sqlite3", include_history=False)},
                         ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        return 0
    if mode == "export":
        from .cloud_state import snapshot
        state = TRANSFER / "live/state"
        info = read_json(state / READY)
        print(json.dumps({**info, "tables": snapshot(state / "state.sqlite3", include_history=True)}, ensure_ascii=False))
        return 0
    if mode == "health":
        return 0 if healthy(DATA) else 1
    info, settings = load()
    if mode == "run":
        asyncio.run(serve(DATA, settings))
    elif mode == "rpc":
        with closing(Control(DATA, settings, info)) as service:
            rpc(sys.stdin.buffer, sys.stdout.buffer, service)
    elif mode == "verify":
        from .model_routes import ModelRouter
        router = ModelRouter(DATA, info["host"], settings["provider"])
        asyncio.run(router.refresh(probe=True, persist=False))
    elif mode == "bilibili":
        from .connectors import bilibili_login
        expected = settings["bilibili"].get("expected_account")

        def display(url):
            print(json.dumps({"node": info["node"], "url": url}), flush=True)
        bilibili_login(DATA / "bilibili-session.json", show=display,
                       exclude=settings["bilibili"].get("mention_uid"),
                       identity_ok=lambda uid: not expected or bili_identity(info["node"], uid) == expected)
        print("ok", flush=True)
    else:
        raise ValueError
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except Exception as exc:
        print("Cloud action failed:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
