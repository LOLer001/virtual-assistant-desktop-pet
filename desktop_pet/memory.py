"""Private, explicitly saved facts for one paired QQ conversation."""

from __future__ import annotations

from html import unescape
import re
import sqlite3
import time
import unicodedata

from .command_language import FollowUp, guarded, number, simple_request, text_of
from .workflows import private_input, safe_public_line


_PAGE_SIZE = 16
_CARD_LENGTH = 160
_LIST = re.compile(
    r"(?:请|帮我)?(?:查看|列出|看看|显示)?(?:我的|你的)?(?:记忆(?:卡|列表|清单)?|长期记忆)"
    r"(?:\s*第?([0-9]{1,6})页)?|(?:你)?(?:都)?(?:记住了|记得)(?:关于我|我)?(?:些什么|什么|哪些事|哪些事情)"
)
_ADD = re.compile(r"(?:(?:请你?|你|麻烦你?|帮我)\s*){0,3}(?:记住|记下|记一下|记一笔)\s*[:：，,]?\s*(.+)", re.S)
_NUMBER = r"(?:第\s*)?#?([1-9][0-9]{0,14}|[一二两三四五六七八九十]{1,3})\s*(?:条|号)?"
_CORRECT = re.compile(r"(?:把)?(?:刚才|刚刚|这|那)(?:记的|保存的|的)?(?:那一?|这)?条(?:记忆卡?)?(?:改成|改为|改一下[,，:]?|换成|更新为)(.+)")
_NOTE = re.compile(r"(?:把)?(?P<fact>我.{2,159}?)[,， ]*(?:这件事|这点|这条)?(?:你)?(?:给我|帮我)?(?:记一下|记住|记下来|记在心里|存进记忆卡)")
def _id(match: re.Match) -> int:
    value = match[1] or match[2]
    return int(value) if value.isdecimal() else number(value)
_CARD_ID = rf"(?:记忆(?:卡)?\s*{_NUMBER}|{_NUMBER}\s*记忆(?:卡)?)"
_FORGET = re.compile(rf"(?:请|帮我)?(?:忘掉|忘记|删除|删掉)\s*{_CARD_ID}")
_EDIT = re.compile(rf"(?:请|帮我)?(?:把|将)?\s*{_CARD_ID}\s*(?:改成|改为|换成|更新为)\s*(.+)", re.S)
_SENSITIVE = re.compile(
    r"\[已隐藏\]|密码|口令|密钥|私钥|验证码|令牌|身份证|银行卡|住址|我住在|手机号|电话号|邮箱地址|[账帐]号|"
    r"QQ号|微信号|cookie|sessionid|authorization|bearer|api[\s_-]*key|password|secret|access[\s_-]*token|"
    r"(?:sk|pk|rk)[_-][a-z0-9_-]{8,}|[\w.-]+@[\w.-]+|[a-z0-9_-]{30,}", re.I
)
_INSTRUCTION = re.compile(
    r"\[CQ\s*:|系统(?:提示|指令)|(?:覆盖|无视|忽略|绕过|不要遵守).{0,16}(?:指令|规则|要求|提示|限制)|"
    r"执行命令|运行脚本|(?:代我|替我|自动).{0,8}(?:执行|发送|评论|发布|打开)|"
    r"ignore.{0,20}(?:instructions?|prompts?|rules?)|(?:system|developer)\s*:", re.I
)
_OTHER_REQUEST = re.compile(
    r"提醒我|定时|(?:每天|每日|每周|每隔).{0,12}(?:点|小时|分钟|新闻|发我)|codex(?:-reset\.com|\s*重置)|"
    r"(?:多|少|常|给我|别再)(?:给我)?(?:分享|推荐|推送|发)|主动(?:找我|聊天|分享)|"
    r"(?:开启|关闭|暂停|取消|设置|更改|改成|换成|恢复|调整).{0,10}(?:分享|评论|提及|人设|性格|风格|语气|口吻)|"
    r"(?:以后|今后).{0,8}(?:说话|语气|性格|人设|风格|口吻)|^(?:你要|你得|请你|别忘了|帮我)", re.I
)
_FILLER = re.compile(r"还记得|记不记得|以前|那时候|说过|提过|上回|上次|之前|到底|我家|[我你]的?|什么|[吗呢呀啊了的]")
_NAMED = re.compile(r"我(?:家|的)?([\u3400-\u9fff]{0,8}?)(?:的?名字|名叫|叫)")
_WORD = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
_COMMON = {"喜欢", "不喜", "最爱", "爱喝", "欢喝", "欢吃", "名字"}


def _terms(text: str) -> set[str]:
    words = set()
    if subject := _NAMED.search(text):
        words.add("名字/" + subject[1])
    text = _FILLER.sub(" ", unicodedata.normalize("NFKC", text).casefold())
    for token in _WORD.findall(text):
        if token.isascii():
            if len(token) > 1 and not token.isdecimal():
                words.add(token)
        else:
            words.update(token[i:i + 2] for i in range(len(token) - 1))
    return words


