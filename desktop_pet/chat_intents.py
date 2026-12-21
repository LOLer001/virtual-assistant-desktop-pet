"""Resolve conversational requests into bounded local operations, without executing them."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .command_language import FollowUp, guarded, number, simple_request
from .workflows import mentioned_clocks, public_topic


@dataclass(frozen=True)
class Intent:
    kind: str
    value: str = ""


_RESET = re.compile(r"(?<![A-Za-z0-9_.-])codex-reset\.com(?=$|[/:,\s\u3400-\u9fff])|"
                    r"(?<![a-z0-9])codex(?:的)?(?:全局|额度|用量|限额)?(?:的|有没有|是否有|有没有新)?(?:重置|重设|刷新|恢复额度)", re.I)
_HOURS = r"([0-9]{1,4}|[一二两三四五六七八九十]{1,3})个?(?:小时|钟头)"
_SCHEDULE_START = re.compile(
    r"^(?:(?:你|请|给我|帮我|记得|把|将|我想让你|我希望你|我想|以后|之前的|原来的|往后|就|先|再|从现在开始|那个|,)){0,8}"
    r"(?:每|天天|隔|定期|定时|一直|盯|留意|安排|发|来份|来一份|整理|搜集|汇总|查|订阅|看看|今天|今日|现在|"
    r"马上|立刻|这会儿|补发|开启|打开|开始|调整|改|关|取消|停|暂时|暂停|不想再|不用再|不要再|别再|"
    r"新闻|早报|晚报|大新闻|早上|晚上|中午|上午|下午|codex|https?://codex-reset\.com/)", re.I
)
_INTERVAL = re.compile(r"(?:每隔|每|隔)" + _HOURS)
_NEWS = re.compile(r"新闻|每日大事|头条|早报|晚报|每日简报|每日要闻|大事汇总")
_DAILY = re.compile(r"每天|每日|天天|每早|每晚|每个早上|每个晚上|早报|晚报")
_CANCEL = re.compile(r"取消|停(?:止|用|掉|了)|暂停|关闭|关掉|别再|不要再|不用再|先别|不想再")
_ADJUST = re.compile(r"(?:改为|改成|改到|改在|调整到|设为|定在|换成|推迟到|提前到|挪到|调整为)")
_QUESTION = re.compile(r"什么|多少|多久|几点|状态|查一下|查看|还有|什么时候|上次|下次|有没有|"
                       r"开着|关着|开了|关了|生效|在查|在看|在跑|在监控|在执行|在不在|记住了|设置了|安排了")
_CLOCK_REPLY = re.compile(r"(?:那就|那|还是|不对,?|时间|就|定在|改成|换成|改到|改为|推迟到|提前到|挪到|设为|每天){0,4}"
                          r"(?:凌晨|中午|早上?|晚[上间]?|上午|下午|傍晚)?"
                          r"[0-9零一二三四五六七八九十两]{1,3}(?:点(?:整|半|一刻|三刻|[0-9零一二三四五六七八九十]{1,3}分?)?|:\d{2})(?:发|发我|就好)?")
_STOP_FOLLOWUP = re.compile(r"(?:那|还是)?(?:取消|关掉|停掉|先停|别发|不用)(?:它|这个|刚才的|了|掉|一下)*")
_ON = r"开启|打开|启动|启用|开起来|恢复|重新开启|继续|可以开|可以|允许|开始|开一下"
_OFF = r"关闭|关掉|关一下|取消|暂停|停掉|停止|停用|停一下|不要再?|别再?|不再|先别|不用再?|不许"
_SUBJECTS = {
    "mentions": r"(?:评论(?:区|里|时|的时候)?|发评论时)?(?:自动|主动)?(?:@|艾特|提及)(?:我|功能)?",
    "comments": r"(?:自动|自由|主动|自己)?(?:发|写)?(?:评论|发评|留言)(?:功能)?",
    "share": r"(?:自动|自由|主动|自己)?(?:给我)?(?:(?:分享|推荐|推送)(?:视频|作品|功能)?|发视频)",
    "proactive": r"(?:主动|偶尔主动)(?:来|联系|找我|来找我)?(?:聊天|聊聊天|说话|搭话|联系我|找我|聊聊|聊两句)?",
}
_CONTROL = [
    (kind, re.compile(
        rf"(?:以后|今后|之后|请|你|再|先|也|把|将|让你|给我|在|去|B站|的|那边|可以|就|偶尔){{0,9}}"
        rf"(?:(?P<before>{_ON}|{_OFF})(?:一下|再|在|去|B站|给我|帮我|的|偶尔|多|来|自己|自动){{0,6}}{subject}|"
        rf"{subject}(?:这件事|这项功能)?(?:先|也|就)?(?P<after>{_ON}|{_OFF}))(?:了|吧|一下|就好|起来)?", re.I))
    for kind, subject in _SUBJECTS.items()
]


def _news(text: str, linked: str, has_schedule: bool) -> Intent | None:
    clocks = mentioned_clocks(text)
    if linked in {"news_time", "news"} and not _NEWS.search(text):
        if linked == "news" and _STOP_FOLLOWUP.fullmatch(text):
            return Intent("news_cancel")
        if linked == "news_time" and text in {"算了", "取消", "先不用了", "不用了"}:
            return Intent("dismiss")
        if not (_CLOCK_REPLY.fullmatch(text) and (linked == "news_time" or _ADJUST.search(text))):
            return None
    elif not _NEWS.search(text):
        return None
    elif _CANCEL.search(text) and not re.search(r"别取消|不要取消|不用取消|今天|这次", text):
        return Intent("news_cancel") if re.search(r"每日|每天|新闻表|早报|晚报|定时|新闻提醒|推送|新闻简报", text) else None
    elif not (_DAILY.search(text) or (has_schedule and _ADJUST.search(text))):
        if re.search(r"现在|立刻|马上|今天|今日|来一份|发一份|来份|这会儿|补发|最新", text) and re.search(
                r"给我|发|来一?份|整理|汇总|收集|搜集", text) and not clocks and not re.search(r"别|不要|不用|不需要", text):
            return Intent("news_now")
        return None
    elif (not re.search(r"给我|发|推送|整理|汇总|收到|来一?份|收集|搜集|订阅|安排|定时|设置|设个|改到|改成|改为|调到|调整|换成|挪到|定在", text)
          or re.search(r"别|不要|不用|不想|不需要|不必|先不|我每天看", text)):
        return None
    if len(set(clocks)) != 1:
        return Intent("news_time")
    return Intent("news_daily", clocks[0])


def _reset(text: str, linked: str, watching: bool) -> Intent | None:
    if _RESET.search(text):
        if _CANCEL.search(text):
            return Intent("reset_cancel")
        text = re.sub(r"每(?:隔)?半天", "每12小时", text)
        text = re.sub(r"每(?:隔)?([一二两三四五六七0-9]{1,2})天",
                      lambda m: f"每{number(m[1]) * 24}小时", text)
        match = _INTERVAL.search(text)
        if not match and watching and _ADJUST.search(text):
            match = re.search(_HOURS, text)
        if not match:
            if _QUESTION.search(text):
                return Intent("reset_status")
            if re.search(r"定时|定期|一直|开启|盯着|帮我盯|持续|隔多久", text):
                return Intent("reset_time")
            return None
        if re.search(r"不用|不要|先别|不需要|别查|不用查|不想|不希望|别每", text):
            return None
        if not re.search(r"查询|看|检查|监控|盯|提醒|通知|发我|告诉我|留意|查|改到|改成|换成|改为", text):
            return None
    elif linked in {"reset_time", "reset"}:
        if linked == "reset" and _STOP_FOLLOWUP.fullmatch(text):
            return Intent("reset_cancel")
        if linked == "reset_time" and text in {"算了", "取消", "不用了"}:
            return Intent("dismiss")
        match = re.fullmatch(r"(?:那就|还是|那|就|改为|换成|改成|调整为|每隔|每|隔){0,4}" + _HOURS +
                             r"(?:看|查|检查)?(?:一回|一次)?", text)
        if not match or (linked == "reset" and not _ADJUST.search(text)):
            return None
    else:
        return None
    return Intent("reset_interval", str(number(match[1])))


def controls(text: str) -> list[Intent]:
    """Do not apply half of a compound operation or treat a topic as a global switch."""
    clauses = re.split(r"(?:[,;。]|但是|不过|然后|同时|并且|但|再把|顺便)+", text)
    actions = {}
    for clause in filter(None, clauses):
        for key, rule in _CONTROL:
            if match := rule.fullmatch(clause):
                verb = match["before"] or match["after"]
                enabled = bool(re.fullmatch(_ON, verb))
                if key in actions and actions[key] != enabled:
                    return []
                actions[key] = enabled
                break
        else:
            return []
    return [Intent(k + ("_on" if v else "_off")) for k, v in actions.items()]


def local_settings(raw: str, previous: FollowUp | None, *, news: bool, watching: bool) -> list[Intent]:
    text = re.sub(r"\s+", "", simple_request(raw))
    text = re.sub(r"^(?:记得|记住|请记住)[,:]?", "", text)
    linked = previous.kind if previous and previous.active() else ""
    if re.fullmatch(r"(?:帮我|去|重新|手动|现在|再|你)*(?:刷新|检查|检测|更新|查一下|看看)(?:一下|下)?(?:最新|可用的?)?模型(?:列表|更新|版本|有没有更新)?", text):
        return [Intent("refresh_model" if not guarded(raw) else "model_status")]
    if re.fullmatch(r"(?:你|你们|咱们|查看|告诉我|现在|当前|正在|私聊|聊天|后台|用|用的|用的是|跑的|是|的|什么|哪个|哪款|哪种|什么档位的|最高档的?){0,12}"
                    r"(?:模型|模型状态|模型版本|推理强度|推理档位|思考强度|思考档位)(?:是多少|是什么|是哪个|开到哪档|哪个档|是最高档吗|多少|呢|呀|啊|信息|配置)?", text):
        return [Intent("model_status")]
    if re.fullmatch(r"(?:你|现在|当前|我|我的|看看|查查|查看|显示|列出|说说|都|的|有什么|有哪些){0,8}"
                    r"(?:设置|开关|分享偏好|分享题材|关注的题材|偏好设置|定时任务|功能状态|性格设置)(?:列表|是什么|有哪些|是啥|呢|开着吗)?", text):
        return [Intent("status")]
    if re.fullmatch(r"(?:你|现在|当前|开|用|的|是|正在|聊天|私聊|后台|推理|思考|模型|什么|哪个|大){1,12}"
                    r"(?:大?模型|最高档|最高档位|最高强度|max|high|ultra)(?:了|吗|没|了吗)?", text, re.I):
        return [Intent("model_status")]
    if re.fullmatch(r"(?:想知道|我想知道|帮我看看|看看|查查|告诉我)?(?:我|你|现在|当前|的|有什么|有哪些|还有|都){0,7}"
                    r"(?:分享偏好|优先题材|偏好|每日任务|定时设置|定时任务|分享设置|功能开关)", text):
        return [Intent("status")]
    if _NEWS.search(text) and re.search(r"几点|状态|安排在|查看定时|有没有定|定好了吗", text):
        return [Intent("news_status")]
    if not re.search(r"[?？]", raw):
        off = re.fullmatch(r"(?:以后)?我不(?:想|希望)(?:让)?你(?:再)?(主动(?:来)?找我(?:聊天|聊聊|说话)?|主动联系我|主动分享|自动分享)了?", text)
        if off:
            return controls("停止" + off[1])
    if guarded(raw):
        if _RESET.search(text) and (_QUESTION.search(text) or watching):
            return [Intent("reset_status")]
        if _NEWS.search(text) and _QUESTION.search(text) and (news or _DAILY.search(text)):
            return [Intent("news_status")]
        return []
    framed = bool(_SCHEDULE_START.match(text))
    if framed or not _RESET.search(text):
        if intent := _reset(text, linked, watching):
            return [intent]
    if (framed or not _NEWS.search(text)) and (intent := _news(text, linked, news)):
        if intent.kind == "news_daily" and re.search(r"[,;](?:现在|今天|这次|马上)(?:先|就|也|再|给我)*"
                                                     r"(?:发|来|补发)(?:一份|份|一次)(?:给我)?$", text):
            return [intent, Intent("news_now")]
        return [intent]
    text = re.sub(r"^(?:我希望你能?|我想让你|你多|以后多|偶尔)(?=主动|偶尔主动)", "请开启", text)
    return controls(text)


_PREFERENCE = re.compile(r"(?:以后|今后|往后|之后|顺便|也|再|多|经常|主动|希望你|想让你|你|可以|请|有空|平常|平时|记住|记得|优先|常|给我|偶尔){0,10}"
                         r"(?:分享|推荐|推送|发|推|留意)(?:给我|一点|一些|点儿|点|些|更多|多点|一下){0,3}(.+)")
_MORE = re.compile(r"(?:那|还有|另外|再|也|顺便|然后|把){0,4}(?:加上?|增加|添上?|算上|带上|多来)(?:一?个|点)?(.+)"
                   r"|(.+?)(?:也要|也加上|也行|也算上|也多发点|也多分享点|也想看)")
_LESS = re.compile(r"(?:以后|今后|你|先|暂时){0,4}(?:不要|不想|不用|别|停止|取消|少)(?:再|给我|看|收到|优先|主动){0,4}"
                   r"(?:分享|推荐|推送|推|发)(?:给我)?(.+?)了?")
_FIRST = re.compile(r"(?:以后|今后|往后|之后|平常|平时)(?:你|在B站|看到|刷到|碰到|遇到|有){0,3}(.{2,35}?)"
                    r"(?:都|就|也|的时候|时|可以|记得|多|给我|常|优先){1,7}(?:分享|推荐|推送|推|发)(?:给我|我|点|一些|一点)*")
_END_TOPIC = re.compile(r"(?:相关|有关|之类|这一类|方面|题材|类型|类)?(?:的)?(?:视频|内容|作品|资讯|东西|分享|推荐)?$")
_TOPIC_BLOCK = re.compile(r"别|不要|不用|取消|我|的头像|开关|提醒|记住|收藏|昵称|新闻表|口令|聊天|[?？]|每[天周月]|再把|继续|保留|"
                          r"怎么样|行不行|如何|能否|为什么|但是|还有吗|试试|的话|了没|也可以|也行|也要|其他|所有|全部|随便|"
                          r"今天|刚才|只要|一个|一条|这条|那个|一份|一下|你|改成|仅限|只发|之类的东西|[,:;。]+")


def topic_hints(raw: str, previous: FollowUp | None) -> list[Intent]:
    """Find grounded candidates, preserving the distinction between one-off and ongoing interests."""
    if guarded(raw):
        return []
    text = re.sub(r"\s+", "", simple_request(raw))
    text = re.sub(r"^(?:记住|记得)[,:]?", "", text)
    text = re.sub(r"[,;](?:其他|之前|原来|以前|已有|原有|老的).{0,12}(?:保留|不变|照旧|别删|不动)$", "", text)
    text = re.sub(r"[,;].{1,16}(?:也保留|要保留|继续保留|也别删)$", "", text)
    kind = "topic_add"
    if match := _LESS.fullmatch(text):
        value = match[1]
        kind = "topic_remove"
    elif match := _FIRST.fullmatch(text):
        value = match[1]
    elif (match := _PREFERENCE.fullmatch(text)) and re.search(r"以后|今后|往后|之后|优先|多|常|平时|平常|有空|偶尔|留意", text[:match.start(1)]):
        value = match[1]
    elif (previous and previous.active() and previous.kind == "topics" and (match := _MORE.fullmatch(text))):
        value = match[1] or match[2]
    else:
        return []
    value = value.removesuffix("给我")
    if _TOPIC_BLOCK.search(value) or re.search(r"(?:以外|之外|别的|什么|所有|其它|多点|有趣|有意思|喜欢|多一些|只看|屏蔽|不再|少发|少推|至少|不要)", value):
        return []
    result = []
    for part in re.split(r"、|以及|和|还有|跟|与", value):
        part = _END_TOPIC.sub("", part)
        topic = public_topic(part)
        if not topic or topic not in raw or topic in {"视频", "相关", "内容", "推荐", "新闻表", "链接", "作品", "主动"}:
            return []
        if Intent(kind, topic) not in result:
            result.append(Intent(kind, topic))
    return result if len(result) <= 5 else []


def read_only_alias(proposal: object, raw: str) -> str:
    """The chat model may suggest a read, never construct commands or return private rows."""
    if not isinstance(proposal, dict) or set(proposal) != {"kind", "evidence"}:
        return ""
    evidence = proposal.get("evidence")
    kind = proposal.get("kind")
    if not isinstance(kind, str) or not isinstance(evidence, str) or not 2 <= len(evidence) <= 100 or evidence not in raw:
        return ""
    if re.search(r"别|不要|不用|无需|假设|如果|例如|转发|提到|说过|教程|取消|删除|改成|更换|开启|关闭|记住|提醒我", raw):
        return ""
    aliases = {
        "summary": (r"今天|今日|一天", "今天小结"),
        "recent": (r"最近|刷过|看过", "最近刷了什么"),
        "favorites": (r"收藏|存的|存过|留的", "我的收藏夹"),
        "comments": (r"评论|艾特|提及|@", "最近评论记录"),
        "focus": (r"专注|勿扰|番茄钟", "专注状态"),
        "settings": (r"设置|偏好|定时|开关|题材", "设置"),
        "model": (r"模型|思考档|推理强度", "模型状态"),
    }
    if kind in aliases and re.search(aliases[kind][0], evidence):
        return aliases[kind][1]
    return ""


def unconfirmed_claim(raw: str, draft: object) -> str:
    """Never let prose stand in for a missing tool receipt."""
    if not isinstance(draft, str) or not re.search(
            r"(?:已(?:经)?|刚刚?|帮你|给你|我|这就|都|我会|以后会)?(?:安排好|记住了|记下了|记好|"
            r"(?:设(?:置)?|改|换|存|定|订|更换|修改|保存|添加|更新|安排)(?:好|成功|完成)了?|"
            r"收藏了|取消了|关闭了|打开了|开启了|已提交|已(?:保存|更新|安排|记住|取消|关闭|开启|改为|修改|更换)|"
            r"帮你订好|到时提醒|会提醒你|会按时|改到|已设置|会优先分享|会定时|会每天)", draft):
        return ""
    if guarded(raw):
        return "我没有执行修改。你是想查现在的设置吗？" if re.search(r"开启|关闭|改成|设置|取消", raw) else ""
    if re.search(r"提醒我|喊我|通知我|闹钟", raw):
        return "这条提醒还没建好。你想让我什么时候提醒你做什么？"
    if re.search(r"头像|改名|昵称", raw):
        return "这次还没改资料。你说的是我的 QQ 还是 B 站？"
    if re.search(r"收藏|稍后再看", raw):
        return "我还没收藏。你要存的是刚发的哪一条？"
    if re.search(r"记住|记下来|记一下", raw):
        return "这条没有写进记忆卡。要长期记住的内容是哪一句？"
    if re.search(r"开启|关闭|取消|改成|设置|改为|以后|每天|每隔|定时", raw):
        return "我还没改设置。你想改的是哪一项？"
    return ""
