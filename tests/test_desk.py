from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.panel import PanelData, PanelServer
from desktop_pet.settings import initial_settings


class DeskTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.store = Store(self.home / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.host = "deepseekharness"
        self.config = initial_settings(self.host)
        self.qq = SimpleNamespace(connected=True, send=AsyncMock())
        self.model = SimpleNamespace(json=AsyncMock(return_value={"reply": "它叫芝麻。"}))
        self.service = Service(self.home, self.config, self.store, ActivityDisplay(self.home, self.host),
                               self.model, self.qq, object())
        self.panel = PanelData(self.home, self.config, self.store)

    async def test_memory_management_does_not_copy_sensitive_text_to_chat_or_public_data(self):
        await self.service.on_message("请记住：我的猫叫芝麻")
        await self.service.on_message("记忆列表")
        self.assertFalse(self.store.history())
        self.model.json.assert_not_called()
        self.assertNotIn("芝麻", repr(self.panel.snapshot()))
        self.assertIn("芝麻", repr(self.panel.snapshot(private=True)["memories"]))
        await self.service.on_message("还记得我家猫叫什么吗")
        self.assertIn("我的猫叫芝麻", repr(self.model.json.await_args))
        self.panel.change({"action": "forget", "id": 1})
        self.assertFalse(self.service.memories.items())
        self.assertNotIn("我的猫叫芝麻", repr(self.service._private_chat_context("还记得我家猫叫什么吗")))

    async def test_chat_and_panel_focus_share_state_and_allow_due_reminders(self):
        self.panel.change({"action": "focus", "value": 25})
        self.assertFalse(self.service._background_ready())
        await self.service.on_message("20分钟后提醒我补水")
        [task] = self.panel.snapshot()["reminders"]
        self.assertEqual(task["text"], "补水")
        with patch("desktop_pet.reminders.time.time", return_value=task["due_at"] + 1):
            self.assertIn("补水", await self.service.reminders.deliver(self.qq))
        self.assertEqual(self.panel.snapshot()["reminders"], [])
        await self.service.on_message("结束专注")
        self.assertFalse(self.panel.snapshot()["focus_until"])
        self.model.json.assert_not_called()

    async def test_numbered_sources_survive_read_and_support_comparison(self):
        works = [{"id": "BV123456789" + str(i), "url": "https://www.bilibili.com/video/BV123456789" + str(i),
                  "title": f"第{i}个作品", "summary": f"解说内容{i}", "kind": "video"} for i in (1, 2)]
        self.service.videos.remember(works)
        await self.service.on_message("把第二条的链接发我")
        self.assertIn(works[1]["url"], self.qq.send.await_args.args[0])
        self.model.json.assert_not_called()
        await self.service.on_message("第二条讲了什么")
        self.assertEqual(len(self.service.videos.items()), 2)
        self.assertEqual(self.store.get("last_work")["url"], works[1]["url"])
        await self.service.on_message("对比第一条和第二条")
        for work in works:
            self.assertIn(work["summary"], repr(self.model.json.await_args))
            self.assertIn(work["url"], self.qq.send.await_args.args[0])
        await self.service.on_message("收藏这条")
        self.assertEqual(self.panel.snapshot()["saved"][0]["url"], works[1]["url"])
        await self.service.on_message("取消收藏 #1")
        self.assertFalse(self.panel.snapshot()["saved"])

    async def test_daily_digest_and_settings_are_local(self):
        self.service.journal.record("bilibili", "discovery", "《今天的动画》原来是手绘。",
                                    url="https://www.bilibili.com/video/BV1234567890")
        await self.service.on_message("今天小结")
        self.assertIn("逛了 1 条作品", self.qq.send.await_args.args[0])
        await self.service.on_message("最近评论记录")
        self.assertIn("评论回执", self.qq.send.await_args.args[0])
        self.model.json.assert_not_called()
        self.panel.change({"action": "topics", "value": ["二次元", "科技"]})
        self.assertIn("二次元、科技", self.service.describe_settings())
        with self.assertRaises(ValueError):
            self.panel.change({"action": "switch", "key": "comments", "value": True})
        with self.assertRaises(ValueError):
            self.panel.change({"action": "save", "value": "https://example.org/redirect"})
        self.panel.change({"action": "news", "value": "08:30"})
        self.assertEqual(self.store.get("news")["time"], "08:30")
        self.panel.change({"action": "reset", "value": 6})
        self.assertEqual(self.store.get("codex_reset_watch")["interval_hours"], 6)
        self.assertFalse(self.panel.snapshot()["controls"]["comments"])

    def test_loopback_session_is_required_and_never_discloses_qq_history(self):
        self.store.record_turn("私聊秘密", "助手私聊原文")
        self.panel.memories.add("我喜欢草莓冰淇淋")
        with PanelServer(self.home, self.config) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                def call(path, key="", origin=None):
                    conn = HTTPConnection(server.address, timeout=3)
                    headers = {"X-Pet-Key": key}
                    if origin:
                        headers["Origin"] = origin
                    conn.request("GET", path, headers=headers)
                    response = conn.getresponse()
                    payload = json.loads(response.read())
                    conn.close()
                    return response.status, payload

                self.assertEqual(call("/api/private")[0], 403)
                self.assertEqual(call("/api/private", server.key, "https://example.net")[0], 403)
                status, data = call("/api/overview", server.key)
                self.assertEqual(status, 200)
                self.assertNotIn("私聊秘密", repr(data))
                self.assertNotIn("草莓冰淇淋", repr(data))
                self.assertIn("草莓冰淇淋", repr(call("/api/private", server.key)))
            finally:
                server.shutdown()
                worker.join(timeout=2)
