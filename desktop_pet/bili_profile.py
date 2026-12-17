"""Self-profile edits through the signed-in assistant's Bilibili account center."""

from dataclasses import dataclass
import re
from secrets import token_hex
import time
from unicodedata import normalize
from urllib.parse import urlsplit

from . import connectors as c
from .workflows import safe_public_line


_CENTER = "https://account.bilibili.com"
_ACCOUNT = "/x/member/web/account"
_RULES = "/x/member/uname/update/message"
_RENAME = "/x/member/web/update"
_AVATAR = "/x/member/web/face/update"


class ProfileIssue(Exception):
    """A safe, user-facing explanation. Never forward raw account/API errors."""


@dataclass(frozen=True, slots=True)
class _Plan:
    mid: int
    name: str
    current_name: str
    rules: str
    deadline: float


def _rejected(code: int | None) -> ProfileIssue:
    if code in (-101, -111, 401):
        return ProfileIssue("B 站登录状态失效了，请重新扫码登录我的账号。")
    if code in (-352, -412, 403, 412, 61001, 61002):
        return ProfileIssue("B 站要求在个人中心完成验证，我先停下了。")
    if code in (-509, -799, 429):
        return ProfileIssue("B 站提示操作太频繁，这次没有继续。")
    if code == 40014:
        return ProfileIssue("B 站没接受这个昵称。你可以换个名字，我不会直接用平台推荐的名字。")
    if code in (40012, 40013):
        return ProfileIssue("B 站没接受头像文件，请换张不超过 2 MB 的 PNG 或 JPEG。")
    return ProfileIssue(f"B 站没有接受这次操作（{code}），可以到个人中心查看。"
                        if code is not None else "没能从 B 站读取资料，这次没有提交修改。")


def _headers(cookies: dict, page: str = "setting") -> dict:
    return {**c._cookie_header(cookies), "Origin": _CENTER, "Referer": f"{_CENTER}/account/{page}"}


def _read(cookies: dict, path: str) -> dict:
    try:
        return c._bili_data(c._http(c._API, path, headers=_headers(cookies)))
    except c.BilibiliError as exc:
        raise _rejected(exc.code) from None


def _submit(path: str, **kwargs) -> None:
    try:
        result = c._http(c._API, path, **kwargs)
        code = result["code"]
        data = result.get("data")
        if code == 0 and isinstance(data, dict):
            code = data.get("code", 0)
            if data.get("need_captcha"):
                raise ProfileIssue("B 站要求先完成验证，我没有重试。")
        if type(code) is not int:
            raise c.DeliveryUncertain()
        if code:
            raise _rejected(code)
    except c.DeliveryUncertain:
        raise ProfileIssue("B 站没有确认这次修改，可能已提交。我没重试，请先到个人中心核实。") from None
    except c.BilibiliError as exc:
        raise _rejected(exc.code) from None


def _rules_text(data: dict, nick_free: bool) -> str:
    messages = []
    for key in ("uname_message", "confirm_message"):
        value = data.get(key)
        if not value:
            continue
        text = safe_public_line(value, 180)
        if not text or re.search(r"[\[\]<>]|https?://", text, re.I):
            raise ProfileIssue("没读清 B 站的改名提示，我先不改。")
        if text not in messages:
            messages.append(text)
    rules = "。".join(text.rstrip("。") for text in messages)
    if data.get("allow") is not True:
        raise ProfileIssue("B 站暂不允许改名。" + rules)
    if data.get("realname_or_tel") is not True:
        raise ProfileIssue("B 站要求先完成实名或手机验证，还不能改名。")
    if nick_free:
        rules = "新注册账号可免硬币设置一次昵称。" + rules
    if not rules:
        raise ProfileIssue("没读到 B 站的改名条件，我先不改。")
    return rules


def _avatar_form(image: bytes) -> tuple[str, bytes]:
    if not isinstance(image, bytes) or not 0 < len(image) <= 2 * 1024 * 1024:
        raise ProfileIssue("B 站头像要用不超过 2 MB 的图片。")
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = "png"
    elif image.startswith(b"\xff\xd8\xff"):
        fmt = "jpeg"
    else:
        raise ProfileIssue("B 站头像要用 PNG 或 JPEG。")
    boundary = "----PetAvatar" + token_hex(16)
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="dopost"\r\n\r\nsave\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="DisplayRank"\r\n\r\n10000\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="face"; filename="avatar.{fmt}"\r\n'
        f'Content-Type: image/{fmt}\r\n\r\n'
    )
    return boundary, prefix.encode("ascii") + image + f"\r\n--{boundary}--\r\n".encode("ascii")


