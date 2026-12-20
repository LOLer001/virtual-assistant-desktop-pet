"""Recover an explicitly bound local NapCat instance without retaining QQ credentials."""

from __future__ import annotations

import asyncio
from hashlib import file_digest, sha256
from hmac import compare_digest
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, Request

from .connectors import _NoRedirect, _account
from .settings import qq_token, read_json, write_json

log = logging.getLogger(__name__)

# Only these fixed messages cross the process boundary. Never expose WebUI messages,
# URLs, login identifiers, QR data or credentials via the status file or log.
LABELS = {
    "reconnecting": ("正在重连", "QQ 连接断了，我正在重新连接。"),
    "starting": ("启动中", "正在恢复本机 QQ 服务。"),
    "quick": ("快速登录", "正在用这台电脑保存的 QQ 登录状态重新连接。"),
    "scan": ("请扫码", "我需要重新登录 QQ。\n点「扫码登录」，用手机确认就好。"),
    "confirm": ("请确认", "已扫到二维码，请在手机 QQ 上确认登录。"),
    "checking": ("核对中", "QQ 登录已确认，正在核对账号和私聊连接。"),
    "bridge": ("私聊未连上", "QQ 已登录，私聊接口还没连上。我会继续重试。"),
    "different": ("账号不符", "登录的不是这个助手绑定的 QQ，已暂停收发。请切换到绑定账号。"),
    "manual": ("需要验证", "手机 QQ 提示账号需要验证。\n请先按手机提示处理，再点「恢复登录」。"),
    "unavailable": ("连接中断", "本机 QQ 登录服务没有响应。我会继续检查，不会重复启动。"),
    "config": ("检查设置", "QQ 登录服务与本机绑定信息不一致。请检查账号、端口和连接令牌。"),
    "online": ("已连接", "QQ 已恢复，可以继续私聊。"),
}
NEEDS_USER = frozenset({"scan", "manual", "different", "confirm", "config", "unavailable", "bridge"})
LOGIN_STATES = frozenset({"scan", "confirm", "checking", "manual"})
BINDING = "qq-recovery.json"
HOLD = "qq-verification-required"
ENGINE_FILES = ("node.exe", "index-profile.js", "napcat/napcat-profile.mjs")


class BindingError(ValueError):
    """Never send a credential or start an executable if local identity checks fail."""


def _directory(raw):
    if not isinstance(raw, str) or not raw or raw.startswith(("//", "\\\\")):
        raise BindingError()
    p = Path(raw)
    if not p.is_absolute() or not p.is_dir():
        raise BindingError()
    p = p.resolve(strict=True)
    if str(p).startswith(("//", "\\\\")):
        raise BindingError()
    return p


def _fingerprints(engine: Path) -> dict:
    result = {}
    for name in ENGINE_FILES:
        target = (engine / name).resolve(strict=True)
        if not target.is_relative_to(engine) or not target.is_file():
            raise BindingError()
        with target.open("rb") as file:
            result[name] = file_digest(file, "sha256").hexdigest()
    return result


def _running(engine: Path) -> bool:
    """A failed inventory is inconclusive, so callers must not start a second client."""
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
        "ForEach-Object {if(!$_.ExecutablePath){throw 'unknown process'};$_.ExecutablePath}"
    )
    info = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", script],
                          check=True, capture_output=True, timeout=9, creationflags=subprocess.CREATE_NO_WINDOW)
    return any(Path(p.strip()).resolve() == (engine / "node.exe").resolve()
               for p in info.stdout.decode("utf-8-sig").splitlines() if p.strip())


