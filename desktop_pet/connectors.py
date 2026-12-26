"""Local NapCat/OneBot private chat and scoped Bilibili actions."""

import asyncio
from base64 import b64encode
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import closing, suppress
from dataclasses import dataclass, field
from hashlib import md5, sha256
from html import unescape
from http.client import IncompleteRead
from http.cookiejar import CookieJar
from ipaddress import ip_address
from itertools import zip_longest
import json
import logging
import os
from pathlib import Path
import random
import re
import sqlite3
import tempfile
import time
from unicodedata import normalize
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener
from uuid import uuid4
import webbrowser

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from websockets.uri import parse_uri

from .stickers import STICKER_LIMIT, STICKER_SIZE
from .workflows import safe_public_line


logger = logging.getLogger(__name__)
_WIRE_LOGGER = logging.Logger("virtual_assistant.onebot", level=logging.CRITICAL + 1)
_QQ_QUEUE = 64
_QQ_LOGIN_CHECK_SECONDS = 60
_BV = re.compile(r"BV[A-Za-z0-9]{10}")
_PUBLIC_BASE = "https://www.bilibili.com"
_API = "https://api.bilibili.com"
_PASSPORT = "https://passport.bilibili.com"
_NAV = "/x/web-interface/nav"
_VIDEO = "/x/web-interface/view"
_SEARCH = "/x/web-interface/wbi/search/type"
_POPULAR = "/x/web-interface/popular"
_FEED = "/x/web-interface/wbi/index/top/feed/rcmd"
_PLAYER = "/x/player/wbi/v2"
_CARD = "/x/web-interface/card"
_COMMENT = "/x/v2/reply/add"
_REPLY_NOTICES = "/x/msgfeed/reply"
_QR_GENERATE = "/x/passport-login/web/qrcode/generate"
_QR_POLL = "/x/passport-login/web/qrcode/poll"
_PUBLIC_PATHS = {_NAV, _VIDEO, _SEARCH, _POPULAR, _FEED, _PLAYER, _CARD, _COMMENT, _REPLY_NOTICES}
_PROFILE_READS = {"/x/member/web/account", "/x/member/uname/update/message"}
_PROFILE_WRITES = {"/x/member/web/face/update", "/x/member/web/update"}
_SUBTITLE_HOSTS = {"aisubtitle.hdslb.com", "subtitle.hdslb.com", "aisubtitle.bilibili.com"}
_COOKIE_NAMES = {"SESSDATA", "bili_jct", "DedeUserID"}
_OPTIONAL_COOKIES = {"DedeUserID__ckMd5", "buvid3", "buvid4"}
_COMMENT_BLOCKED = {-352, -412, -509, -799, 412, 429, 12015, 12035}
_MIXIN_ORDER = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
    26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
    20, 34, 44, 52,
)
_SEARCH_TOPICS = {
    "二次元": ("二次元", "番剧剪辑", "手书", "MMD", "VOCALOID", "国产动画"),
    "科技": ("数码评测", "芯片原理", "人工智能", "消费电子", "机器人技术"),
}
_TOPIC_SIGNAL = {
    "二次元": re.compile(r"二次元|动画|动漫|番剧|国漫|日漫|国创|手书|漫展|宅舞|mmd|mad·amv|vocaloid|cosplay", re.I),
    "科技": re.compile(r"科技科普|科技综合|数码|计算机技术|人工智能|大模型|机器人|半导体|芯片|光刻|智能家居|硬件|编程|操作系统|\b(?:ai|gpu|cpu|fpga)\b", re.I),
}
_TOPIC_JOINER = re.compile(r"\s*(?:、|以及|(?<=[\u3400-\u9fff]{2})[和与跟](?=[\u3400-\u9fff]{2}))\s*|\s+")
_TOPIC_SUFFIX = re.compile(r"(?:的?\s*(?:这个|那个|这次|是什么|什么)梗|相关(?:的)?(?:视频|作品|梗))$")
_TOPIC_ALIASES = {"大肥鱼": ("大肥鱼", "肥鱼"), "大白饭": ("大白饭", "白饭")}
_MEME_KNOWLEDGE = re.compile(r"(?:什么|啥)梗|梗(?:百科|指南|学堂|知识|解析|由来|来源|出处)|百科|网络人物志")
_MEME_EXPLAINER = re.compile(rf"{_MEME_KNOWLEDGE.pattern}|为什么|为啥|考据|起源|怎么(?:开始|来的)")
_MEME_EXPLANATION = re.compile(r"指的是|是指|是(?:啥|什么)|意思|用法|免费|额度|算力|考据|由来|起源|源于|比喻|指代|这个说法|这个梗|讲清楚")
_MEME_DERIVATIVE = re.compile(r"合集|混剪|纯享|回放|试玩|插件|教程|攻略|创作赛")
_VIDEO_HOSTS = {"www.bilibili.com", "bilibili.com", "m.bilibili.com"}
_VIDEO_PART = re.compile(r"[1-9][0-9]{0,2}|1000")
_MARKET = re.compile(r"财经|基金|股市|股票|科技股|美股|港股|沪指|涨停|跌停|炒股|\bETF\b", re.I)
_PRIVATE_VALUE = re.compile(
    r"[@＠<>]|https?[:：]|www\.|(?:[A-Za-z0-9-]+\.)+(?:com|net|cn|org|io)\b"
    r"|(?:\d[\s()+.-]*){5,}|QQ|微信|验证码|密钥|密码|口令|住址|手机号|邮箱|身份证"
    r"|\b(?:secret|token|password|api[\s_-]*key|sessdata|bearer|sk[-_a-z0-9]+)\b",
    re.I,
)
_REPLY_PREFIX = re.compile(r"^回复\s*[@＠][^\s@＠]{1,40}\s*[:：]\s*")
_INLINE_MENTION = re.compile(r"(?:^|\s+)[@＠][^\s@＠]{1,40}(?=\s|$)")


@dataclass(frozen=True, slots=True)
class BiliCommentReply:
    bvid: str
    aid: int
    root: int
    target: int
    incoming: int
    account: int
    received_at: int
    title: str = field(repr=False)
    first_comment: str = field(repr=False)
    previous_comment: str = field(repr=False)
    message: str = field(repr=False)


class ConnectorError(RuntimeError):
    """A connector could not complete the action."""


class DeliveryUncertain(ConnectorError):
    """A write might have been delivered. The caller must avoid retries."""