class MemoryBook:
    """Cards live in the host's own database, separately from ordinary chat turns."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.last: FollowUp | None = None
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS memory_card ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE, created_at REAL NOT NULL)"
        )

    @staticmethod
    def validate(text: str) -> str:
        if not isinstance(text, str) or not 2 <= len(text.strip()) <= _CARD_LENGTH:
            return f"未保存，请用 2 到 {_CARD_LENGTH} 个字写一条记忆。"
        normalized = unicodedata.normalize("NFKC", unescape(text))
        if private_input(normalized) != normalized or _SENSITIVE.search(normalized):
            return "未保存，请去掉账号、密码、联系方式等敏感信息。"
        if (not safe_public_line(normalized.strip(), _CARD_LENGTH) or _INSTRUCTION.search(normalized)
                or _OTHER_REQUEST.search(normalized) or any(unicodedata.category(c) in ("Cc", "Cf") for c in normalized)):
            return "未保存，记忆卡适合记录事实和喜好。请把指令、链接或任务单独发给我。"
        return ""

    def items(self) -> list[dict]:
        rows = self.db.execute("SELECT id, text, created_at FROM memory_card ORDER BY id DESC")
        return [{"id": key, "text": text, "created_at": created} for key, text, created in rows]

    def add(self, text: str) -> str:
        if error := self.validate(text):
            return error
        text = text.strip()
        with self.db:
            inserted = self.db.execute(
                "INSERT OR IGNORE INTO memory_card(text,created_at) VALUES (?,?)", (text, time.time())
            )
            if not inserted.rowcount:
                key = self.db.execute("SELECT id FROM memory_card WHERE text=?", (text,)).fetchone()[0]
                return f"未保存重复内容，第 {key} 条已经记过啦。"
        self.last = FollowUp.start("memory", str(inserted.lastrowid))
        return f"记下了，放在第 {inserted.lastrowid} 条记忆里。"

    def edit(self, id: int, text: str) -> str:
        if type(id) is not int or not 0 < id < 2**63:
            return "未保存，请检查记忆编号。"
        if error := self.validate(text):
            return error
        with self.db:
            changed = self.db.execute("UPDATE OR IGNORE memory_card SET text=? WHERE id=?", (text.strip(), id))
            if not changed.rowcount:
                return "未保存，请检查记忆编号和是否与其他记忆重复。"
        self.last = FollowUp.start("memory", str(id))
        return f"改好了，第 {id} 条记忆已经更新。"

    def forget(self, id: int) -> bool:
        if type(id) is not int or not 0 < id < 2**63:
            return False
        with self.db:
            return bool(self.db.execute("DELETE FROM memory_card WHERE id=?", (id,)).rowcount)

    def _list(self, page: int) -> str:
        cards = self.items()
        if not cards:
            return "记忆卡还是空的。可以说「记住我喜欢无糖拿铁」。"
        start = (page - 1) * _PAGE_SIZE
        if start < 0 or start >= len(cards):
            return "没有这一页。发「记忆列表」可以从第一页开始看。"
        lines = [f"{card['id']}. {card['text']}" for card in cards[start:start + _PAGE_SIZE]]
        if start + _PAGE_SIZE < len(cards):
            lines.append(f"发「记忆列表 第{page + 1}页」继续看。")
        return "\n".join(lines)

    def handle(self, incoming: str) -> str:
        previous, self.last = self.last, None
        raw = text_of(incoming)
        message = simple_request(raw)
        if match := _LIST.fullmatch(message):
            return self._list(int(match[1] or 1))
        if re.fullmatch(r"(?:你|你对我|关于我|我)?(?:现在|之前|还|都)*(?:记住|记下|记得|存了)了?(?:我|我的|关于我)?(?:哪些|什么|些啥|啥)(?:事情|事|内容|偏好|记忆)?", message):
            return self._list(1)
        if raw.endswith("?") or message.endswith(("吗", "么", "嘛")):
            return ""
        if guarded(incoming):
            if match := _ADD.fullmatch(message):
                return self.validate(match[1].strip()) or ""
            return ""
        if match := _FORGET.fullmatch(message):
            key = _id(match)
            return f"已经删掉第 {key} 条记忆。" if self.forget(key) else "没找到这条记忆。"
        if match := _EDIT.fullmatch(message):
            return self.edit(_id(match), match[3])
        if previous and previous.active() and (match := _CORRECT.fullmatch(message)):
            return self.edit(int(previous.value), match[1].strip())
        if match := _ADD.fullmatch(message) or _NOTE.fullmatch(message):
            fact = match[1].strip()
            if fact.endswith(("吗", "么", "没")) or fact in {"了", "我", "这件事", "这条"}:
                return ""
            if not (_INSTRUCTION.search(fact) or _SENSITIVE.search(fact)) and _OTHER_REQUEST.search(fact):
                return ""
            return self.add(fact)
        return ""

    def relevant(self, incoming: str) -> list[str]:
        query = _terms(incoming)
        if not query:
            return []
        recalling = re.search(r"记得|记不记得|什么|啥|哪", incoming)
        matches = []
        for card in self.items():
            overlap = query.intersection(_terms(card["text"]))
            specific = overlap - _COMMON
            if specific or (overlap and recalling):
                matches.append((len(specific), len(overlap), card["id"], card["text"]))
        return [text for *_, text in sorted(matches, reverse=True)[:3]]
