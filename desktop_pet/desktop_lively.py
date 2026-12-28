"""Conversation starters for lively mode, based on verifiable foreground activity.

Chat and workbench text is evidence only. Its contents are never interpolated
into a reaction, sent to a remote model, or handed to a desktop action.
"""

from __future__ import annotations

import re
import unicodedata

from .desktop_reactions import Reaction, blocked


_WORKBENCH = {"codex.exe", "chatgpt.exe", "claude.exe", "cursor.exe", "code.exe", "devenv.exe",
              "idea64.exe", "pycharm64.exe", "studio64.exe", "windowsterminal.exe", "windsurf.exe"}
_RECEIPT = re.compile(
    r"文件已收到|已收到文件|收到[。，!！ ]*(谢谢|多谢|好的|辛苦)|^(好的|已收悉|已读|知道了|收到|确认收到)[。！!~ ]*$|"
    r"系统通知|日程通知|会议通知|确认会议|核对会议|无需回复|自动回复|消息已撤回|已读回执|"
    r"收件成功|请查收|签到成功|快递通知|扫码|转账|付款|个人资料|隐私设置")
_CLUTTER = re.compile(r"工具栏|导航栏|菜单栏|自动关闭|状态栏|点击重试|读不到|签名验证|暂未连接|侧边栏|[�]")
_CODE = re.compile(
    r"^\s*(?:async\s+def |def\s+\w+\(|function\s+\w+\(|(?:public|static|private)\s+(?:class|void|final) |"
    r"(?:(?:import|from)\s+\w+)|(?:let|const|var)\s+\w+\s*=|(?:export\s+)?(?:async\s+)?function |"
    r"return\s+.+[;(]|(?:if|while|for)\s*\(.+\))", re.I)
_COLOR = re.compile(r"配色|调色|色调|色彩|颜色|色板|蓝色|红色|绿色|深色|浅色|饱和度|渐变色")
_DESIGN = re.compile(r"字体|字号|图标|排版|像素|圆角|阴影|边距|图层|对齐|布局|锯齿|渐变|动效|插画")
_COMPARE = re.compile(r"选哪|哪[个种款部张套].{0,9}(好|合适|喜欢|满意)|更喜欢|哪个好|还是.{0,12}[呢?？]|"
                      r"二选一|纠结|对比|比较(?:[两几一]|一下)|各有优缺点|拿不定|选不出")
_ISSUE = re.compile(r"排查|调试|复现|定位.{0,8}(问题|异常|原因)|为什么.{0,10}(不|没)|闪退|卡住|没反应|"
                    r"不显示|卡死|没生效|修复.{0,10}(问题|错误|故障|异常)|报错|debugging", re.I)
_CHECKING = re.compile(r"回归测试|单元测试|测试用例|重新验证|开始跑|检查改动|验证结果|运行测试|实测效果|验收测试|编译中")
_DRAFT = re.compile(r"草稿|初稿|改稿|润色|措辞|文案|写作|写一份|改写|段落|大纲|章节|撰写|开场白")
_MAKING = re.compile(r"正在实现|完善|改进|优化|适配|实现一个|新增|改动|功能|修改|调整|需求|版本|代码|重构|组件|脚本|部署|接入|自动化")
_VIDEO = re.compile(r"剪辑|转场|运镜|分镜|关键帧|帧率|动画|剪视频|片尾|片头|画面节奏")
_DOC = re.compile(r"工作计划|任务清单|待办事项|会议纪要|进度安排|项目进度|待办清单|需求评审|日程安排")
_SHEET = re.compile(r"单元格|透视表|筛选条件|函数公式|汇总表|统计表|数据表|电子表格|合计金额|折线图|柱状图")
_QUESTION = re.compile(r"怎么.{1,12}[吗呢么呀？?]|能不能|有没有|要不要|为什么|你觉得|你说.{1,20}[呢呀？?]|[?？]$")
_ACTION = re.compile(r"我会|接下来|正在|已经|一会儿|现在|刚刚|继续|先把|这次|下一步|准备|开始|稍后")


def workbench(app: str) -> bool:
    return app in _WORKBENCH


def substantive(text: str) -> bool:
    compact = re.sub(r"\s+", "", text)
    return (len(re.findall(r"[\u3400-\u9fff]", compact)) >= 7 or
            len(re.findall(r"[a-zA-Z]{3,}", text)) >= 5)


def routine(text: str) -> bool:
    lines = text.splitlines()
    return bool(lines and any(_RECEIPT.search(line.strip()) for line in lines[-2:]))