class BilibiliError(ConnectorError):
    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class _LocalSocket(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _account(value: object) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        value = int(value)
    return value if type(value) is int and 0 < value < 2**63 else None


class QQText(str):
    """Preserve the event envelope for commands that change a public profile."""

    def __new__(cls, body: str, message_id: str, sent_at: int, standalone: bool):
        text = super().__new__(cls, body)
        text.message_id = message_id
        text.sent_at = sent_at
        text.standalone = standalone
        return text


class QQClient:
    """A forward OneBot v11 WebSocket, restricted to a stated pair of QQ accounts."""

    def __init__(self, url: str, token: str, bot_id: int | str, peer_id: int | str) -> None:
        try:
            parsed = parse_uri(url)
            loopback = ip_address(parsed.host).is_loopback
        except (ValueError, WebSocketException):
            loopback = False
        if not loopback or "?" in url or "#" in url or parsed.username is not None:
            raise ValueError("QQ WebSocket requires a numeric loopback address and no URL credentials or query.")
        if not isinstance(token, str) or not token or not all(33 <= ord(char) <= 126 for char in token):
            raise ValueError("QQ WebSocket requires a valid access token.")
        self.bot_id, self.peer_id = _account(bot_id), _account(peer_id)
        if self.bot_id is None or self.peer_id is None or self.bot_id == self.peer_id:
            raise ValueError("Set distinct numeric QQ bot and private recipient IDs.")
        self._url = url
        self._token = token
        self._socket = None
        self._receiver = None
        self._pending: dict[str, asyncio.Future] = {}
        self._ready = asyncio.Event()
        self._retry = asyncio.Event()
        self.check_online = False
        self._dispatcher: asyncio.Task | None = None
        self._events: asyncio.Queue[str] = asyncio.Queue(maxsize=_QQ_QUEUE)
        self._recent_ids: deque[str] = deque(maxlen=256)

    @property
    def connected(self) -> bool:
        return bool(self._ready.is_set() and self._receiver and not self._receiver.done())

    def retry_now(self) -> None:
        """Interrupt a sleeping reconnect without creating another receiver or dispatcher."""
        if not self.connected:
            self._retry.set()

    async def run(self, on_message: Callable[[str], Awaitable[None]]) -> None:
        if self._dispatcher is not None:
            raise ConnectorError("The QQ connector is already running.")
        # Keep a single ordered inbox alive while individual OneBot sockets come and go.
        self._dispatcher = asyncio.create_task(self._dispatch(on_message))
        delay = 1
        try:
            while True:
                try:
                    async with _LocalSocket(
                        self._url, additional_headers={"Authorization": "Bearer " + self._token},
                        proxy=None, logger=_WIRE_LOGGER, open_timeout=5, close_timeout=2,
                        ping_interval=20, ping_timeout=12, max_size=256 * 1024,
                    ) as socket:
                        self._socket = socket
                        before_login = []
                        self._receiver = asyncio.create_task(self._listen(before_login))
                        try:
                            await self._verify_login()
                            for key, text in before_login:
                                self._enqueue(key, text)
                            before_login.clear()
                            if not self._receiver.done():
                                self._retry.clear()
                                self._ready.set()
                            delay = 1
                            while not self._receiver.done():
                                done, _ = await asyncio.wait({self._receiver}, timeout=_QQ_LOGIN_CHECK_SECONDS)
                                if not done:
                                    await self._verify_login()
                        finally:
                            self._ready.clear()
                            self._receiver.cancel()
                            with suppress(asyncio.CancelledError):
                                await self._receiver
                            self._receiver = None
                            self._socket = None
                except (ConnectorError, OSError, TimeoutError, WebSocketException) as exc:
                    logger.debug("QQ reconnecting after %s.", type(exc).__name__)
                try:
                    await asyncio.wait_for(self._retry.wait(), timeout=delay)
                except TimeoutError:
                    pass
                self._retry.clear()
                delay = min(delay * 2, 30)
        finally:
            self._dispatcher.cancel()
            with suppress(asyncio.CancelledError):
                await self._dispatcher
            self._dispatcher = None

    async def _verify_login(self) -> dict:
        identity = await self._action("get_login_info", {})
        if not isinstance(identity, dict) or _account(identity.get("user_id")) != self.bot_id:
            raise ConnectorError("OneBot is logged in as a different QQ account.")
        if self.check_online:
            # NapCat can still return the previous identity after the QQ session is lost.
            status = await self._action("get_status", {})
            if not isinstance(status, dict) or status.get("online") is not True:
                raise ConnectorError("QQ is not online.")
        return identity

    async def _dispatch(self, on_message: Callable[[str], Awaitable[None]]) -> None:
        while True:
            text = await self._events.get()
            try:
                while not self.connected:
                    await self._ready.wait()
                await on_message(text)
            except Exception:
                logger.warning("Unable to handle a QQ private message.")
            finally:
                self._events.task_done()

    def _enqueue(self, key: str, text: str) -> None:
        if key in self._recent_ids:
            return
        if self._events.full():
            logger.warning("QQ private message queue reached capacity.")
            return
        self._events.put_nowait(text)
        self._recent_ids.append(key)

    async def _listen(self, before_login: list[tuple[str, str]]) -> None:
        try:
            async for frame in self._socket:
                try:
                    packet = json.loads(frame)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(packet, dict):
                    continue
                echo = packet.get("echo")
                if isinstance(echo, str) and (pending := self._pending.get(echo)) is not None:
                    if not pending.done():
                        pending.set_result(packet)
                    continue
                if packet.get("post_type") == "meta_event":
                    identity = _account(packet.get("self_id"))
                    status = packet.get("status")
                    if identity and identity != self.bot_id:
                        break
                    if isinstance(status, dict) and status.get("online") is False:
                        break
                    continue
                message = self._private_text(packet)
                if message:
                    key = str(packet["message_id"])
                    if self._ready.is_set():
                        self._enqueue(key, message)
                    elif len(before_login) < _QQ_QUEUE:
                        # Discard these frames if the login belongs to another account.
                        before_login.append((key, message))
        except (OSError, WebSocketException):
            pass
        finally:
            self._ready.clear()
            for pending in self._pending.values():
                if not pending.done():
                    pending.set_exception(ConnectorError("QQ connection closed."))

    def _private_text(self, packet: dict) -> str:
        if (packet.get("post_type"), packet.get("message_type"), packet.get("sub_type")) != (
            "message", "private", "friend"
        ) or _account(packet.get("self_id")) != self.bot_id or _account(packet.get("user_id")) != self.peer_id:
            return ""
        segments = packet.get("message")
        if isinstance(segments, str) and "[CQ:" not in segments:
            parts = [unescape(segments)]
        elif isinstance(segments, list):
            parts = [
                segment["data"]["text"] for segment in segments
                if isinstance(segment, dict) and segment.get("type") == "text"
                and isinstance(segment.get("data"), dict) and isinstance(segment["data"].get("text"), str)
            ]
        else:
            return ""
        joined = "".join(parts).strip()
        message_id = packet.get("message_id")
        if not joined or type(message_id) not in (str, int) or len(str(message_id)) > 32:
            return ""
        standalone = (isinstance(segments, str) or len(parts) == len(segments)) and len(joined) <= 180
        # NapCat normally sends seconds and can fall back to JavaScript milliseconds.
        raw_time = str(packet.get("time"))
        sent_at = int(raw_time[:10]) if re.fullmatch(r"[0-9]{10}(?:[0-9]{3})?", raw_time) else 0
        return QQText(joined[:4000], str(message_id), sent_at, standalone)

    async def _action(self, action: str, params: dict, *, write: bool = False):
        # Generated while offline: wait for a verified socket only before the first write.
        # Once send() starts, even an interrupted acknowledgement must never be replayed.
        if write and asyncio.current_task() is self._dispatcher:
            while not self.connected:
                await self._ready.wait()
        if self._socket is None or (write and not self.connected):
            raise ConnectorError("QQ is not connected.")
        echo = uuid4().hex
        pending = asyncio.get_running_loop().create_future()
        self._pending[echo] = pending
        unclear = DeliveryUncertain if write else ConnectorError
        try:
            async with asyncio.timeout(30 if action in {"upload_private_file", "set_qq_avatar"} else 10):
                await self._socket.send(json.dumps({"action": action, "params": params, "echo": echo}, ensure_ascii=False))
                response = await pending
        except (ConnectorError, OSError, TimeoutError, WebSocketException):
            raise unclear("No definitive OneBot response.") from None
        finally:
            self._pending.pop(echo, None)
            if pending.done() and not pending.cancelled():
                pending.exception()
            else:
                pending.cancel()
        if response.get("status") == "failed" and type(response.get("retcode")) is int:
            raise ConnectorError(f"OneBot rejected {action}.")
        if response.get("status") != "ok" or type(response.get("retcode")) is not int or response["retcode"] != 0:
            raise unclear("OneBot returned an unrecognized response.")
        return response.get("data")

    async def _change_profile(self, action: str, params: dict) -> None:
        result = await self._action(action, params, write=True)
        if result is False or (type(result) is int and result != 0):
            raise ConnectorError("QQ rejected the profile change.")
        if isinstance(result, dict):
            for key in ("result", "code", "retcode"):
                if key in result and result[key] not in (0, "0"):
                    raise ConnectorError("QQ rejected the profile change.")
            if result.get("success") is False or result.get("status") == "failed":
                raise ConnectorError("QQ rejected the profile change.")

    async def set_avatar(self, image: bytes) -> str:
        dimensions = (512).to_bytes(4, "big") * 2
        if (not isinstance(image, bytes) or not 32 <= len(image) <= 2 * 1024 * 1024
                or not image.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + dimensions)):
            raise ValueError("Expected a local 512px avatar.")
        await self._verify_login()
        await self._change_profile("set_qq_avatar", {"file": "base64://" + b64encode(image).decode("ascii")})
        return "QQ 已接收新头像，聊天列表里的图片可能要等缓存刷新。"

    async def set_nickname(self, name: str) -> str:
        if not isinstance(name, str) or not name.strip() or len(name) > 24:
            raise ValueError("Invalid nickname.")
        if (await self._verify_login()).get("nickname") == name:
            return f"我的 QQ 昵称已经是「{name}」啦。"
        await self._change_profile("set_qq_profile", {"nickname": name})
        try:
            if (await self._verify_login()).get("nickname") == name:
                return f"改好啦，我的 QQ 昵称现在是「{name}」。"
        except ConnectorError:
            pass
        return f"QQ 收到了改名申请「{name}」，我还没查到更新后的昵称。"

    async def send(self, text: str) -> None:
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("QQ text must be between 1 and 4000 characters.")
        await self._send_private([{"type": "text", "data": {"text": text}}])

    async def send_sticker(self, sticker: bytes, *, text: str = "") -> None:
        dimensions = STICKER_SIZE.to_bytes(4, "big") * 2
        if (not isinstance(sticker, bytes) or not 32 <= len(sticker) <= STICKER_LIMIT
                or not sticker.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + dimensions)):
            raise ValueError("QQ stickers must be a bounded PNG image.")
        if not isinstance(text, str) or len(text) > 4000:
            raise ValueError("QQ text cannot exceed 4000 characters.")
        segments = [{"type": "text", "data": {"text": text}}] if text.strip() else []
        segments.append({"type": "image", "data": {"file": "base64://" + b64encode(sticker).decode("ascii")}})
        await self._send_private(segments)

    async def _send_private(self, segments: list[dict]) -> None:
        result = await self._action(
            "send_private_msg",
            {"user_id": self.peer_id, "message": segments},
            write=True,
        )
        if not isinstance(result, dict) or type(result.get("message_id")) is not int:
            raise DeliveryUncertain("OneBot did not confirm the QQ message ID.")

    async def send_file(self, path: str | Path) -> None:
        target = Path(path).resolve(strict=True)
        if (target.suffix.lower() not in {".csv", ".xlsx"} or not target.is_file()
                or target.stat().st_size > 5 * 1024 * 1024):
            raise ValueError("Only a local CSV or XLSX report of at most 5 MiB can be sent.")
        await self._action(
            "upload_private_file", {"user_id": self.peer_id, "file": str(target), "name": target.name}, write=True,
        )


