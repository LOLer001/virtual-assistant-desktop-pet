from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from desktop_pet.connectors import ConnectorError, DeliveryUncertain
from desktop_pet.reminders import Reminders


_ZONE = ZoneInfo("Asia/Shanghai")


def _time(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=_ZONE).timestamp()


class ReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "reminders.db"
        self.tasks = self.open_db()
        self.qq = SimpleNamespace(connected=True, send=AsyncMock())
        self.clock = self.enterContext(patch("desktop_pet.reminders.time.time", return_value=_time(18, 17, 30)))

    def open_db(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return Reminders(db, _ZONE)

    def test_natural_times_and_calendar_orders(self):
        for command, expected, repeat in (
            ("20分钟后提醒我喝水", _time(18, 17, 50), "一次"),
            ("再过半个小时提醒我下楼", _time(18, 18), "一次"),
            ("过十分钟提醒我合上电脑", _time(18, 17, 40), "一次"),
            ("一个半小时后提醒我开会", _time(18, 19), "一次"),
            ("半小时后提醒我休息", _time(18, 18), "一次"),
            ("今晚七点半提醒我拿快递", _time(18, 19, 30), "一次"),
            ("提醒我明天早上八点半吃早饭", _time(19, 8, 30), "一次"),
            ("后天 15：20 提醒我还书", _time(20, 15, 20), "一次"),
            ("工作日上午9点提醒我上班", _time(21, 9), "工作日"),
            ("每周一上午9点提醒我开会", _time(21, 9), "每周一"),
            ("每个工作日下午三点提醒我起来走走", _time(21, 15), "工作日"),
            ("每周一到周五早上九点提醒我工作", _time(21, 9), "工作日"),
            ("每天早上8点提醒我吃饭", _time(19, 8), "每天"),
            ("提醒我下周五晚上8点去超市", _time(25, 20), "一次"),
        ):
            with self.subTest(command=command):
                self.assertIn("记好了", self.tasks.handle(command))
                row = max(self.tasks.upcoming(), key=lambda item: item["id"])
                self.assertEqual((row["due_at"], row["repeat"]), (expected, repeat))
        self.assertEqual(self.tasks.upcoming(1)[0]["text"], "合上电脑")

    def test_list_cancel_and_duplicate_request_survive_reopen(self):
        self.assertIn("#1", self.tasks.handle("明天8点提醒我开会"))
        after_restart = self.open_db()
        self.assertIn("#1", after_restart.handle("明天8:00提醒我开会"))
        self.assertEqual(len(after_restart.upcoming()), 1)
        self.assertIn("开会", after_restart.handle("查看提醒"))
        self.assertIn("已取消", self.tasks.handle("取消提醒 #1"))
        self.assertFalse(after_restart.cancel(1))
        self.assertEqual(after_restart.upcoming(), [])
        self.assertIn("#2", after_restart.handle("每天8点提醒我出门"))

    def test_leaves_other_plugins_alone_and_rejects_invalid_or_sensitive_reminders(self):
        for text in ("每隔6小时去https://codex-reset.com/检查重置消息", "每天8:30给我整理最新的新闻表",
                     "停止Codex重置提醒", "打开主动聊天", "你刚才为什么提醒我关窗？", "给我讲讲闹钟的原理"):
            self.assertEqual(self.tasks.handle(text), "")
        for text in ("今天上午8点提醒我开会", "明天26点提醒我喝水", "0分钟后提醒我出门", "半小时后提醒我",
                     "今晚十点提醒我密码：test-example", "今晚十点提醒我[已隐藏]", "20分钟后提醒我替换sk-testcredential"):
            self.assertTrue(self.tasks.handle(text))
        self.assertEqual(self.tasks.upcoming(), [])

    async def test_offline_one_shot_catches_up_once_after_restart(self):
        self.tasks.handle("20分钟后提醒我喝水")
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.qq.connected = False
        self.clock.return_value = _time(18, 21)
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.qq.connected = True
        self.assertIn("喝水", await self.open_db().deliver(self.qq))
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.qq.send.assert_awaited_once()
        self.assertIn("原定", self.qq.send.await_args.args[0])

    async def test_overdue_recurrences_skip_missed_occurrences(self):
        self.tasks.handle("工作日18点提醒我关灯")
        self.tasks.handle("每周一上午9点提醒我开会")
        self.tasks.handle("每天早上8点提醒我吃早饭")
        self.clock.return_value = _time(26, 10)
        for _ in range(3):
            self.assertTrue(await self.tasks.deliver(self.qq))
        self.assertEqual({row["repeat"]: row["due_at"] for row in self.tasks.upcoming()},
                         {"工作日": _time(28, 18), "每周一": _time(28, 9), "每天": _time(27, 8)})
        self.assertEqual(await self.tasks.deliver(self.qq), "")

    async def test_claim_precedes_network_and_uncertain_delivery_is_never_replayed(self):
        self.tasks.handle("30分钟后提醒我出门")
        self.clock.return_value = _time(18, 18)

        async def lose_ack(_message):
            other = SimpleNamespace(connected=True, send=AsyncMock())
            self.assertEqual(await self.open_db().deliver(other), "")
            other.send.assert_not_awaited()
            raise DeliveryUncertain("connection interrupted")

        self.qq.send.side_effect = lose_ack
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.assertEqual(await self.open_db().deliver(self.qq), "")
        self.qq.send.assert_awaited_once()

    async def test_definite_rejection_retries_unless_cancelled(self):
        self.tasks.handle("每天18点提醒我喝水")
        self.clock.return_value = _time(18, 18)
        self.qq.send.side_effect = ConnectorError("rejected")
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.assertEqual(await self.open_db().deliver(self.qq), "")
        self.qq.send.assert_awaited_once()
        self.clock.return_value += 61
        self.qq.send.side_effect = None
        self.assertIn("喝水", await self.tasks.deliver(self.qq))
        self.assertEqual(self.tasks.upcoming()[0]["due_at"], _time(19, 18))

        async def reject_after_cancel(_reply):
            self.assertTrue(self.open_db().cancel(1))
            raise ConnectorError("rejected")

        self.qq.send.side_effect = reject_after_cancel
        self.clock.return_value = _time(19, 18)
        self.assertEqual(await self.tasks.deliver(self.qq), "")
        self.assertEqual(self.tasks.upcoming(), [])