def _face_path(login: dict) -> str:
    # CDN host rotation, resizing directives and query tokens aren't avatar changes.
    face = login.get("face")
    if not isinstance(face, str):
        return ""
    try:
        return urlsplit(face).path.partition("@")[0]
    except ValueError:
        return ""


class BiliProfile:
    """One instance per paired chat. A rename consumes its exact five-minute quote."""

    def __init__(self, client: c.BiliClient):
        self.client = client
        self._plan: _Plan | None = None

    def _login(self) -> tuple[dict, dict, int]:
        try:
            cookies = self.client._cookies()
            if not cookies:
                raise ProfileIssue("我的 B 站账号还没登录，请先扫码。")
            login = c._verified_login(cookies)
        except (OSError, c.BilibiliError) as exc:
            if isinstance(exc, c.BilibiliError) and exc.code is not None:
                raise _rejected(exc.code) from None
            raise ProfileIssue("没能核实我的 B 站登录，请检查网络和扫码状态。") from None
        mid = c._account(login.get("mid"))
        if not mid or mid == self.client.mention_uid:
            raise ProfileIssue("我只能修改自己的 B 站资料，请检查登录的是不是我的账号。")
        return cookies, login, mid

    def _name_state(self, name: str, expected_mid: int | None = None) -> tuple[int, dict, dict, str]:
        if (not name or safe_public_line(name, 32) != name
                or c._PRIVATE_VALUE.search(normalize("NFKC", name)) or "[" in name or "]" in name):
            raise ProfileIssue("请换一个不含联系方式、账号或私密信息的昵称。")
        cookies, _, mid = self._login()
        if expected_mid is not None and mid != expected_mid:
            raise ProfileIssue("B 站登录的账号变了，这次没改名。")
        user = _read(cookies, _ACCOUNT)
        if (c._account(user.get("mid")) != mid
                or not all(isinstance(user.get(key), str) for key in ("uname", "sign", "sex", "birthday"))):
            raise ProfileIssue("没能核对原来的 B 站资料，这次没改名。")
        if user["uname"] == name:
            raise ProfileIssue("我在 B 站已经叫这个名字了，不用再改。")
        rules = _rules_text(_read(cookies, _RULES), user.get("nick_free") is True)
        return mid, cookies, user, rules

    def plan_name(self, name: str) -> tuple[int, str]:
        self._plan = None
        mid, _, user, rules = self._name_state(name)
        self._plan = _Plan(mid, name, user["uname"], rules, time.monotonic() + 300)
        return mid, rules

    def set_name(self, name: str, expected_mid: int) -> str:
        plan, self._plan = self._plan, None
        if not plan or (expected_mid, name) != (plan.mid, plan.name) or time.monotonic() >= plan.deadline:
            raise ProfileIssue("这次改名确认已失效，请重新告诉我想用的 B 站昵称。")
        mid, cookies, user, rules = self._name_state(name, plan.mid)
        if rules != plan.rules or user["uname"] != plan.current_name or time.monotonic() >= plan.deadline:
            raise ProfileIssue("B 站的改名条件或资料有变化，请重新确认昵称。")
        _submit(_RENAME, headers={**_headers(cookies), "Content-Type": "application/x-www-form-urlencoded"}, form={
            "uname": name, "usersign": user["sign"], "sex": user["sex"], "birthday": user["birthday"],
            "source": "profile_web", "csrf": cookies["bili_jct"],
        })
        try:
            saved = _read(cookies, _ACCOUNT)
            if c._account(saved.get("mid")) == mid and saved.get("uname") == name:
                return f"我的 B 站昵称已改成「{name}」，刚在资料页核对过了。"
        except ProfileIssue:
            pass
        return "B 站昵称已提交，还没核实是否生效。可能在审核或同步，我不会重复提交。"

    def set_avatar(self, image: bytes) -> str:
        boundary, body = _avatar_form(image)
        cookies, before, mid = self._login()
        _submit(_AVATAR, params={"csrf": cookies["bili_jct"]}, form=body, headers={
            **_headers(cookies, "face/upload"), "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        try:
            after = c._verified_login(cookies)
            old_face, new_face = _face_path(before), _face_path(after)
            if c._account(after.get("mid")) == mid and old_face and new_face and old_face != new_face:
                return "B 站已接收头像，重新读取时头像地址也更新了。"
        except c.BilibiliError:
            pass
        return "B 站头像已提交，还没看到新头像，可能在审核或同步。我不会重复上传。"