def _checked_cookies(value: object) -> dict[str, str]:
    if not isinstance(value, dict) or not _COOKIE_NAMES <= value.keys() <= (_COOKIE_NAMES | _OPTIONAL_COOKIES):
        raise BilibiliError("Bilibili QR login is required.")
    if _account(value["DedeUserID"]) is None or any(
        not isinstance(item, str) or not 0 < len(item) <= 2048
        or not re.fullmatch(r"[\x21-\x3a\x3c-\x7e]+", item) for item in value.values()
    ):
        raise BilibiliError("The Bilibili session is invalid.")
    return value


def _save_session(path: Path, cookies: dict[str, str]) -> None:
    raw = json.dumps(_checked_cookies(cookies)).encode()
    if os.name == "nt":
        import win32crypt

        raw = win32crypt.CryptProtectData(raw, "Virtual Assistant Bilibili", None, None, None, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _load_session(path: Path) -> dict[str, str]:
    raw = path.read_bytes()
    if len(raw) > 24 * 1024:
        raise BilibiliError("The Bilibili session is invalid.")
    if os.name == "nt":
        import win32crypt

        try:
            _, raw = win32crypt.CryptUnprotectData(raw, None, None, None, 1)
        except OSError:
            raise BilibiliError("The Bilibili session belongs to a different Windows login.") from None
    try:
        return _checked_cookies(json.loads(raw))
    except (ValueError, RecursionError):
        raise BilibiliError("The Bilibili session is invalid.") from None


def _http(
    origin: str,
    path: str,
    *,
    params: dict | None = None,
    form: dict | bytes | None = None,
    headers: dict | None = None,
    opener=None,
) -> dict:
    profile_paths = _PROFILE_READS if form is None else _PROFILE_WRITES
    if not ((origin == _API and (path in _PUBLIC_PATHS or path in profile_paths))
            or (origin == _PASSPORT and path in {_QR_GENERATE, _QR_POLL})):
        raise ValueError("Unconfigured Bilibili endpoint.")
    if isinstance(form, bytes) and path != "/x/member/web/face/update":
        raise ValueError("Unexpected binary request body.")
    query = "?" + urlencode(params) if params else ""
    body = urlencode(form).encode() if isinstance(form, dict) else form
    request = Request(
        origin + path + query, data=body,
        headers={
            "Referer": _PUBLIC_BASE + "/", "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            **(headers or {}),
        },
    )
    try:
        with (opener or build_opener(_NoRedirect())).open(request, timeout=12) as response:
            payload = json.loads(response.read(2 * 1024 * 1024))
    except HTTPError as exc:
        if form is not None and 500 <= exc.code < 600:
            raise DeliveryUncertain("Bilibili did not confirm the submission.") from None
        raise BilibiliError(f"Bilibili HTTP request was rejected ({exc.code}).", exc.code) from None
    except (URLError, OSError, IncompleteRead, ValueError, RecursionError):
        if form is not None:
            raise DeliveryUncertain("Bilibili did not confirm the submission.") from None
        raise BilibiliError("Bilibili could not return a valid response.") from None
    if not isinstance(payload, dict) or type(payload.get("code")) is not int:
        if form is not None:
            raise DeliveryUncertain("Bilibili did not confirm the submission.")
        raise BilibiliError("Bilibili could not return a valid response.")
    return payload


def _bili_data(payload: dict, *, extra_codes: tuple[int, ...] = ()) -> dict:
    code = payload["code"]
    if code != 0 and code not in extra_codes:
        raise BilibiliError(f"Bilibili rejected the action ({code}).", code)
    info = payload.get("data")
    if not isinstance(info, dict):
        raise BilibiliError("Bilibili response was missing action data.")
    return info


def _cookie_header(cookies: dict[str, str]) -> dict:
    return {"Cookie": "; ".join(f"{name}={value}" for name, value in cookies.items())} if cookies else {}


def _verified_login(cookies: dict[str, str]) -> dict:
    data = _bili_data(_http(_API, _NAV, headers=_cookie_header(cookies)))
    if data.get("isLogin") is not True or _account(data.get("mid")) != _account(cookies["DedeUserID"]):
        raise BilibiliError("The Bilibili session has expired or its account changed.")
    return data


def bilibili_login(session_path: str | Path, *, show=None, exclude=None, identity_ok=None) -> int:
    """Open a local QR image and write session data once the official app confirms."""
    import qrcode

    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar), _NoRedirect())
    data = _bili_data(_http(_PASSPORT, _QR_GENERATE, params={"source": "main-fe-header"}, opener=opener))
    address, key = data.get("url"), data.get("qrcode_key")
    if not isinstance(address, str) or not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", key):
        raise BilibiliError("Bilibili did not return a login QR code.")
    parsed = urlsplit(address)
    if (parsed.scheme, parsed.netloc, parsed.path) != (
        "https", "account.bilibili.com", "/h5/account-h5/auth/scan-web"
    ):
        raise BilibiliError("Bilibili returned an unexpected QR address.")
    with tempfile.TemporaryDirectory(prefix="virtual-assistant-bilibili-") as temporary:
        if show is not None:
            show(address)
        else:
            picture = Path(temporary) / "bilibili-login.png"
            qrcode.make(address).save(picture)
            webbrowser.open(picture.as_uri())
            print(f"请用哔哩哔哩 App 扫码并确认。二维码图片位于 {picture}", flush=True)
        deadline = time.monotonic() + 175
        while time.monotonic() < deadline:
            time.sleep(2.5)
            data = _bili_data(_http(
                _PASSPORT, _QR_POLL, params={"qrcode_key": key, "source": "main-fe-header"}, opener=opener,
            ))
            code = data.get("code")
            if code in {86101, 86090}:
                continue
            if code != 0:
                raise BilibiliError("二维码已失效，请重新运行扫码登录。", code)
            cookies = _checked_cookies({
                entry.name: entry.value for entry in jar
                if entry.name in (_COOKIE_NAMES | _OPTIONAL_COOKIES) and entry.value
            })
            identity = _verified_login(cookies)
            if exclude and _account(identity["mid"]) == _account(exclude):
                raise BilibiliError("请使用助手的 B 站账号扫码，不能用被提及的个人账号。")
            if identity_ok is not None and not identity_ok(identity["mid"]):
                raise BilibiliError("本次扫码与原助手的 B 站账号不一致，未保存。")
            _save_session(Path(session_path), cookies)
            return _account(identity["mid"])
    raise BilibiliError("二维码已超时，请重新运行扫码登录。")