def _launch(engine: Path, runtime: Path, pins: dict) -> bool:
    if os.name != "nt" or not pins or _running(engine):
        return False
    if _fingerprints(engine) != pins:
        raise BindingError()
    # In particular do not pass the desktop pet's model API keys, OneBot token,
    # password fallback variables or arbitrary Node options to the separate client.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "HOMEDRIVE",
        "HOMEPATH", "COMPUTERNAME", "USERNAME", "PROCESSOR_ARCHITECTURE", "COMSPEC", "PATH",
    }}
    env.update(NAPCAT_WORKDIR=str(runtime), NAPCAT_QQ_DATA_DIR=str(runtime / "qq-profile"))
    subprocess.Popen([str(engine / "node.exe"), "index-profile.js"], cwd=engine, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    return True


class NapCat:
    """Small WebUI client for one preconfigured loopback-only account."""

    def __init__(self, home: Path, qq: dict, token: str, *, binding=None):
        self.home, self.qq, self._token = home, qq, token
        self.bot = _account(qq.get("bot_id"))
        self._http = build_opener(ProxyHandler({}), _NoRedirect())
        self._session = ""
        self._session_for = None
        self._bind(binding)

    def _bind(self, binding=None):
        try:
            self._validate(binding)
        except (OSError, KeyError, TypeError, AttributeError, ValueError):
            # Missing or unreadable local configuration is not a network outage.
            # Do not trigger process recovery or disclose a profile path in errors.
            raise BindingError() from None

    def _validate(self, binding):
        opt = read_json(self.home / BINDING) if binding is None else binding
        runtime = _directory(opt.get("runtime"))
        address = urlsplit(self.qq["ws_url"])
        peer = _account(self.qq.get("peer_id"))
        if (not self.bot or not peer or self.bot == peer or not self._token
                or address.scheme != "ws" or address.hostname != "127.0.0.1"
                or address.username is not None or address.query or address.fragment or not address.port):
            raise BindingError()
        cfg = runtime / "config"
        web = read_json(cfg / "webui.json")
        if str(web.get("autoLoginAccount") or "") not in ("", str(self.bot)):
            raise BindingError()
        account = cfg / f"onebot11_{self.bot}.json"
        network = read_json(account if account.exists() else cfg / "onebot11.json")["network"]
        servers = network.get("websocketServers", [])
        if not isinstance(servers, list) or not any(
            isinstance(s, dict) and s.get("enable") is True
            and s.get("host") == "127.0.0.1" and s.get("port") == address.port
            and compare_digest(str(s.get("token", "")), self._token) for s in servers
        ):
            raise BindingError()
        port = opt.get("webui_port")
        if (web.get("host") != "127.0.0.1" or web.get("disableWebUI") or web.get("enable2FA")
                or type(port) is not int or not 1 <= port <= 65535 or web.get("port") != port
                or not isinstance(web.get("token"), str) or not web["token"]):
            raise BindingError()
        self.runtime = runtime
        self._base = f"http://127.0.0.1:{port}/api/"
        self._auth = sha256((web["token"] + ".napcat").encode()).hexdigest()
        if self._session_for != (self._base, self._auth):
            self._session = ""
            self._session_for = self._base, self._auth
        self.options = opt

    def ensure_process(self):
        self._bind()
        if not self.options.get("engine") or (self.home / HOLD).exists():
            return False
        engine = _directory(self.options["engine"])
        if not (self.runtime / "qq-profile").is_dir():
            raise BindingError()
        return _launch(engine, self.runtime, self.options.get("checksums"))

    def _post(self, route, payload, bearer=""):
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        req = Request(self._base + route, json.dumps(payload).encode(), headers, method="POST")
        with self._http.open(req, timeout=12 if route.endswith("RefreshQRcode") else 4) as response:
            result = json.loads(response.read(256 * 1024))
        if not isinstance(result, dict):
            raise BindingError()
        return result

    def _api(self, action, **params):
        if not self._session:
            login = self._post("auth/login", {"hash": self._auth})
            self._session = (login.get("data") or {}).get("Credential") or ""
            if not isinstance(self._session, str) or not self._session:
                raise BindingError()
        try:
            reply = self._post("QQLogin/" + action, params, self._session)
        except HTTPError as exc:
            if exc.code in (401, 403):
                self._session = ""
                raise BindingError() from None
            raise
        if reply.get("code") != 0:
            self._session = ""
            raise BindingError()
        return reply.get("data")

    def state(self):
        self._bind()
        s = self._api("CheckLoginStatus")
        if not isinstance(s, dict) or type(s.get("isLogin")) is not bool:
            raise BindingError()
        if s["isLogin"]:
            info = self._api("GetQQLoginInfo")
            if not isinstance(info, dict) or _account(info.get("uin")) != self.bot:
                return "different", ""
            (self.home / HOLD).unlink(missing_ok=True)
            return "checking", ""
        # On rejection the native client can leave loginPhase as qrcode_scanned.
        # A later QR rotation clears loginError, so keep a local safety latch as well.
        error = str(s.get("loginError") or "")
        hold = self.home / HOLD
        if (any(x in error for x in ("安全验证", "恢复账号", "设备锁", "冻结", "验证码", "安全风险"))
                or re.search(r"""serverErrorCode["']?\s*:\s*["']?168\b""", error)):
            if not hold.exists():
                hold.touch()
            return "manual", ""
        if hold.exists():
            return "manual", ""
        phase = s.get("loginPhase")
        if error and not s.get("qrLoginAccepted") and phase == "qrcode_scanned":
            return "scan", ""
        if phase == "qrcode_scanned":
            return "confirm", ""
        if s.get("qrLoginAccepted") or phase == "initializing":
            return "checking", ""
        if phase in ("reconnecting", "generating_qrcode") or s.get("isOffline"):
            return "reconnecting", ""
        return ("scan", s.get("qrcodeurl") or "") if phase == "waiting_qrcode" or s.get("qrcodeurl") or error else ("starting", "")

    def eligible(self):
        accounts = self._api("GetQuickLoginList")
        return isinstance(accounts, list) and any(_account(x) == self.bot for x in accounts)

    def quick_login(self):
        # Recheck after the list call: never interrupt a scan, a different user or a fresh login.
        if self.state()[0] != "scan":
            return False
        try:
            self._api("SetQuickLogin", uin=str(self.bot))
            return True
        except BindingError:
            return False

    def refresh(self, *, verified=False):
        phase, _ = self.state()
        if phase == "scan" or (phase == "manual" and verified):
            self._api("RefreshQRcode")
            if verified:
                (self.home / HOLD).unlink(missing_ok=True)


def bind(home: Path, qq: dict, token: str, runtime: Path, engine: Path | None = None) -> None:
    """Register only through the local CLI. Never accept program paths through a message."""
    runtime = _directory(str(runtime))
    web = read_json(runtime / "config/webui.json")
    binding = {"runtime": str(runtime), "webui_port": web.get("port")}
    if engine is not None:
        engine = _directory(str(engine))
        if not (runtime / "qq-profile").is_dir():
            raise BindingError()
        binding.update(engine=str(engine), checksums=_fingerprints(engine))
    NapCat(home, qq, token, binding=binding)
    write_json(home / BINDING, binding)


def diagnose(home: Path, qq: dict) -> dict:
    """Report local readiness without a network call, a QR code, paths or account IDs."""
    result = {"bound": (home / BINDING).is_file(), "process_recovery": False}
    if not result["bound"]:
        result["state"] = "socket_only" if qq.get("bot_id") and qq.get("peer_id") else "unpaired"
        return result
    try:
        client = NapCat(home, qq, qq_token(home))
        result["process_recovery"] = bool(client.options.get("engine") and client.options.get("checksums"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        result["state"] = "config"
        return result
    result["state"] = "manual" if (home / HOLD).exists() else "configured"
    return result


class Recovery:
    """State belongs to the service, not individual sockets. Let NapCat try first."""

    def __init__(self, client):
        self.client = client
        self.lost = None
        self.absent = None
        self.next_start = 0.0
        self.tried = False
        self.verified = None

    def reset(self):
        self.lost = self.absent = self.verified = None
        self.tried = False

    def step(self, now):
        if self.lost is None:
            self.lost = now
        try:
            phase, _ = self.client.state()
        except (KeyError, TypeError, ValueError):
            return "config"
        except OSError:
            if self.absent is None:
                self.absent = now
            if now - self.absent < 24:
                return "reconnecting"
            if now >= self.next_start:
                self.next_start = now + 300
                if self.client.ensure_process():
                    return "starting"
            return "unavailable"
        self.absent = None
        if phase == "checking":
            if self.verified is None:
                self.verified = now
            return "bridge" if now - self.verified >= 45 else "checking"
        self.verified = None
        if phase != "scan":
            if phase in ("confirm", "manual", "different"):
                self.tried = True
            return phase
        if not self.tried:
            if now - self.lost < 10:
                return "reconnecting"
            self.tried = True
            if self.client.eligible() and self.client.quick_login():
                return "quick"
        return "scan"


def record_change(home: Path, phase: str) -> None:
    """Retain a short local diagnosis across restarts, with no account or message data."""
    if phase not in LABELS:
        return
    path = home / "qq-connection.json"
    try:
        events = read_json(path).get("events", [])
    except (OSError, ValueError):
        events = []
    if not isinstance(events, list):
        events = []
    events = [{"state": e["state"], "time": e["time"]} for e in events[-19:]
              if isinstance(e, dict) and isinstance(e.get("state"), str) and e["state"] in LABELS
              and type(e.get("time")) is int]
    if not events or events[-1]["state"] != phase:
        events.append({"state": phase, "time": int(time.time())})
        try:
            write_json(path, {"events": events})
        except OSError:
            pass


async def monitor(home, config, token, qq, display):
    """Diagnose login while disconnected. Do not stall the chat, scheduler or UI."""
    watcher = None
    previous = ""
    while True:
        phase = "online"
        if qq.connected:
            if watcher:
                watcher.reset()
        else:
            try:
                if watcher is None:
                    watcher = Recovery(await asyncio.to_thread(NapCat, home, config, token))
                phase = await asyncio.to_thread(watcher.step, time.monotonic())
            except Exception as exc:
                log.warning("QQ connection check unavailable (%s).", type(exc).__name__)
                phase = "config"
            if qq.connected:
                phase = "online"
                if watcher:
                    watcher.reset()
            elif phase in ("checking", "quick", "bridge"):
                qq.retry_now()
        if phase != previous:
            if phase == "online":
                # Both get_login_info and get_status were verified by the OneBot receiver.
                try:
                    (home / HOLD).unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not clear the local QQ verification marker.")
            display.qq_link = phase
            display.qq_connected = qq.connected
            display.write("idle" if phase == "online" else "offline", LABELS[phase][1])
            await asyncio.to_thread(record_change, home, phase)
            log.info("QQ connection state: %s", phase)
            previous = phase
        if phase in ("checking", "quick", "confirm"):
            await asyncio.sleep(1)
        elif phase in ("bridge", "config", "different", "manual", "unavailable"):
            await asyncio.sleep(12)
        else:
            await asyncio.sleep(3)