def activity(app: str, text: str, *, chat: bool) -> str:
    """Favor nearby cues. One checkbox, a number or an app name alone never counts."""
    if not text or blocked(text) or routine(text):
        return ""
    lines = [s.strip()[:180] for s in text.splitlines() if s.strip() and not _CLUTTER.search(s)]
    if not lines:
        return ""
    workbench = app in _WORKBENCH
    recent = "\n".join(lines[-(5 if workbench or not chat else 2):])
    tail = "\n".join(lines[-2:])
    if workbench and sum(bool(_CODE.search(s)) for s in lines[-8:]) >= 2:
        return "code"
    if not substantive(recent):
        return ""
    if (re.search(r"(?:测试|验证|构建|编译|检查)(?:已经|全都|全部|终于|已|均)?(?:通过|成功)", tail)
            and not re.search(r"如果|是否|还没|未通过|失败|但是|不过|还需|[?？]", tail)):
        return "success"
    if _ISSUE.search(tail) or (workbench and _ISSUE.search(recent)):
        return "debug"
    if _COLOR.search(recent) and re.search(r"更|改|选|喜欢|设计|调|换|搭配|好看|耐看|显眼|背景", recent):
        return "color"
    if _DESIGN.search(recent) and (_COMPARE.search(recent) or len(_DESIGN.findall(recent)) >= 2
                                   or re.search(r"改|选|设计|调|换|好看", recent)):
        return "design"
    if _VIDEO.search(recent) and re.search(r"动作|播放|画面|帧|时间轴|调|看|剪|转场|刷|镜头|摆动", recent):
        return "video"
    if _COMPARE.search(tail) and re.search(r"续航|性能|价格|参数|画质|拍照|体验|镜头", recent):
        return "compare"
    if _COMPARE.search(tail):
        return "choose"
    if _CHECKING.search(recent):
        return "check"
    if _DRAFT.search(recent):
        return "draft"
    if _SHEET.search(recent):
        return "sheet"
    if _DOC.search(recent):
        return "plan"
    if workbench and _MAKING.search(recent):
        return "build"
    if _QUESTION.search(tail) and len(tail) >= 12:
        return "question"
    if workbench and _ACTION.search(recent) and len(recent) >= 24:
        return "work"
    return ""


def equivalent(a: str, b: str) -> bool:
    """Ignore OCR punctuation and line wrapping. Keep numbers, words and operators."""
    def compact(text: str) -> str:
        return re.sub(r"[\s，。！？、,.;:!?…“”「」]", "", unicodedata.normalize("NFKC", text)).casefold()
    first = compact(a)
    return len(first) >= 5 and first == compact(b)


def still_readable(lines: list[str], fresh: str, reply: str) -> bool:
    """Keep a supported observation if a neighboring sentence has scrolled away."""
    if not lines or not fresh or not reply or blocked(fresh):
        return False
    current = re.sub(r"\s+", "", unicodedata.normalize("NFKC", fresh))
    for line in lines:
        for clause in re.split(r"[。！？；\n]", line):
            part = re.sub(r"\s+", "", unicodedata.normalize("NFKC", clause))
            if len(part) < 9 or part not in current:
                continue
            if any(term in reply for term in re.findall(r"(?=([\u3400-\u9fff]{3}))", part)
                   if not re.search(r"[你我的这那是在有了也着给能就到和]", term)):
                return True
    return False


