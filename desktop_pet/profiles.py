"""Paired private commands for the assistant's own public profiles."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from hashlib import sha256
import logging
import re
import secrets
import time
from unicodedata import normalize

from .avatar import STYLES, make_avatar, preview_avatar
from .avatar_intent import PLATFORM as _PLATFORM, SCOPE as _SCOPE, avatar_phrase, suggest_style
from .bili_profile import BiliProfile, ProfileIssue
from .command_language import guarded
from .connectors import ConnectorError, DeliveryUncertain, QQText, _PRIVATE_VALUE
from .provider import Model
from .workflows import private_input, safe_public_line

log = logging.getLogger(__name__)
_CHARACTER_NAMES = {
    "大肥鱼": ("大肥鱼开饭啦", "大肥鱼今天加饭", "大肥鱼在摸鱼", "大肥鱼要吃白饭"),
    "白龙娘": ("白龙娘在云端", "白龙娘打个盹", "白龙娘藏星星", "白龙娘今天值班"),
}
_STYLE_ALIASES = {"吃白饭": "吃饭", "干饭": "吃饭", "白饭": "吃饭", "大白饭": "吃饭",
                  "吃大白饭": "吃饭", "吃米饭": "吃饭", "饭团": "吃饭", "吃饭团": "吃饭",
                  "吃白米饭": "吃饭", "吃大米饭": "吃饭", "扒饭": "吃饭", "恰饭": "吃饭",
                  "炫饭": "吃饭", "捧饭碗": "吃饭", "吃东西": "吃饭", "开饭": "吃饭",
                  "睡觉": "晚安", "睡着": "晚安", "打瞌睡": "晚安", "睡觉觉": "晚安",
                  "挥挥手": "挥手", "招手": "挥手", "打招呼": "挥手", "笑脸": "开心",
                  "笑眯眯": "开心", "歪头": "好奇", "原版": "默认"}
_SELF = r"(?:你自己(?:的)?|自己(?:的)?|你的?|给自己|给你自己|给你的?|帮自己|请|现在|再|把|将|来|主动|在|去)"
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
_CORRECTION = re.compile(
    rf"(?:那就|那么|那|还是|不对,?|算了,?那就)?(?:给我|把)?(?P<scope>{_SCOPE})?"
    r"(?:的)?(?:头像)?(?:两个|两边|这俩|这两个|全部)?(?:都|也)?"
    r"(?:换成|改成|换为|改为|换回|就用|用上|换个|换张|换一下|用)(?P<style>[^,。!?？\n]{1,24}?)(?:吧|呗|啦)?", re.I,
)
_CANCEL_AVATAR = re.compile(r"(?:算了,?)?(?:取消(?:更?换)?头像|不换(?:头像)?了|先别换(?:头像)?了?|不要换(?:头像)?了?|算了|取消)")
_STATUS_AVATAR = re.compile(
    r"(?:那|所以|你|刚刚|刚才|现在|这|两个|俩|两边|的|头像|都|到底)*"
    r"(?:(?:换|改|弄)(?:了|好|完|成了?)?(?:哪张|什么|了吗|没|了没|没有|啥|哪款|吗)|成功了吗|是哪张)(?:头像|了|呀|啊)?\??"
)
_DISCUSSION = re.compile(
    r"刚刚|刚才|刚换|刚改|上次|之前|为什么|怎么回事|有没有|不是说|到底|还没|"
    r"(?:换|改)(?:过|好|完|成|了)(?:没|吗|了|什么|啥|哪个|哪张|没有)|动过|生效|成功|你说的|你选的"
)
_STYLE_QUESTION = re.compile(
    r"(?:那|你|我|现在|还|都|能|可以|看下|看看|一下|头像|的)*(?:有哪些|有什么|有哪几种|有哪几款|有几个)"
    r"(?:其他|别的|可选|能选|的|头像|款式|样式|姿势|动作|风格|表情|款|呢|呀)*\??"
)


@dataclass(frozen=True)
class Request:
    action: str
    targets: tuple[str, ...] = ()
    value: str = ""
    character: str = ""
    linked: bool = False
    plural: bool = False


def _portrait_parts(value: str, preferred: str) -> tuple[str, str]:
    """Q版 describes the artwork, so it can qualify a pose such as 吃饭."""
    value = re.sub(r" +", "", value).removesuffix("头像").strip("的")
    value = re.sub(r"^(?:一|那|这)(?:个|张|款)", "", value)
    value = re.sub(r"^(?:你自己|自己|你)的?(?=.)", "", value)
    value = re.sub(r"白龙(?!娘)", "白龙娘", value)
    roles = [name for name in _CHARACTER_NAMES if name in value]
    if len(roles) > 1:
        return preferred, ""
    character = roles[0] if roles else preferred
    if roles:
        value = value.replace(character, "", 1).strip("的")
    if not value:
        return character, "默认" if roles else ""
    value = re.sub(r"(?:的?[那这](?:个|款|张)(?:图片|图)?|款|的样子|的版本|的图)$", "", value).strip("的")
    q_style = re.search(r"q版", value, re.I)
    if q_style:
        value = (value[:q_style.start()] + value[q_style.end():]).strip("的")
        if not value:
            return character, "Q版"
    value = re.sub(r"^(?:正在|在)", "", value).removesuffix("中")
    if value not in _STYLE_ALIASES:
        value = value.removesuffix("版")
    style = _STYLE_ALIASES.get(value, value)
    return character, style if style in STYLES else ""


@dataclass(frozen=True)
class AvatarTopic:
    targets: tuple[str, ...]
    character: str
    style: str
    preview: bool
    report: str
    expires: float

    def follow_up(self, message: str) -> Request | None:
        text = normalize("NFKC", message.strip()).replace(" ", "").strip("。!")
        if len(text) > 80 or "\n" in text or "\r" in text:
            return None
        if self.preview and re.fullmatch(r"(?:就用这张|用这张|把这张换上|就这张|换上这张|就它了|用刚才那张)(?:吧|啦|了)?", text):
            return Request("apply")
        if self.preview and re.fullmatch(r"(?:再看一张|再来一张|下一张|换一张看看)(?:吧|呗)?", text):
            return Request("next")
        if _CANCEL_AVATAR.fullmatch(text):
            return Request("stop_avatar")
        if _STYLE_QUESTION.fullmatch(text):
            return Request("avatar_options")
        if _STATUS_AVATAR.fullmatch(text):
            return Request("avatar_status")
        match = _CORRECTION.fullmatch(text)
        if not match or "给我" in text:
            return None
        targets = _targets(match["scope"]) if match["scope"] else self.targets
        if len(targets) < 2 and re.search(r"两个|两边|这俩|都", text):
            return Request("clarify_scope")
        character, style = _portrait_parts(match["style"], self.character)
        if not style:
            return None
        if character == self.character and style == self.style and targets == self.targets:
            return Request("avatar_status")
        return Request("preview" if self.preview else "avatar", targets, style, character)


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
    if re.search(r"确认(?:修改B站昵称|改名).{0,8}\d", text, re.I):
        return Request("invalid_confirm")
    if text in {"取消改名", "取消修改B站昵称", "取消换名", "取消改昵称"}:
        return Request("cancel")
    if text in {"就用这张头像", "换成这张头像", "应用这张头像", "用这张当头像"}:
        return Request("apply")
    if text in {"换一张头像预览", "再预览一张头像", "下一张头像"}:
        return Request("next")
    # A profile term can be the subject of a video, not an instruction.
    if re.match(r"^(?:请|帮我|你|去|给我|到|在|上|B\s*站|哔哩哔哩|\s){0,10}(?:搜|查找|找找|讲讲|推荐|解释|总结|看看视频)", text, re.I):
        return None
    shortcut = re.fullmatch(rf"(?:请|你|麻烦你|给自己|把|将|然后,?|接着,?|再){{0,6}}"
                            rf"(?P<scope>{_SCOPE})(?:上|的|也|都|账号){{0,3}}"
                            r"(?:改名|改个名字|改个昵称)(?:叫做|叫|为|成)\s*(?P<name>.+)", text, re.I)
    if shortcut:
        name = shortcut["name"].strip().rstrip("吧呗")
        if guarded(text) or not _valid_name(name):
            return Request("help")
        return Request("name", _targets(shortcut["scope"]), name)
    if not re.search(r"头像|昵称|网名|名字|资料功能|资料设置|确认改名", text):
        return None
    if text in {"头像帮助", "昵称帮助", "资料功能", "资料设置", "头像风格", "头像菜单"}:
        return Request("help")
    if not re.search(r"头像|昵称|网名|确认改名", text) and not re.search(_PLATFORM, text, re.I):
        return None  # changing what to call someone in chat is not a public rename
    # A question about a previous operation belongs to the conversation. Only
    # show the full menu when requested, not when asked what just happened.
    if _DISCUSSION.search(text) and not re.search(r"(?:昵称|网名|名字).{0,4}(?:成|为|叫|用)", text):
        return None
    text = re.sub(r"^(?:大肥鱼|白龙娘)(?:[,、 ]+|(?=把|你|给自己|请))", "", text)
    if "\n" in text or "\r" in text:
        return Request("help") if re.search(r"换|改|设置|预览", text) else None
    # Keep the requested name intact, including spaces and a final 啦 inside the name.
    split = re.search(r"(?:昵称|网名|名字) *(?:也|都)? *(?:(?:改|换|设|设置|修改|更换)? *[成为]|改叫|就叫|,?叫|用)", text)
    head, tail = (text[:split.end()], text[split.end():].strip()) if split else (text, "")
    head = re.sub(r" +", "", head)
    linked_name = bool(re.match(r"^(?:然后|接着|顺便|那就|再把)", head) or re.search(r"(?:昵称|网名)也", head))
    if re.search(r"昵称|网名", head):
        head = re.sub(r"^(?:然后|接着|顺便|那就),?", "", head)
    text = re.sub(r"(?:吧|呗|啦|呀|啊)$", "", head) + tail.rstrip("吧呗")
    if "头像" in text and not tail:
        if re.match(r"^(?:你|先|暂时)?(?:不要|先别|别|不用|不许|取消)(?=.{0,20}(?:改|换|设置))", text):
            return Request("stop_avatar")
        if re.search(r"(?:[吗呢嘛]|好不好|行不行|可不可以)$", text):
            return None
    if "?" in text or re.search(r"不要|别改|别换|不许|先不|能不能|可以吗|好吗|行吗|可不可以|怎么样|好不好|试试能否", text):
        return Request("help") if tail else None
    if match := _PREVIEW.fullmatch(text):
        scopes = re.findall(_SCOPE, text, re.I)
        if len(scopes) > 1:
            return Request("clarify_scope")
        pose = re.sub(_SCOPE, "", match["value"] + match["tail"], flags=re.I).strip("的")
        return Request("preview", _targets(scopes[0] if scopes else ""), pose)
    if phrase := avatar_phrase(text):
        if phrase.value in {"这张", "那张", "这款", "那款", "这个", "那个", "这张图", "那张图"}:
            if phrase.plural and not phrase.scope:
                return Request("clarify_scope")
            return Request("apply", _targets(phrase.scope) if phrase.scope else ())
        return Request("avatar", _targets(phrase.scope), phrase.value,
                       linked=phrase.linked and not phrase.scope, plural=phrase.plural)
    match = _COMMAND.fullmatch(text)
    if not match or not any(match[g] for g in ("before", "after", "set", "pick")):
        if re.search(r"改|换|设置|预览|取个|确认改名", text) and not re.search(r"教程|怎么改我|换头像了|改昵称了|[吗呢嘛]$", text):
            if "头像" in text and not re.search(r"昵称|网名|名字", text):
                return Request("clarify_avatar")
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
    scope = match["scope"] or match["scope2"]
    action = "avatar" if match["field"] == "头像" else "name"
    return Request(action, _targets(scope), value, linked=action == "name" and linked_name and not scope)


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
        self.topic: AvatarTopic | None = None
        self.name_scope: tuple[str, ...] = ()
        self.name_scope_until = 0.0
        self.note = ""

    def _consume(self, event: QQText) -> bool:
        # Persist only a digest, before any submission. A reconnect/restart must not replay it.
        key = sha256(f"{self.qq.bot_id}/{self.qq.peer_id}/{event.message_id}/{event.sent_at}".encode()).hexdigest()
        seen = self.store.get("profile_events", [])
        if key in seen:
            return False
        self.store.set("profile_events", [*seen[-31:], key])
        return True

    def end_topic(self) -> None:
        self.topic = self.preview = None
        self.name_scope = ()

    def _resolve_avatar(self, req: Request) -> Request:
        # A link to the immediately preceding profile request can carry the platform.
        # A nickname, confirmation code or old chat message can never supply a pose.
        topic = self.topic
        if req.linked:
            scope = topic.targets if topic else self.name_scope
            if scope:
                req = replace(req, targets=scope, character=topic.character if topic else "")
        if req.plural and len(req.targets) != 2:
            return Request("clarify_scope")
        if topic and topic.preview:
            return replace(req, action="preview")
        if topic and topic.style and set(req.targets) <= set(topic.targets) and req.value:
            candidate = _portrait_parts(req.value, req.character or self.character)
            if candidate == (topic.character, topic.style):
                return Request("avatar_status")
        return req

    async def handle(self, event: str, *, model: Model | None = None) -> bool:
        self.note = ""
        now = time.monotonic()
        if self.topic and self.topic.expires <= now:
            self.end_topic()
        if self.name_scope_until <= now:
            self.name_scope = ()
        req = self.topic.follow_up(event) if self.topic else None
        req = req or _parse(event)
        if not req:
            # Discussion or a new subject ends the short-lived permission to
            # infer omitted fields. A stored summary cannot restore it.
            self.end_topic()
            return False
        if req.action == "help":
            self.end_topic()
            await self.qq.send(_HELP + "\n可以选的头像风格有" + "、".join(STYLES) + "。")
            self.note = "用户询问了助手资料功能，已介绍头像和昵称的操作，没有提交任何改动。"
            return True
        if isinstance(event, QQText):
            if not event.standalone or not -30 <= time.time() - event.sent_at <= _EXPIRES:
                self.end_topic()
                await self.qq.send("这条带有其他内容或已经过时，资料没动。请单独发一句文字给我。")
                return True
            if not self._consume(event):
                return True
        if req.action == "avatar":
            req = self._resolve_avatar(req)
        if req.action == "name" and req.linked:
            scope = self.topic.targets if self.topic else self.name_scope
            if len(scope) > 1:
                self.end_topic()
                await self.qq.send("刚提到两个平台。昵称要改哪边？请把平台和昵称一起告诉我。")
                return True
            if scope:
                req = replace(req, targets=scope)
        if req.action == "apply" and self.preview and req.targets and req.targets != self.preview.targets:
            await self.qq.send("你说的平台和刚才预览的不一样，头像没动。先告诉我想在哪边预览吧。")
            return True
        self.name_scope = ()
        if req.action in {"clarify_scope", "clarify_avatar"}:
            self.end_topic()
            if req.action == "clarify_scope":
                await self.qq.send("头像还没动。要是 QQ 和 B 站都想换，把两个平台一起告诉我就好。")
            else:
                await self.qq.send("我还没换头像。你想让我用哪张？比如「拿挥手那张当 QQ 头像」。")
            self.note = "头像请求还需要澄清，未提交改动。"
            return True
        if req.action == "invalid_confirm":
            await self.qq.send("没动昵称。要确认改名，请单独发我刚才给你的那行确认指令。")
            return True
        if req.action == "avatar_options" and self.topic:
            scope = " 和 ".join(self.topic.targets).replace("B站", "B 站")
            await self.qq.send(f"给 {scope} 选的{self.topic.character}头像有{'、'.join(STYLES)}。"
                               "吃饭那张也是 Q 版的。")
            return True
        if req.action == "avatar_status" and self.topic:
            receipt = self.topic.report
            if self.topic.style and not self.topic.preview:
                receipt = (f"刚才选的是{self.topic.character}「{self.topic.style}」，没有重复提交。\n"
                           + receipt.partition("\n")[2])
            await self.qq.send(receipt)
            return True
        self.topic = None
        if req.action not in {"next", "apply", "preview", "avatar"}:
            self.preview = None
        if req.action == "stop_avatar":
            await self.qq.send("好，头像就先不动了。")
            self.note = "用户结束了换头像的话题，没有再提交。"
            return True
        try:
            reply = await self._run(req, model)
        except ProfileIssue as exc:
            reply = str(exc)
        except DeliveryUncertain:
            reply = "这次提交没等到平台回执，我不会重复提交，先看一下个人资料吧。"
        except (ConnectorError, OSError, ValueError) as exc:
            log.info("Profile operation unavailable (%s).", type(exc).__name__)
            reply = "我没能确认这次资料修改。请检查助手账号的登录状态和平台限制。"
        if reply:
            await self.qq.send(reply)
        if self.topic:
            self.note = "这次只涉及助手的头像，昵称未动。" + self.topic.report
        elif req.action in {"name", "confirm", "cancel"}:
            scope = "和".join(req.targets) or "B站"
            if req.action == "cancel":
                self.note = "已取消 B 站昵称修改。"
            elif self.plan:
                self.note = "刚谈到" + scope + "昵称，B 站改名尚未提交，需要先确认。"
            else:
                self.note = "刚处理的是" + scope + "昵称请求，已单独答复。不要猜昵称、确认码或结果。"
        return True

    async def _run(self, req: Request, model: Model | None) -> str:
        if req.action == "cancel":
            self.plan = None
            return "好，不改 B 站昵称了。"
        if req.action == "confirm":
            plan = self.plan
            if not plan or plan.expires <= time.monotonic() or not secrets.compare_digest(req.value, plan.code):
                return "这条确认和当前改名请求对不上，没改。可以重新告诉我想用的 B 站昵称。"
            self.plan = None
            receipt = await asyncio.to_thread(self.bili.set_name, plan.value, plan.mid)
            self.name_scope, self.name_scope_until = ("B站",), time.monotonic() + _EXPIRES
            return receipt
        if req.action == "name":
            return await self._name(req)
        return await self._avatar(req, model)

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
        self.name_scope, self.name_scope_until = req.targets, time.monotonic() + _EXPIRES
        return "\n".join(replies)

    def _choice(self, value: str, targets: tuple[str, ...], character: str) -> tuple[str, str]:
        if value in {"新", "新的", "自选"} or value.removesuffix("头像").strip("的") in _AUTO:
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
        return _portrait_parts(value, character)

    async def _avatar(self, req: Request, model: Model | None) -> str:
        preferred = req.character or self.character
        if req.action in ("apply", "next"):
            current = self.preview
            if not current or current.expires <= time.monotonic():
                self.preview = None
                return "还没有有效的预览。先发「预览QQ头像」或者「预览B站头像」吧。"
            if req.action == "next":
                preferred = current.character
                req = Request("preview", current.targets)
        if req.action in ("preview", "avatar"):
            character, style = self._choice(req.value, req.targets, preferred)
            self.preview = None
            label = " 和 ".join(req.targets).replace("B站", "B 站")
            inferred = False
            if not style:
                description = req.value.replace(character, "").removesuffix("头像").strip("的")
                description = re.sub(r"^(?:你自己|自己|你)的?", "", description)
                style = await suggest_style(model, description)
                if style:
                    inferred = True
                    req = replace(req, action="preview")
            if not style:
                hint = "都改成吃白饭" if len(req.targets) > 1 else "改成吃白饭"
                report = f"{character}没有这款，{label} 的头像没动。"
                self.topic = AvatarTopic(req.targets, character, "", req.action == "preview", report,
                                         time.monotonic() + _EXPIRES)
                return f"{report}我有{'、'.join(STYLES)}，直接回「{hint}」就行。"
            image = await asyncio.to_thread(make_avatar, character, style)
            current = Preview(req.targets, character, style, image, time.monotonic() + _EXPIRES)
            if req.action == "preview":
                thumb = await asyncio.to_thread(preview_avatar, image)
                intro = (f"我猜你想要这张「{style}」。先给你看看，{label} 头像还没动。"
                         if inferred else f"{label} 头像预览 · {character} / {style}")
                await self.qq.send_sticker(thumb, text=intro + "\n喜欢就说「就用这张」，5 分钟内有效。也可以看「下一张头像」。")
                self.preview = current
                self.topic = AvatarTopic(req.targets, character, style, True,
                                         f"刚给你看了 {label} 的{character}「{style}」头像预览，还没换。",
                                         current.expires)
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
        label = " 和 ".join(current.targets).replace("B站", "B 站")
        report = f"{label} 选的是{current.character}「{current.style}」头像。\n" + "\n".join(replies)
        self.topic = AvatarTopic(current.targets, current.character, current.style, False, report,
                                 time.monotonic() + _EXPIRES)
        return report
