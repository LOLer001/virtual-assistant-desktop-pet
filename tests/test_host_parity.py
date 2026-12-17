"""The two hosts share the same QQ workflows but keep separate state and personas."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from openpyxl import load_workbook

from desktop_pet.avatar import make_avatar
from desktop_pet.codex_reset import ResetUpdate
from desktop_pet.connectors import QQText
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.settings import initial_settings


_HOSTS = (("deepseekharness", "大肥鱼"), ("codex", "白龙娘"))
_NOW = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)
_VIDEO = {
    "id": "BV1234567890", "url": "https://www.bilibili.com/video/BV1234567890",
    "title": "用钢琴模拟雨声", "summary": "用钢琴的跳音模仿屋檐下的雨滴。", "kind": "video",
}


class HostParityTests(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.clock = self.enterContext(patch("time.time", return_value=_NOW.timestamp()))

    def service(self, host):
        home = self.root / host
        home.mkdir(exist_ok=True)
        settings = initial_settings(host)
        settings["news"]["timezone"] = "UTC"
        settings["sharing"]["quiet_after_chat"] = 0
        settings["bilibili"].update(allow_comments=True, allow_mentions=True, mention_uid=303)
        store = Store(home / "state.sqlite3")
        self.addCleanup(store.close)
        qq = SimpleNamespace(bot_id=101, peer_id=202, connected=True, send=AsyncMock(),
                             send_sticker=AsyncMock(), send_file=AsyncMock(),
                             set_avatar=AsyncMock(return_value="QQ 已收到头像。"), set_nickname=AsyncMock())
        model = SimpleNamespace(json=AsyncMock(return_value={}))
        bili = SimpleNamespace(discover=Mock(return_value=[_VIDEO]), describe=Mock(return_value=_VIDEO),
                               comment=Mock(return_value=123))
        service = Service(home, settings, store, ActivityDisplay(home, host), model, qq, bili)
        service.profiles.bili = Mock()
        service.profiles.bili.set_avatar.return_value = "B 站已收到头像。"
        return service

    async def test_private_memory_personality_and_focus_survive_reopening(self):
        for host, character in _HOSTS:
            with self.subTest(host=host):
                self.clock.return_value = _NOW.timestamp()
                pet = self.service(host)
                await pet.on_message("把性格改成温柔")
                await pet.on_message(f"记住我家猫叫{character}二号")
                await pet.on_message("20分钟后提醒我补水")
                await pet.on_message("专注25分钟")
                pet.model.json.assert_not_awaited()
                resumed = self.service(host)
                self.assertFalse(resumed._background_ready())
                self.clock.return_value += 20 * 60 + 1
                await resumed.reminders.deliver(resumed.qq)
                self.assertIn("补水", resumed.qq.send.await_args.args[0])
                self.assertFalse(resumed._background_ready())
                await resumed.on_message("结束专注")
                self.assertTrue(resumed._background_ready())
                resumed.model.json.return_value = {"reply": f"记得呀，{character}二号。"}
                await resumed.on_message("还记得我家猫叫什么吗")
                prompt, messages = resumed.model.json.await_args.args
                self.assertIn(f"你叫{character}", prompt)
                self.assertIn("当前语气用「温柔」", prompt)
                self.assertIn(f"我家猫叫{character}二号", repr(messages))
                self.assertEqual(len(resumed.memories.items()), 1)

    async def test_profile_followup_uses_the_active_pet_for_both_platforms(self):
        for host, character in _HOSTS:
            with self.subTest(host=host):
                pet = self.service(host)
                for n, body in enumerate(("把QQ和B站头像都换成滑雪", "那两个都换成Q版吃饭吧")):
                    await pet.on_message(QQText(body, str(n + 1), int(self.clock.return_value), True))
                    if n == 0:
                        pet.qq.set_avatar.assert_not_called()
                        pet.profiles.bili.set_avatar.assert_not_called()
                expected = sha256(make_avatar(character, "吃饭")).digest()
                pet.qq.set_avatar.assert_awaited_once()
                pet.profiles.bili.set_avatar.assert_called_once()
                for action in (pet.qq.set_avatar, pet.profiles.bili.set_avatar):
                    self.assertEqual(sha256(action.call_args.args[0]).digest(), expected)
                pet.qq.set_nickname.assert_not_called()
                pet.profiles.bili.plan_name.assert_not_called()
                pet.profiles.bili.set_name.assert_not_called()
                pet.model.json.assert_not_awaited()

    async def test_daily_news_and_reset_alert_reach_private_chat_once(self):
        for host, _ in _HOSTS:
            with self.subTest(host=host), patch("desktop_pet.core.datetime", wraps=datetime) as dt:
                dt.now.return_value = _NOW
                self.clock.return_value = _NOW.timestamp()
                pet = self.service(host)
                request = "每天早上八点半给我发新闻表"
                pet.model.json.return_value = {
                    "changes": [{"kind": "news_daily", "value": "08:30", "evidence": request}]
                }
                await pet.on_message(request)
                await pet.on_message("每隔6小时查一下codex-reset.com的最新重置消息")
                resumed = self.service(host)
                self.assertEqual(resumed.store.get("news")["time"], "08:30")
                self.assertEqual(resumed.store.get("codex_reset_watch")["interval_hours"], 6)
                rows = [{"title": "科技快讯", "posted": _NOW, "link": "https://example.org/report", "source": "测试报"}]
                with patch("desktop_pet.core.collect_headlines", return_value=rows):
                    self.assertFalse(await resumed.send_news())
                    dt.now.return_value = _NOW + timedelta(minutes=90)
                    self.assertTrue(await resumed.send_news())
                    self.assertFalse(await resumed.send_news())
                resumed.qq.send_file.assert_awaited_once()
                workbook = load_workbook(resumed.qq.send_file.await_args.args[0])
                try:
                    self.assertEqual(workbook.active["D2"].hyperlink.target, rows[0]["link"])
                finally:
                    workbook.close()
                update = ResetUpdate("new", _NOW + timedelta(hours=3), None, "reset", "https://example.org/reset")
                with patch("desktop_pet.core.fetch_reset_updates", return_value=[update]):
                    self.clock.return_value += 6 * 3600
                    self.assertTrue(await resumed.check_reset_watch())
                    self.clock.return_value += 6 * 3600
                    self.assertFalse(await resumed.check_reset_watch())
                resumed.qq.send.assert_awaited_once()
                self.assertIn(update.source_url, resumed.qq.send.await_args.args[0])

    async def test_browse_comment_share_and_save_keep_private_memory_out_of_public_posts(self):
        for host, character in _HOSTS:
            with self.subTest(host=host):
                pet = self.service(host)
                await pet.on_message("请记住：我的猫叫芝麻")
                pet.qq.send.reset_mock()
                pet.model.json.return_value = {
                    "share": True, "share_note": "钢琴跳音像屋檐下的雨滴。",
                    "comment": "这段钢琴跳音像极了雨滴。", "comment_basis": "钢琴", "mention": True,
                }
                await pet.browse()
                await pet.browse()
                pet.bili.comment.assert_called_once()
                self.assertTrue(pet.bili.comment.call_args.kwargs["mention"])
                self.assertNotIn("芝麻", repr(pet.model.json.await_args))
                self.assertNotIn("芝麻", repr(pet.bili.comment.call_args))
                self.assertIn(f"你叫{character}", pet.model.json.await_args.args[0])
                pet.qq.send.assert_awaited_once()
                self.assertIn(_VIDEO["url"], pet.qq.send.await_args.args[0])
                await pet.on_message("收藏这条")
                await pet.on_message("我的收藏夹")
                self.assertIn(_VIDEO["url"], pet.qq.send.await_args.args[0])
                self.assertEqual(pet.model.json.await_count, 1)
