"""Conversation starters for lively mode, based on verifiable foreground activity.

Chat and workbench text is evidence only. Its contents are never interpolated
into a reaction, sent to a remote model, or handed to a desktop action.
"""

from __future__ import annotations

import re
import unicodedata

from .desktop_reactions import blocked


_WORKBENCH = {"codex.exe", "chatgpt.exe", "claude.exe", "cursor.exe", "code.exe", "devenv.exe",
              "idea64.exe", "pycharm64.exe", "studio64.exe", "windowsterminal.exe", "windsurf.exe"}
_RECEIPT = re.compile(
    r"文件已收到|已收到文件|收到[。，!！ ]*(谢谢|多谢|好的|辛苦)|^(好的|已收悉|已读|知道了|收到|确认收到)[。！!~ ]*$|"
    r"系统通知|日程通知|会议通知|确认会议|核对会议|无需回复|自动回复|消息已撤回|已读回执|"
    r"收件成功|请查收|签到成功|快递通知|扫码|转账|付款|个人资料|隐私设置")
_CLUTTER = re.compile(r"工具栏|导航栏|菜单栏|自动关闭|状态栏|点击重试|读不到|签名验证|暂未连接|侧边栏|[�]")
_CODE = re.compile(
    r"^\s*(?:async\s+def |def\s+\w+(?:[ _]\w+){0,3}\s*[(（]|function\s+\w+\(|(?:public|static|private)\s+(?:class|void|final) |"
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


_PLAYERS = {"vlc.exe", "mpv.exe", "potplayermini64.exe", "potplayermini.exe", "mpc-hc64.exe",
            "wmplayer.exe", "bilibili.exe", "filmsandtv.exe"}
_MUSIC = {"cloudmusic.exe", "qqmusic.exe", "kugou.exe", "spotify.exe", "applemusic.exe", "foobar2000.exe"}
_FILES = {"explorer.exe", "files.exe", "totalcmd64.exe", "dopus.exe"}


def pane_activity(app: str, body: str, *, has_frame: bool) -> str:
    """Use controls, never file names, track titles, lyrics or a private conversation."""
    if not has_frame or blocked(body) or routine(body):
        return ""
    if app in _FILES:
        headers = ("名称", "修改日期", "类型", "大小", "Name", "Date modified", "Type", "Size")
        if (sum(label in body for label in headers) >= 2 and len(body.splitlines()) >= 5
                and re.search(r"文件夹|文档|文件类型|folder|document|[.](?:png|jpg|pdf|txt|docx|xlsx)\b", body, re.I)):
            return "files"
    if app in _MUSIC:
        if re.search(r"正在播放|歌曲列表|播放队列|now playing", body, re.I) and re.search(
                r"歌词|单曲|循环|随机播放|收藏|下一首|lyrics|shuffle|\d+\s*:\s*\d+", body, re.I):
            return "music"
    if app in _PLAYERS and (not body or re.search(r"播放|字幕|[0-9]+\s*:\s*[0-9]+", body)):
        return "cinema"
    return ""


def structured_pane(app: str) -> bool:
    return app in _FILES or app in _MUSIC or app in _PLAYERS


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
    if (re.search(r"(?:测试|验证|构建|编译|检查)(?:已经|全都|全部|终于|已|均已|均)?(?:通过|成功)", tail)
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
    if _DOC.search(recent) or _DOC.search(lines[0]):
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