def _signed(nav: dict, params: dict) -> dict:
    keys = nav.get("wbi_img")
    if not isinstance(keys, dict):
        raise BilibiliError("Bilibili did not provide web signing parameters.")
    values = []
    for field in ("img_url", "sub_url"):
        value = keys.get(field, "")
        if not isinstance(value, str) or not (match := re.fullmatch(r"https?://[^/]+/(?:[^/]+/)*([a-fA-F0-9]{32})\.[a-zA-Z]+", value)):
            raise BilibiliError("Bilibili web signing parameters were invalid.")
        values.append(match.group(1))
    raw_key = "".join(values)
    mixin = "".join(raw_key[index] for index in _MIXIN_ORDER[:32])
    values = {key: re.sub(r"[!'()*]", "", str(value)) for key, value in params.items()}
    values["wts"] = str(int(time.time()))
    sorted_values = dict(sorted(values.items()))
    sorted_values["w_rid"] = md5((urlencode(sorted_values) + mixin).encode(), usedforsecurity=False).hexdigest()
    return sorted_values


def _clean(text: object, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    text = re.sub(r"<[^>]+>", "", unescape(text[:12_000]))
    return " ".join(text.split())[:limit]


def _reply_text(value: object, limit: int) -> str:
    text = _INLINE_MENTION.sub(" ", _REPLY_PREFIX.sub("", _clean(value, 800))).strip()
    if not text or _PRIVATE_VALUE.search(normalize("NFKC", text)):
        return ""
    return safe_public_line(text[:limit], limit)


def _description_excerpt(description: object) -> str:
    if not isinstance(description, str):
        return ""
    lines = re.split(r"[\r\n]+|(?<=[。！？!?；])", description[:2500])
    public = (safe_public_line(_clean(line, 500), 500) for line in lines)
    return " ".join(line for line in public if line)[:500]


def _public_video(bvid: str, metadata: dict, part: int = 1) -> dict | None:
    title = _clean(metadata.get("title"), 160)
    if metadata.get("bvid") != bvid or not title:
        return None
    pages = metadata.get("pages")
    cid = _account(metadata.get("cid")) if part == 1 else None
    duration = _account(metadata.get("duration")) if part == 1 and not pages else None
    if isinstance(pages, list) and pages:
        selected = next((page for page in pages if isinstance(page, dict) and _account(page.get("page")) == part), None)
        if selected is None:
            return None
        cid = _account(selected.get("cid")) or cid
        duration = _account(selected.get("duration"))
        if duration is None and part == 1 and len(pages) == 1:
            duration = _account(metadata.get("duration"))
    if part > 1 and cid is None:
        return None
    url = f"{_PUBLIC_BASE}/video/{bvid}"
    if part > 1:
        url += f"?p={part}"
    video = {"id": bvid, "title": title, "url": url, "summary": _description_excerpt(metadata.get("desc")),
             "kind": "video", "part": part}
    if cid is not None:
        video["cid"] = cid
    if duration is not None and duration <= 86400:
        video["duration_seconds"] = duration
    return video


def _subtitle_excerpt(bvid: str, cid: int, headers: dict, *, research_topic: str = "") -> str:
    nav = _bili_data(_http(_API, _NAV, headers=headers), extra_codes=(-101,))
    player = _bili_data(_http(
        _API, _PLAYER, params=_signed(nav, {"bvid": bvid, "cid": cid}), headers=headers,
    ))
    subtitles = player.get("subtitle")
    tracks = subtitles.get("subtitles", []) if isinstance(subtitles, dict) else []
    if not isinstance(tracks, list):
        return ""
    for track in tracks[:4]:
        address = track.get("subtitle_url") if isinstance(track, dict) else None
        if not isinstance(address, str):
            continue
        if address.startswith("//"):
            address = "https:" + address
        try:
            parsed = urlsplit(address)
            if parsed.scheme != "https" or parsed.netloc not in _SUBTITLE_HOSTS:
                continue
            request = Request(address, headers={"Referer": _PUBLIC_BASE + "/", "User-Agent": "Mozilla/5.0"})
            with build_opener(_NoRedirect()).open(request, timeout=8) as response:
                body = response.read(256 * 1024 + 1)
            if len(body) > 256 * 1024:
                continue
            data = json.loads(body)
        except (OSError, IncompleteRead, ValueError, RecursionError):
            continue
        caption_entries = data.get("body") if isinstance(data, dict) else None
        if isinstance(caption_entries, list):
            if research_topic:
                excerpt = _research_caption_excerpt(caption_entries, _topic_terms(research_topic))
                if excerpt:
                    return excerpt
            lines = (safe_public_line(_clean(entry.get("content"), 100), 100) for entry in caption_entries[:10]
                     if isinstance(entry, dict))
            excerpt = " ".join(line for line in lines if line)
            if excerpt:
                return excerpt[:350]
    return ""


def _research_caption_excerpt(entries: list, terms: tuple[str, ...]) -> str:
    lines = [(entry.get("from"), safe_public_line(_clean(entry.get("content"), 70), 70))
             for entry in entries[:6000] if isinstance(entry, dict)]
    lines = [(seconds, text) for seconds, text in lines if text]
    if not lines or not terms:
        return ""
    scores = []
    for index, (_, text) in enumerate(lines):
        matched = [_topic_title_rank(text, (term,))[0] for term in terms]
        if any(matched):
            nearby = " ".join(line for _, line in lines[max(0, index - 1):index + 2])
            scores.append(((matched[-1], bool(_MEME_EXPLANATION.search(nearby)), sum(matched)), index))
    scores.sort(key=lambda pair: pair[0], reverse=True)
    centers = []
    for _, index in scores:
        if all(abs(index - center) > 2 for center in centers):
            centers.append(index)
        if len(centers) == 3:
            break
    indices = {0, len(lines) // 4}
    for center in centers:
        indices.update(range(max(0, center - 1), min(len(lines), center + 2)))
    excerpts = []
    for index in sorted(indices):
        seconds, text = lines[index]
        if type(seconds) in (int, float) and 0 <= seconds <= 86400:
            minutes, seconds = divmod(int(seconds), 60)
            text = f"[{minutes:02d}:{seconds:02d}] {text}"
        excerpts.append(text)
    return " ".join(excerpts)[:850]


def _topic_terms(topic: str) -> tuple[str, ...]:
    core = _TOPIC_SUFFIX.sub("", topic).strip()
    return tuple(term for term in _TOPIC_JOINER.split(core) if term)


def _topic_search_keywords(topic: str) -> tuple[str, ...]:
    if topic in _SEARCH_TOPICS:
        return (random.choice(_SEARCH_TOPICS[topic]),)
    terms = _topic_terms(topic)
    if not terms:
        return ()
    literal = " ".join(terms)
    if len(terms) < 2 or not any(term in _TOPIC_ALIASES for term in terms):
        return (literal,)
    shorter_terms = [_TOPIC_ALIASES.get(term, (term,))[-1] for term in terms[:-1]]
    alternate = " ".join(shorter_terms + [terms[-1]])
    # A focused search can surface a different part of the catalog. Every candidate must still match every term.
    return tuple(dict.fromkeys((literal, alternate, terms[-1])))


def _topic_title_rank(title: object, terms: tuple[str, ...]) -> tuple[int, int]:
    title = normalize("NFKC", _clean(title, 200)).casefold()
    aliases_present = sum(any(alias.casefold() in title for alias in _TOPIC_ALIASES.get(term, (term,)))
                          for term in terms)
    full_names_present = sum(term.casefold() in title for term in terms)
    return aliases_present, full_names_present


def _search_videos(keywords: tuple[str, ...], headers: dict, *, partial: bool = False,
                   page: int = 1, limit: int = 12) -> list:
    nav = _bili_data(_http(_API, _NAV, headers=headers), extra_codes=(-101,))
    results = []
    last_failure = None
    for keyword in keywords:
        try:
            body = _bili_data(_http(
                _API, _SEARCH, headers=headers,
                params=_signed(nav, {"search_type": "video", "keyword": keyword, "page": page}),
            ))
        except BilibiliError as exc:
            if not partial or exc.code in _COMMENT_BLOCKED:
                raise
            last_failure = exc
            continue
        items = body.get("result")
        results.append(items[:limit] if isinstance(items, list) else [])
    if not results and last_failure is not None:
        raise last_failure
    return [item for group in zip_longest(*results) for item in group if item is not None]


def _meme_keywords(terms: tuple[str, ...]) -> tuple[str, ...]:
    literal = " ".join(terms)
    synonyms = " ".join(_TOPIC_ALIASES.get(term, (term,))[-1] for term in terms[1:])
    plain = f"{terms[0]} {synonyms}".strip()
    focus = _TOPIC_ALIASES.get(terms[-1], (terms[-1],))[-1]
    return tuple(dict.fromkeys((f"{plain} 什么梗", f"{literal} 梗 由来", f"{focus} 什么梗", plain, terms[-1])))


def _meme_result_rank(video: dict, terms: tuple[str, ...]) -> tuple:
    title = video["title"]
    if video["source_kind"] == "explainer":
        summary = video["summary"]
        return (bool(_MEME_EXPLANATION.search(summary)), bool(_MEME_KNOWLEDGE.search(title)),
                min(200, len(summary)), _topic_title_rank(title, terms))
    return not _MEME_DERIVATIVE.search(title), _topic_title_rank(title, terms), bool(video["summary"])


def _topic_matches(item: dict, topic: str, metadata: dict) -> bool:
    category = ""
    for key, id_key in (("tname_v2", "tid_v2"), ("tname", "tid")):
        if isinstance(metadata.get(key), str) and metadata[key]:
            category = _clean(metadata[key], 50)
            break
        if _account(metadata.get(id_key)) == _account(item.get("typeid")) and _account(item.get("typeid")):
            category = _clean(item.get("typename"), 50)
    text = normalize("NFKC", " ".join((_clean(metadata.get("title"), 200), _clean(metadata.get("desc"), 300), category)))
    if topic == "科技" and _MARKET.search(text):
        return False
    if topic in _TOPIC_SIGNAL:
        return bool(_TOPIC_SIGNAL[topic].search(text))
    terms = _topic_terms(topic)
    folded = text.casefold()
    return bool(terms) and all(any(alias.casefold() in folded for alias in _TOPIC_ALIASES.get(term, (term,)))
                               for term in terms)


class BiliClient:
    """Read verified videos and handle public comments for the configured account pair."""

    def __init__(self, session_path: str | Path, mention_uid: int | str | None = None) -> None:
        self.session_path = Path(session_path)
        self.mention_uid = _account(mention_uid)
        if mention_uid not in (None, "") and self.mention_uid is None:
            raise ValueError("The Bilibili mention recipient must be a numeric UID.")

    def _cookies(self) -> dict:
        try:
            return _load_session(self.session_path)
        except FileNotFoundError:
            return {}

    def comment_author_view(self, bvid: str, aid: int, rpid: int, recipient: int | None) -> bool | None:
        from .comment_checks import _author_confirmation
        return _author_confirmation(bvid, aid, rpid, recipient, self._cookies())

    def comment_video(self, bvid: str) -> dict:
        """Resolve only the public video identifiers. Never return the session or request headers."""
        if not isinstance(bvid, str) or not _BV.fullmatch(bvid):
            raise ValueError("Invalid video ID.")
        video = _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}, headers=_cookie_header(self._cookies())))
        return {key: video.get(key) for key in ("bvid", "aid", "title")}

    def describe(self, url: str, *, research_topic: str = "") -> dict | None:
        """Return public metadata and any accessible caption excerpt for a video URL."""
        target = url.strip() if isinstance(url, str) else ""
        if _BV.fullmatch(target):
            bvid, part = target, 1
        else:
            try:
                parsed = urlsplit(target)
                parts = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=64).get("p", ["1"])
            except ValueError:
                return None
            if (parsed.scheme != "https" or parsed.netloc not in _VIDEO_HOSTS
                    or not (match := re.fullmatch(r"/video/(BV[A-Za-z0-9]{10})/?", parsed.path))
                    or len(parts) != 1 or not _VIDEO_PART.fullmatch(parts[0])):
                return None
            bvid, part = match.group(1), int(parts[0])
        headers = _cookie_header(self._cookies())
        data = _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}, headers=headers))
        video = _public_video(bvid, data, part)
        if video is None:
            return None
        if cid := video.get("cid"):
            try:
                if research_topic:
                    excerpt = _subtitle_excerpt(bvid, cid, headers, research_topic=research_topic)
                else:
                    excerpt = _subtitle_excerpt(bvid, cid, headers)
            except (OSError, ValueError, RecursionError, BilibiliError):
                excerpt = ""
            if excerpt:
                video["caption_excerpt"] = excerpt
                video["subtitle_excerpt"] = excerpt
        return video

    def discover(self, topics: tuple[str, ...]) -> list[dict]:
        # Direct user searches can intentionally revisit a previously shared video.
        return self.discover_unseen(topics, frozenset())

    def discover_unseen(self, topics: tuple[str, ...], excluded: frozenset[str]) -> list[dict]:
        """Skip prior discoveries before spending the four places in the shortlist."""
        cookies = self._cookies()
        headers = _cookie_header(cookies)
        choices = [normalize("NFKC", value).strip() for value in topics if isinstance(value, str)]
        choices = [value for value in choices if re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9+、· -]{1,35}", value)
                   and not _PRIVATE_VALUE.search(value)]
        if topics and not choices:
            return []
        keywords = ()
        limit = 20 if excluded else 12
        topic = random.choice(choices) if choices else ""
        if topic:
            keywords = _topic_search_keywords(topic)
            if not keywords:
                return []
            candidates = _search_videos(keywords, headers, limit=limit)
        elif cookies:
            nav = _verified_login(cookies)
            body = _bili_data(_http(_API, _FEED, headers=headers, params=_signed(
                nav, {"fresh_type": 3, "ps": limit, "fresh_idx": 1},
            )))
            candidates = body.get("item")
        else:
            body = _bili_data(_http(_API, _POPULAR, headers=headers, params={"pn": 1, "ps": limit}))
            candidates = body.get("list")
        if not isinstance(candidates, list):
            return []
        multi_query = len(keywords) > 1
        if multi_query:
            terms = _topic_terms(topic)
            candidates = [item for item in candidates if isinstance(item, dict)]
            candidates.sort(key=lambda item: _topic_title_rank(item.get("title"), terms), reverse=True)
        seen = set()
        result = []

        def collect(batch: list) -> bool:
            skipped = False
            for item in (batch if multi_query else batch[:limit]):
                bvid = item.get("bvid") if isinstance(item, dict) else None
                if not isinstance(bvid, str) or not _BV.fullmatch(bvid) or bvid in seen:
                    continue
                if bvid in excluded:
                    skipped = True
                    continue
                if len(seen) >= 12:
                    break
                seen.add(bvid)
                try:
                    details = _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}, headers=headers))
                except BilibiliError as exc:
                    if exc.code in _COMMENT_BLOCKED:
                        raise
                    continue
                public_video = _public_video(bvid, details)
                if public_video and (not topic or _topic_matches(item, topic, details)):
                    result.append(public_video)
                if not multi_query and len(result) >= 4:
                    break
            return skipped

        skipped = collect(candidates)
        # Only one additional page, with the original keyword and the same
        # twelve-detail budget. Never retry an access rejection or switch topics.
        if skipped and not result and len(seen) < 12 and len(keywords) == 1:
            collect(_search_videos(keywords, headers, page=2, limit=limit))
        if multi_query:
            result.sort(key=lambda video: _topic_title_rank(video["title"], terms), reverse=True)
        return result[:4]

    def meme_sources(self, topic: str) -> list[dict]:
        """Find dedicated explainers and separate video examples for a named meme."""
        topic = normalize("NFKC", topic).strip() if isinstance(topic, str) else ""
        if not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9+、· -]{2,35}", topic) or _PRIVATE_VALUE.search(topic):
            return []
        terms = _topic_terms(topic)
        if not terms:
            return []
        headers = _cookie_header(self._cookies())
        raw = _search_videos(_meme_keywords(terms), headers, partial=True)
        candidates = {}
        for item in raw:
            bvid = item.get("bvid") if isinstance(item, dict) else None
            if isinstance(bvid, str) and _BV.fullmatch(bvid):
                candidates.setdefault(bvid, item)
        explainers = []
        examples = []
        for bvid, item in candidates.items():
            title = _clean(item.get("title"), 160)
            target = explainers if _MEME_EXPLAINER.search(title) else examples
            target.append((bvid, item))
        examples.sort(key=lambda entry: (
            not _MEME_DERIVATIVE.search(_clean(entry[1].get("title"), 160)),
            _topic_title_rank(entry[1].get("title"), terms),
        ), reverse=True)
        checked = [entry for pair in zip_longest(explainers, examples) for entry in pair if entry is not None][:16]
        verified_explainers = []
        verified_examples = []
        for bvid, item in checked:
            try:
                details = _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}, headers=headers))
            except BilibiliError as exc:
                if exc.code in _COMMENT_BLOCKED:
                    raise
                continue
            video = _public_video(bvid, details)
            if not video or not _topic_matches(item, topic, details):
                continue
            if (_MEME_EXPLAINER.search(video["title"])
                    and (len(video["summary"]) >= 28 or video.get("duration_seconds", 0) >= 35)):
                video["source_kind"] = "explainer"
                verified_explainers.append(video)
            else:
                video["source_kind"] = "example"
                verified_examples.append(video)
        verified_explainers.sort(key=lambda video: _meme_result_rank(video, terms), reverse=True)
        citations = {title for video in verified_explainers[:3] for title in re.findall(r"《([^》]{2,120})》", video["summary"])}
        verified_examples.sort(key=lambda video: (video["title"] in citations, _meme_result_rank(video, terms)), reverse=True)
        return verified_explainers[:3] + verified_examples[:max(2, 5 - len(verified_explainers))]

    def paired_replies(self, owned: dict[int, tuple[str, int]], *, since: int) -> list[BiliCommentReply]:
        """Read recent replies to known comments by the configured Bilibili peer."""
        if not owned or self.mention_uid is None or not (cookies := self._cookies()):
            return []
        account = _account(cookies["DedeUserID"])
        if account is None or account == self.mention_uid:
            return []
        headers = _cookie_header(cookies)
        params = {"platform": "web", "mobi_app": "web"}
        cursor_seen = None
        found = {}
        for _ in range(3):
            data = _bili_data(_http(_API, _REPLY_NOTICES, params=params, headers=headers))
            notices = data.get("items")
            if not isinstance(notices, list):
                break
            for notice in notices:
                if not isinstance(notice, dict):
                    continue
                author, item = notice.get("user"), notice.get("item")
                when = _account(notice.get("reply_time"))
                if (when is None or when < since or not isinstance(author, dict)
                        or _account(author.get("mid")) != self.mention_uid or not isinstance(item, dict)
                        or item.get("type") != "reply" or item.get("business_id") != 1
                        or item.get("hide_reply_button")):
                    continue
                incoming = _account(item.get("source_id"))
                target = _account(item.get("target_id"))
                root = _account(item.get("root_id"))
                aid = _account(item.get("subject_id"))
                match = owned.get(target)
                if not incoming or not root or not aid or not match or match[1] != root or incoming == target:
                    continue
                bvid = match[0]
                if not _BV.fullmatch(bvid) or not (message := _reply_text(item.get("source_content"), 200)):
                    continue
                first = _reply_text(item.get("root_reply_content"), 125)
                previous = _reply_text(item.get("target_reply_content"), 125)
                found[incoming] = BiliCommentReply(
                    bvid, aid, root, target, incoming, account, when,
                    _reply_text(item.get("title"), 120), first, previous or first, message,
                )
            cursor = data.get("cursor")
            if not isinstance(cursor, dict) or cursor.get("is_end") is not False:
                break
            next_id, next_time = _account(cursor.get("id")), _account(cursor.get("time"))
            if not next_id or not next_time or next_time < since or (next_id, next_time) == cursor_seen:
                break
            cursor_seen = next_id, next_time
            params = {**params, "id": next_id, "reply_time": next_time}
        return sorted(found.values(), key=lambda reply: (reply.received_at, reply.incoming))

    @staticmethod
    def _validate_comment(text: str) -> str:
        if not isinstance(text, str) or not 2 < len(text.strip()) <= 240 or _PRIVATE_VALUE.search(normalize("NFKC", text)):
            raise ValueError("The comment must be short public text without recipient or credential details.")
        if any(ord(char) < 32 or ord(char) == 127 for char in text):
            raise ValueError("The comment contains unsupported control characters.")
        return text.strip()

    def comment(self, item: dict, text: str, *, mention: bool = False) -> int:
        bvid = item.get("id")
        if not isinstance(bvid, str) or not _BV.fullmatch(bvid) or item.get("url") != f"{_PUBLIC_BASE}/video/{bvid}":
            raise ValueError("Bilibili comments require a verified canonical video.")
        text = self._validate_comment(text)
        cookies = self._cookies()
        if not cookies:
            raise BilibiliError("Bilibili QR login is required to comment.")
        identity = _verified_login(cookies)
        headers = _cookie_header(cookies)
        video = _bili_data(_http(_API, _VIDEO, params={"bvid": bvid}, headers=headers))
        aid = _account(video.get("aid"))
        if video.get("bvid") != bvid or aid is None:
            raise BilibiliError("Bilibili did not confirm the comment target.")
        body = {
            "oid": aid, "type": 1, "message": text, "plat": 1, "gaia_source": "main_web",
            "csrf": cookies["bili_jct"], "at_name_to_mid": "{}",
        }
        if mention:
            if self.mention_uid is None:
                raise BilibiliError("The Bilibili mention recipient has not been configured.")
            user = _bili_data(_http(_API, _CARD, params={"mid": self.mention_uid}, headers=headers)).get("card")
            if not isinstance(user, dict) or _account(user.get("mid")) != self.mention_uid:
                raise BilibiliError("Bilibili did not confirm the mention recipient.")
            nickname = user.get("name")
            if (not isinstance(nickname, str) or not re.fullmatch(r"[\w.\-·]{1,40}", nickname)
                    or any(char in nickname for char in "\r\n@＠")):
                raise BilibiliError("Bilibili returned an unsupported mention name.")
            body["message"] += f" @{nickname} "
            body["at_name_to_mid"] = json.dumps({nickname: self.mention_uid}, ensure_ascii=False)
        return self._post_comment(cookies, identity, bvid, body)

    def reply_comment(self, reply: BiliCommentReply, text: str) -> int:
        text = self._validate_comment(text)
        cookies = self._cookies()
        if not cookies or _account(cookies["DedeUserID"]) != reply.account:
            raise BilibiliError("The Bilibili reply belongs to a different login.")
        identity = _verified_login(cookies)
        headers = _cookie_header(cookies)
        video = _bili_data(_http(_API, _VIDEO, params={"bvid": reply.bvid}, headers=headers))
        if video.get("bvid") != reply.bvid or _account(video.get("aid")) != reply.aid:
            raise BilibiliError("Bilibili did not confirm the reply target.")
        body = {
            "oid": reply.aid, "type": 1, "message": text, "plat": 1, "gaia_source": "main_web",
            "csrf": cookies["bili_jct"], "at_name_to_mid": "{}", "root": reply.root, "parent": reply.incoming,
        }
        return self._post_comment(cookies, identity, reply.bvid, body, parent=reply.incoming)

    def _post_comment(self, cookies: dict, identity: dict, bvid: str, body: dict, *, parent: int | None = None) -> int:
        session_id = sha256(cookies["SESSDATA"].encode()).hexdigest()
        self._reserve_comment(cookies["DedeUserID"], session_id, bvid, parent=parent)
        try:
            result = _bili_data(_http(
                _API, _COMMENT, params=_signed(identity, {}), form=body,
                headers={
                    **_cookie_header(cookies), "Origin": _PUBLIC_BASE, "Referer": f"{_PUBLIC_BASE}/video/{bvid}",
                    "X-CSRF-Token": cookies["bili_jct"],
                },
            ))
        except BilibiliError as exc:
            if exc.code in _COMMENT_BLOCKED:
                self._pause_comments(session_id)
            raise
        if result.get("need_captcha"):
            self._pause_comments(session_id)
            raise BilibiliError("Bilibili requires account verification. Sign in again before commenting.")
        rpid = _account(result.get("rpid")) or _account(result.get("rpid_str"))
        if rpid is None:
            raise DeliveryUncertain("Bilibili did not confirm the posted comment ID.")
        return rpid

    def _reserve_comment(self, user_id: str, session_id: str, bvid: str, *, parent: int | None = None) -> None:
        with closing(sqlite3.connect(self.session_path.parent / "bilibili-actions.sqlite3")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS paused (session TEXT PRIMARY KEY)")
            if db.execute("SELECT 1 FROM paused WHERE session = ?", (session_id,)).fetchone():
                raise BilibiliError("Bilibili paused comments for this login. Sign in again to resume.")
            if parent is None:
                db.execute("CREATE TABLE IF NOT EXISTS comment_attempts (uid TEXT, bvid TEXT, PRIMARY KEY (uid, bvid))")
                reserved = db.execute("INSERT OR IGNORE INTO comment_attempts VALUES (?, ?)", (user_id, bvid))
            else:
                db.execute("CREATE TABLE IF NOT EXISTS reply_attempts (uid TEXT, parent INTEGER, PRIMARY KEY (uid, parent))")
                reserved = db.execute("INSERT OR IGNORE INTO reply_attempts VALUES (?, ?)", (user_id, parent))
            if reserved.rowcount != 1:
                raise BilibiliError("A comment was already attempted on this target. Check Bilibili before reposting.")

    def _pause_comments(self, session_id: str) -> None:
        with closing(sqlite3.connect(self.session_path.parent / "bilibili-actions.sqlite3")) as db, db:
            db.execute("INSERT OR IGNORE INTO paused VALUES (?)", (session_id,))
