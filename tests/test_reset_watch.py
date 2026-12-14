from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from desktop_pet.codex_reset import ResetUpdate
from desktop_pet.core import ActivityDisplay, Service, Store


_START = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
_REQUEST = ("你现在每隔6小时就去https://codex-reset.com/上看看有没有最新的重置消息，"
            "如果有重置消息比现在时间晚，那就立刻发给我")
_OLD = ResetUpdate(
    "old-reset", _START - timedelta(days=2), None, "reset", "https://x.com/thsottiaux/status/101",
)
_NEW = ResetUpdate(
    "new-reset", _START + timedelta(hours=4), None, "reset", "https://x.com/thsottiaux/status/102",
)
_UPCOMING = ResetUpdate(
    "future-reset", _START - timedelta(hours=1), _START + timedelta(hours=9), "announced",
    "https://x.com/thsottiaux/status/103",
)


class ResetWatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.store = Store(self.home / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.settings = {"host": "deepseekharness", "news": {"timezone": "Asia/Shanghai"}}
        self.model = SimpleNamespace(json=AsyncMock(side_effect=AssertionError("Reset watch needs no model")))
        self.qq = SimpleNamespace(connected=True, send=AsyncMock())
        self.display = ActivityDisplay(self.home, "deepseekharness")
        self.service = self.make_service(self.store)

    def make_service(self, store):
        return Service(self.home, self.settings, store, self.display, self.model, self.qq, object())

    async def test_six_hour_request_creates_a_persisted_schedule_from_qq(self):
        with patch("desktop_pet.core.time.time", return_value=_START.timestamp()):
            await self.service.on_message(_REQUEST)

        schedule = self.store.get("codex_reset_watch")
        self.assertEqual(schedule["interval_hours"], 6)
        self.assertEqual(schedule["since"], _START.timestamp())
        self.assertIsInstance(schedule["next_check_at"], (int, float))
        self.qq.send.assert_awaited_once()
        self.assertRegex(self.qq.send.await_args.args[0], r"6\s*小时")
        self.model.json.assert_not_awaited()

    async def test_status_and_cancellation_recognize_codex_embedded_in_chinese(self):
        with patch("desktop_pet.core.time.time", return_value=_START.timestamp()):
            self.service.configure_reset_watch(6)
            await self.service.on_message("查看Codex重置提醒状态")
            await self.service.on_message("停止Codex重置提醒")

        self.assertRegex(self.qq.send.await_args_list[0].args[0], r"6\s*小时")
        self.assertIsNone(self.store.get("codex_reset_watch"))
        self.model.json.assert_not_awaited()

    async def test_first_poll_skips_old_history_and_next_poll_waits_six_hours(self):
        with (patch("desktop_pet.core.time.time", return_value=_START.timestamp()),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_OLD,)) as fetch):
            self.service.configure_reset_watch(6)
            self.assertFalse(await self.service.check_reset_watch())
            self.assertFalse(await self.service.check_reset_watch())

        fetch.assert_called_once()
        self.qq.send.assert_not_awaited()
        due = self.store.get("codex_reset_watch")["next_check_at"]
        self.assertEqual(due, (_START + timedelta(hours=6)).timestamp())

    async def test_next_poll_sends_new_reset_once_and_restart_retains_due_time(self):
        with (patch("desktop_pet.core.time.time", return_value=_START.timestamp()),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_OLD,))):
            self.service.configure_reset_watch(6)
            await self.service.check_reset_watch()

        next_check = self.store.get("codex_reset_watch")["next_check_at"]
        with (patch("desktop_pet.core.time.time", return_value=next_check + 1),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_OLD, _NEW))):
            self.assertTrue(await self.service.check_reset_watch())

        self.qq.send.assert_awaited_once()
        message = self.qq.send.await_args.args[0]
        self.assertIn(_NEW.source_url, message)
        self.assertNotIn(_OLD.source_url, message)

        saved = self.store.get("codex_reset_watch")
        self.assertGreater(saved["next_check_at"], next_check)
        reopened = Store(self.home / "state.sqlite3")
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get("codex_reset_watch"), saved)
        restarted = self.make_service(reopened)
        with (patch("desktop_pet.core.time.time", return_value=saved["next_check_at"] + 1),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_OLD, _NEW))):
            self.assertFalse(await restarted.check_reset_watch())
        self.qq.send.assert_awaited_once()

    async def test_announced_future_reset_is_not_dropped_by_the_publication_cutoff(self):
        with (patch("desktop_pet.core.time.time", return_value=_START.timestamp()),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_UPCOMING,))):
            self.service.configure_reset_watch(6)
            self.assertTrue(await self.service.check_reset_watch())

        self.qq.send.assert_awaited_once()
        self.assertIn(_UPCOMING.source_url, self.qq.send.await_args.args[0])

    async def test_poll_does_not_consume_an_update_while_qq_is_offline(self):
        due = (_START + timedelta(hours=6)).timestamp()
        self.qq.connected = False
        with (patch("desktop_pet.core.time.time", return_value=due),
              patch("desktop_pet.core.fetch_reset_updates", return_value=(_NEW,)) as fetch):
            initial = self.service.configure_reset_watch(6, since=_START.timestamp())
            self.assertFalse(await self.service.check_reset_watch())
            self.assertEqual(self.store.get("codex_reset_watch"), initial)
            self.qq.send.assert_not_awaited()

            self.qq.connected = True
            self.assertTrue(await self.service.check_reset_watch())

        fetch.assert_called_once()
        self.qq.send.assert_awaited_once()
        self.assertIn(_NEW.source_url, self.qq.send.await_args.args[0])
