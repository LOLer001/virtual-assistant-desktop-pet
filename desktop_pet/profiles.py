"""Paired private commands for the assistant's own public profiles."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import logging
import re
import secrets
import time
from unicodedata import normalize

from .avatar import STYLES, make_avatar, preview_avatar
from .bili_profile import BiliProfile, ProfileIssue
from .connectors import ConnectorError, DeliveryUncertain, QQText, _PRIVATE_VALUE
from .workflows import private_input, safe_public_line

log = logging.getLogger(__name__)
_CHARACTER_NAMES = {
    "大肥鱼": ("大肥鱼开饭啦", "大肥鱼今天加饭", "大肥鱼在摸鱼", "大肥鱼要吃白饭"),
    "白龙娘": ("白龙娘在云端", "白龙娘打个盹", "白龙娘藏星星", "白龙娘今天值班"),
}
_STYLE_ALIASES = {"吃白饭": "吃饭", "干饭": "吃饭", "白饭": "吃饭", "大白饭": "吃饭",
                  "q版": "Q版", "睡觉": "晚安", "打招呼": "挥手", "原版": "默认"}
_SELF = r"(?:你自己(?:的)?|自己(?:的)?|你的?|给自己|给你自己|给你的?|帮自己|请|现在|再|把|将|来|主动|在|去)"
_PLATFORM = r"(?:QQ|B站|哔哩哔哩|bilibili)(?:账号)?"
_SCOPE = rf"(?:{_PLATFORM}(?:和|跟|、|还有){_PLATFORM}|{_PLATFORM})"
_FIELD = r"(?:头像|昵称|网名|名字)"
_VERB = r"(?:更换|修改|设置|改|换|选|挑|取|起|设)"
_ITEM = r"(?:一下|一?[张个]|一个新|个新|一张新|张新|一换|一改|一挑|一选|新的?)"
_PICK = r"(?:你)?(?:自己|随便)(?:选|决定|挑|定|取|看着办)(?:一下|一个|一张|个|张)?"
_COMMAND = re.compile(
    rf"^{_SELF}*+(?P<scope>{_SCOPE})?(?:上?的)?{_SELF}*+"
    rf"(?:(?P<before>{_VERB})(?:{_ITEM})?(?:新的?)?{_SELF}*+"
    rf"(?P<figure>大肥鱼|白龙娘)?(?:的)?(?P<scope2>{_SCOPE})?(?:上?的)?{_SELF}*+)?"
    rf"(?P<field>{_FIELD})(?:都|也)?(?:给自己|你自己|自己)?"
    rf"(?:(?P<set>{_VERB}(?:成|为)|改叫|就叫|用|成|为|,?叫)(?P<value>.+)|"
    rf"(?P<after>{_VERB})(?:{_ITEM})?|(?P<pick>{_PICK}))?$", re.I,
)
_PREVIEW = re.compile(rf"^(?:请|先|给我|我想|让我|帮我|你)*(?:预览|看看|看下|看一下)(?:你的?)?"
                      rf"(?P<scope>{_SCOPE})?(?:的)?(?P<value>[^，。？！\n]{{0,12}}?)头像(?P<tail>[^，。？！\n]{{0,12}})$", re.I)
_CONFIRM = re.compile(r"确认(?:修改B站昵称|改名)\s*([0-9]{4})", re.I)
_HELP = ("我能换自己 QQ 和 B 站的头像、昵称。试试「你自己换个QQ头像」「预览大肥鱼吃饭头像」"
         "「把QQ昵称改成小鱼干」「你自己取个B站昵称」。B 站改名前我会把限制发给你。")
_AUTO = {"", "随便", "自己", "你自己", "自己选", "你自己选", "你自己挑", "你喜欢", "你自己喜欢",
         "你喜欢的", "你自己的", "你自己喜欢的", "自己喜欢", "自己喜欢的", "你自己的样子", "你自己的形象",
         "你自己取", "你自己决定", "自己决定", "自己挑", "你自己想", "自己想", "你自己想的"}
_EXPIRES = 300


@dataclass(frozen=True)
class Request:
    action: str
    targets: tuple[str, ...] = ()
    value: str = ""


def _targets(scope: str) -> tuple[str, ...]:
    if not scope or not re.search(r"B站|哔哩哔哩|bilibili", scope, re.I):
        return ("QQ",)
    return ("QQ", "B站") if "qq" in scope.lower() else ("B站",)


def _parse(message: str) -> Request | None:
    # Accept only a whole utterance. Neither a model proposal nor quoted history is an action.
    text = normalize("NFKC", message.strip()).strip("。! ")
    if len(text) > 180:
        return None
    if match := _CONFIRM.fullmatch(text):
        return Request("confirm", value=match[1])
    if text in {"取消改名", "取消修改B站昵称", "取消换名", "取消改昵称"}:
        return Request("cancel")
    if text in {"就用这张头像", "换成这张头像", "应用这张头像", "用这张当头像"}:
        return Request("apply")
    if text in {"换一张头像预览", "再预览一张头像", "下一张头像"}:
        return Request("next")
    if not re.search(r"头像|昵称|网名|名字|资料功能|资料设置|确认改名", text):
        return None
    if text in {"头像帮助", "昵称帮助", "资料功能", "资料设置", "头像风格", "头像菜单"}:
        return Request("help")
    if not re.search(r"头像|昵称|网名|确认改名", text) and not re.search(_PLATFORM, text, re.I):
        return None  # changing what to call someone in chat is not a public rename
    text = re.sub(r"^(?:大肥鱼|白龙娘)(?:[,、 ]+|(?=把|你|给自己|请))", "", text)
    if "\n" in text or "\r" in text:
        return Request("help") if re.search(r"换|改|设置|预览", text) else None
    # Keep the requested name intact, including spaces and a final 啦 inside the name.
    split = re.search(r"(?:昵称|网名|名字) *(?:也|都)? *(?:(?:改|换|设|设置|修改|更换)? *[成为]|改叫|就叫|,?叫|用)", text)
    head, tail = (text[:split.end()], text[split.end():].strip()) if split else (text, "")
    head = re.sub(r" +", "", head)
    text = re.sub(r"(?:吧|呗|啦|呀|啊)$", "", head) + tail.rstrip("吧呗")
    if "?" in text or re.search(r"不要|别改|别换|不许|先不|能不能|可以吗|好吗|行吗|可不可以|怎么样|好不好|试试能否", text):
        return Request("help") if re.search(r"换|改|设|预览|能不能", text) else None
    if match := _PREVIEW.fullmatch(text):
        return Request("preview", _targets(match["scope"]), (match["value"] + match["tail"]).strip("的"))
    match = _COMMAND.fullmatch(text)
    if not match or not any(match[g] for g in ("before", "after", "set", "pick")):
        if re.search(r"改|换|设置|预览|取个|确认改名|能不能", text) and not re.search(r"教程|为什么|怎么改我|换头像了|改昵称了", text):
            return Request("help")
        return None
    if ((match["scope"] and match["scope2"]) or (match["figure"] and match["value"])
            or (match["set"] in {"成", "为", "叫", ",叫"} and not match["before"])):
        return Request("help")
    value = (match["value"] or match["figure"] or "").strip()
    if (value[:1], value[-1:]) in {("「", "」"), ("『", "』"), ("“", "”"), ('"', '"'), ("'", "'")}:
        value = value[1:-1].strip()
        if not value:
            return Request("help")
    targets = _targets(match["scope"] or match["scope2"])
    return Request("avatar" if match["field"] == "头像" else "name", targets, value)


def _valid_name(value: str) -> bool:
    return bool(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9_· -]{1,24}", value)
                and re.search(r"[\u3400-\u9fffA-Za-z]", value)
                and not _PRIVATE_VALUE.search(value)
                and not re.search(r"电话|账号|令牌|我的|微信号|(?:sk|rk|pk)[_-]|然后|顺便|并且|或者|再把|"
                                  r"能不能|是不是|后再|什么|怎样|如何|可不可以|为什么|行不行|要不要|"
                                  r"哪个好|多少钱|[吗呢么了]$", value, re.I)
                and value == private_input(value) == safe_public_line(value, 24))


@dataclass
class NamePlan:
    value: str
    mid: int
    code: str
    expires: float


@dataclass
class Preview:
    targets: tuple[str, ...]
    character: str
    style: str
    image: bytes
    expires: float


class ProfileActions:
    def __init__(self, store, qq, bili, character: str):
        self.store, self.qq, self.bili = store, qq, BiliProfile(bili)
        self.character = character
        self.preview: Preview | None = None
        self.plan: NamePlan | None = None

    def _consume(self, event: QQText) -> bool:
        # Persist only a digest, before any submission. A reconnect/restart must not replay it.
        key = sha256(f"{self.qq.bot_id}/{self.qq.peer_id}/{event.message_id}/{event.sent_at}".encode()).hexdigest()
        seen = self.store.get("profile_events", [])
        if key in seen:
            return False
        self.store.set("profile_events", [*seen[-31:], key])
        return True

    async def handle(self, event: str) -> bool:
        req = _parse(event)
        if not req:
            return False
        if req.action == "help":
            await self.qq.send(_HELP + "\n可以选的头像风格有" + "、".join(STYLES) + "。")
            return True
        if isinstance(event, QQText):
            if not event.standalone or not -30 <= time.time() - event.sent_at <= _EXPIRES:
                await self.qq.send("这条带有其他内容或已经过时，资料没动。请单独发一句文字给我。")
                return True
            if not self._consume(event):
                return True
        try:
            reply = await self._run(req)
        except ProfileIssue as exc:
            reply = str(exc)
        except DeliveryUncertain:
            reply = "这次提交没等到平台回执，我不会重复提交，先看一下个人资料吧。"
        except (ConnectorError, OSError, ValueError) as exc:
            log.info("Profile operation unavailable (%s).", type(exc).__name__)
            reply = "我没能确认这次资料修改。请检查助手账号的登录状态和平台限制。"
        if reply:
            await self.qq.send(reply)
        return True

    async def _run(self, req: Request) -> str:
        if req.action == "cancel":
            self.plan = None
            return "好，不改 B 站昵称了。"
        if req.action == "confirm":
            plan = self.plan
            if not plan or plan.expires <= time.monotonic() or not secrets.compare_digest(req.value, plan.code):
                return "这条确认和当前改名请求对不上，没改。可以重新告诉我想用的 B 站昵称。"
            self.plan = None
            return await asyncio.to_thread(self.bili.set_name, plan.value, plan.mid)
        if req.action == "name":
            return await self._name(req)
        return await self._avatar(req)

    async def _name(self, req: Request) -> str:
        self.plan = None
        wants_choice = req.value in _AUTO or re.sub(r"(?:名字|昵称)$", "", req.value) in _AUTO
        name = secrets.choice(_CHARACTER_NAMES[self.character]) if wants_choice else req.value
        if not _valid_name(name):
            return "昵称先不改。换个简短的公开名字吧，别带账号、联系方式或密码。"
        replies = []
        if "QQ" in req.targets:
            try:
                replies.append(await self.qq.set_nickname(name))
            except DeliveryUncertain:
                replies.append("QQ 改名没等到回执，可能已经提交。我不会重复提交。")
            except (ConnectorError, OSError):
                replies.append("QQ 没确认改名，请检查助手登录状态或平台限制。")
        if "B站" in req.targets:
            try:
                mid, rules = await asyncio.to_thread(self.bili.plan_name, name)
            except ProfileIssue as exc:
                replies.append(str(exc))
            else:
                code = f"{secrets.randbelow(10000):04d}"
                self.plan = NamePlan(name, mid, code, time.monotonic() + _EXPIRES)
                replies.append(f"我的 B 站昵称准备改成「{name}」。{rules}\n"
                               f"确定的话，5 分钟内单独发「确认改名 {code}」，也可以说「取消改名」。")
        return "\n".join(replies)

    def _choice(self, value: str, targets: tuple[str, ...], character: str) -> tuple[str, str] | None:
        value = value.removesuffix("头像").strip("的")
        for option in _CHARACTER_NAMES:
            if value.startswith(option) or value.endswith(option):
                character = option
                value = value.replace(option, "", 1).strip("的")
                if not value:
                    return option, "默认"
                break
        if value in _AUTO:
            previous = [self.store.get(f"avatar_style_{t}") for t in targets]
            if self.preview:
                previous.append(self.preview.style)
            available = [s for s in STYLES if s not in previous] or list(STYLES)
            hour = time.localtime().tm_hour
            if hour >= 22 or hour < 6:
                favorite = "晚安"
            elif hour in (7, 8, 11, 12, 18, 19):
                favorite = "吃饭"
            else:
                favorite = "好奇" if character == "大肥鱼" else "挥手"
            if favorite in available:
                available.extend([favorite] * 3)
            return character, secrets.choice(available)
        style = _STYLE_ALIASES.get(value, value)
        return (character, style) if style in STYLES else None

    async def _avatar(self, req: Request) -> str:
        preferred = self.character
        if req.action in ("apply", "next"):
            current = self.preview
            if not current or current.expires <= time.monotonic():
                self.preview = None
                return "还没有有效的预览。先发「预览QQ头像」或者「预览B站头像」吧。"
            if req.action == "next":
                preferred = current.character
                req = Request("preview", current.targets)
        if req.action in ("preview", "avatar"):
            choice = self._choice(req.value, req.targets, preferred)
            self.preview = None
            if not choice:
                return f"这款我没有，没换头像。我可以用大肥鱼或白龙娘，风格有{'、'.join(STYLES)}。"
            character, style = choice
            image = await asyncio.to_thread(make_avatar, character, style)
            current = Preview(req.targets, character, style, image, time.monotonic() + _EXPIRES)
            if req.action == "preview":
                label = " 和 ".join(req.targets)
                thumb = await asyncio.to_thread(preview_avatar, image)
                await self.qq.send_sticker(thumb, text=f"{label} 头像预览 · {character} / {style}\n"
                                           "喜欢就发「就用这张头像」，5 分钟内有效。也可以看「下一张头像」。")
                self.preview = current
                return ""
        self.preview = None
        replies = []
        for target in current.targets:
            try:
                result = (await self.qq.set_avatar(current.image) if target == "QQ"
                          else await asyncio.to_thread(self.bili.set_avatar, current.image))
            except ProfileIssue as exc:
                replies.append(str(exc))
            except DeliveryUncertain:
                replies.append(f"{target} 没返回确定结果，我不会重发。")
            except (ConnectorError, OSError):
                replies.append(f"{target} 没确认更换头像，请检查助手登录状态或平台限制。")
            else:
                self.store.set(f"avatar_style_{target}", current.style)
                replies.append(result)
        return f"我选的是{current.character}「{current.style}」。\n" + "\n".join(replies)