# A tap continues the specific subject. All strings and gestures are local and
# predefined, so even the private-chat path can produce a playful response.
_LINES = {
    "debug": (
        "curious", "recheck", "又来捉虫啦？我趴在旁边，等它探头。",
        "放大镜借你。藏得再好也总会露个尾巴。",
        "这种找半天的问题，最怕它一看有人来就好了。",
        "一起找", "我守着复现那一步。它敢再来一次，我就瞪它。"),
    "success": (
        "proud", "dance", "过啦！刚才憋着的那声好耶，现在可以喊了。",
        "等到通过这两个字，我的尾巴都翘起来了。",
        "这次过了。奖励自己一个心安理得的懒腰？",
        "击个掌", "啪！这下算正式庆祝过了。"),
    "color": (
        "curious", "peek", "选配色我有私心。海水那一票先记我名下。",
        "挑颜色的话，银蓝色在我这儿有主场优势。",
        "把两种颜色隔远点看，我赌你会先瞄一眼喜欢的那个。",
        "听听你的", "耐看最重要。毕竟要天天见面，跟我一样。"),
    "compare": (
        "curious", "recheck", "做对比得把名字遮起来，不然我怕我偏心。",
        "我想先盲选一回，最后再揭晓参数。",
        "参数要打成平手了，我就投日常用起来省心的那个。",
        "你最看重啥", "平时最常用的那一项。少一次小别扭，天天都能赚到。"),
    "design": (
        "curious", "peek", "要是我再挪近一点，能看出差的那一个像素吗？",
        "我想拉远一点看，哪块最显眼一下就知道了。",
        "盯细节盯久了，连自己的头像都想挪两格。",
        "你来选", "我投第一眼就顺眼的那个。盯久了容易全选。"),
    "choose": (
        "amused", "think", "选一个就这么难吗？……我怎么也选不出了。",
        "我有个偏心的办法。抛硬币，听听落地前心里在喊哪个。",
        "我最会做选择题了。能多选吗？",
        "只能选一个", "那就挑没选它会偷偷惦记的那个。"),
    "check": (
        "curious", "waiting", "跑测试的时候，我连筷子都放轻了。",
        "等结果这几秒，尾巴都忍不住跟着倒数。",
        "我有个迷信。盯着测试看，它就故意慢一点。",
        "一起等", "行，我负责不眨眼。……刚才那下不算。"),
    "code": (
        "curious", "dictionary", "这一排括号，少一只我都想替它找家长。",
        "代码看久了，连我的尾巴都想卷成右括号。",
        "写代码最有仪式感的一刻，敲下最后一个右括号。",
        "当我的小黄鸭", "嘎。先讲讲这段本来要做什么？"),
    "build": (
        "happy", "understood", "改功能这段我爱看。等我端碗饭过来。",
        "新点子落到代码里，有点像看一颗蛋慢慢裂开。",
        "我猜最让人上头的，是改完以后第一次点开它。",
        "等会儿验收", "好，我把小红花藏身后，等它跑起来。"),
    "draft": (
        "curious", "dictionary", "写东西怎么比吃饭难。第一口我可从来没犹豫过。",
        "我喜欢改稿时突然找到那个刚刚好的词。",
        "有些句子在脑子里挺顺，打出来就开始闹脾气。",
        "帮我读读", "先轻声念一遍，最想换气的地方就留个逗号。"),
    "video": (
        "amused", "peek", "我就想看一眼，结果脑子里已经开始循环了。",
        "碰上喜欢的镜头，我能把那两秒翻来覆去看好几遍。",
        "再放一次？刚才光顾着看细节了。",
        "前排留个位", "坐好啦。我连尾巴都收起来了，不挡画面。"),
    "sheet": (
        "curious", "recheck", "这么多小格子，给我留一格装白饭行吗？",
        "我看表格的时候，特别想给最重要的那格镶个金边。",
        "看到格子排这么齐，心里莫名舒服了一点。",
        "留一格给你", "这一格归我。内容就填「今天也有进展」。"),
    "plan": (
        "happy", "understood", "排计划的时候，午饭这项我可以全权负责。",
        "清单最底下能不能留个空，给临时冒出来的好点子？",
        "我喜欢把最小的事排在前面，先赚一个漂亮的钩。",
        "加一项休息", "同意！这项我可以陪你一起完成。"),
    "work": (
        "curious", "peek", "我在旁边等下一步，尾巴倒先动起来了。",
        "等它忙完的工夫，够我把翅膀抻一抻了。",
        "我赌你也想直接跳到出结果那一行。",
        "伸个懒腰", "一起伸——好，再把肩膀放下来。"),
    "question": (
        "curious", "think", "这问号把我的尾巴也给勾弯了。",
        "有的问题刚问出口，答案就自己冒出来一半了。",
        "这个问号，勾得我也想等个下文。",
        "有答案了吗", "我先按住抢答的爪子，等你们聊完。"),
    "read": (
        "curious", "dictionary", "读到哪儿了？我这尾巴还能临时当个书签。",
        "这么一大段，读到喜欢的句子我就想给它画颗星。",
        "我喜欢边读边给每一段偷偷起个小标题。",
        "借个书签", "夹好啦。别合太快，我还没把尾巴抽回来。"),
    "discuss": (
        "curious", "think", "我也想凑个脑袋。万一碰出个好点子呢？",
        "我喜欢听两种想法碰在一起，偶尔真会冒小火花。",
        "聊着聊着突然想通的那一下，特别过瘾。",
        "坐近一点", "挪过来了。留个小角落就好。"),
}


def variants(kind: str, host: str, tone: str) -> list[Reaction]:
    if kind not in _LINES:
        return []
    mood, pose, fish, dragon, shared, button, answer = _LINES[kind]
    main = fish if host == "deepseekharness" else dragon
    lines = [shared, main] if tone in {"dry", "cool"} else [main, shared]
    if tone == "quiet":
        return [Reaction("陪你一会儿。", mood, pose, emote_only=True)]
    return [Reaction(line, mood, pose, button, answer, "amused" if kind in {"choose", "check"} else "happy")
            for line in lines]


def fallback(text: str, *, chat: bool, app: str) -> str:
    """Use observable structure only when the normal reading produced nothing suitable."""
    if blocked(text) or routine(text):
        return ""
    if app in _WORKBENCH and len(re.findall(r"[\u3400-\u9fff]", text)) >= 32:
        return "discuss"
    if not chat and len(re.findall(r"[\u3400-\u9fff]", text)) >= 70 and re.search(r"[。！？；]", text):
        return "read"
    return ""
