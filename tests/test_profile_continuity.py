"""Run paired QQ conversations through Service without touching a live account."""

from hashlib import sha256
from pathlib import Path
import tempfile
import time
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

from desktop_pet.avatar import make_avatar
from desktop_pet.bili_profile import ProfileIssue
from desktop_pet.connectors import QQClient
from desktop_pet.core import ActivityDisplay, Service, Store


_BOTH = "你把你B站和QQ的头像都换成 大肥鱼"
_UNKNOWN = _BOTH + "跳芭蕾"
_FOLLOW_UP = "都换成 吃饭"


class ProfileContinuityTests(unittest.IsolatedAsyncioTestCase):
    def start_chat(self, host="deepseekharness"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        store = Store(home / "state.sqlite3")
        self.addCleanup(store.close)
        self.qq = QQClient("ws://127.0.0.1:3001", "fake-token", 100, 200)
        self.qq.send = AsyncMock()
        self.qq.send_sticker = AsyncMock()
        self.qq.set_avatar = AsyncMock(return_value="QQ 已接收头像。")
        self.qq.set_nickname = AsyncMock(return_value="已提交昵称。")
        model = Mock()
        model.json = AsyncMock(return_value={"reply": "今天阳光不错。"})
        self.service = Service(home, {"host": host, "news": {"timezone": "UTC"}}, store,
                               ActivityDisplay(home, host), model, self.qq, Mock())
        self.bili = self.service.profiles.bili = Mock()
        self.bili.set_avatar.return_value = "B 站已接收头像。"
        self.bili.plan_name.return_value = (123, "本周还可修改一次")
        self.message_id = 0

    async def say(self, text):
        self.message_id += 1
        event = self.qq._private_text({
            "post_type": "message", "message_type": "private", "sub_type": "friend",
            "self_id": 100, "user_id": 200, "message_id": self.message_id, "time": int(time.time()),
            "message": [{"type": "text", "data": {"text": text}}],
        })
        self.assertTrue(event)
        replies = self.qq.send.await_count + self.qq.send_sticker.await_count
        await self.service.on_message(event)
        self.assertGreater(self.qq.send.await_count + self.qq.send_sticker.await_count, replies)
        self.qq.set_nickname.assert_not_called()
        self.bili.plan_name.assert_not_called()
        self.bili.set_name.assert_not_called()

    def assert_avatars(self, *, qq=(), bili=()):
        # Compare every actual upload, including duplicates, without dumping PNGs on failure.
        for platform, calls, expected in (("QQ", self.qq.set_avatar.await_args_list, qq),
                                          ("B站", self.bili.set_avatar.call_args_list, bili)):
            self.assertEqual([sha256(call.args[0]).hexdigest() for call in calls],
                             [sha256(image).hexdigest() for image in expected], platform)

    async def test_compound_character_and_style_change_only_both_avatars(self):
        self.start_chat()
        await self.say(_BOTH + "Q版吃饭")
        meal = make_avatar("大肥鱼", "吃饭")
        self.assert_avatars(qq=[meal], bili=[meal])

    async def test_short_correction_reuses_both_targets_after_unsupported_style(self):
        self.start_chat()
        await self.say(_UNKNOWN)
        self.assert_avatars()
        await self.say(_FOLLOW_UP)
        meal = make_avatar("大肥鱼", "吃饭")
        self.assert_avatars(qq=[meal], bili=[meal])

    async def test_short_correction_keeps_nondefault_character_and_single_platform(self):
        self.start_chat("codex")
        await self.say("把你的B站头像换成大肥鱼跳芭蕾")
        self.assert_avatars()
        await self.say("那换成吃饭")
        self.assert_avatars(bili=[make_avatar("大肥鱼", "吃饭")])

    async def test_no_implied_targets_without_recent_request(self):
        self.start_chat()
        await self.say(_FOLLOW_UP)
        self.assert_avatars()

    async def test_topic_switch_or_cancellation_ends_the_request(self):
        for interruption in ("今天阳光真好", "取消换头像", "算了，不换了"):
            with self.subTest(interruption=interruption):
                self.start_chat()
                await self.say(_UNKNOWN)
                await self.say(interruption)
                await self.say(_FOLLOW_UP)
                self.assert_avatars()

    async def test_bare_style_question_or_negation_never_authorizes_upload(self):
        for text in ("吃饭", "都换成吃饭吗？", "能不能都换成吃饭", "别都换成吃饭", "不要换成吃饭"):
            with self.subTest(text=text):
                self.start_chat()
                await self.say(_UNKNOWN)
                await self.say(text)
                self.assert_avatars()

    async def test_actual_two_messages_do_not_repeat_updates_or_invent_a_name(self):
        self.start_chat()
        await self.say(_BOTH + "Q版吃饭")
        await self.say(_FOLLOW_UP)
        meal = make_avatar("大肥鱼", "吃饭")
        self.assert_avatars(qq=[meal], bili=[meal])
        self.assertIn("没有重复提交", self.qq.send.await_args.args[0])
        self.service.model.json.assert_not_called()

    async def test_asking_about_available_styles_keeps_the_target(self):
        self.start_chat()
        await self.say(_UNKNOWN)
        await self.say("那还有哪些款式？")
        self.assertIn("吃饭", self.qq.send.await_args.args[0])
        await self.say("那两个都换成Q版吃白饭吧")
        meal = make_avatar("大肥鱼", "吃饭")
        self.assert_avatars(qq=[meal], bili=[meal])
        self.service.model.json.assert_not_called()

    async def test_short_correction_preserves_preview_until_explicit_apply(self):
        self.start_chat()
        await self.say("预览B站白龙娘Q版头像")
        await self.say("那换成挥手吧")
        self.assertEqual(self.qq.send_sticker.await_count, 2)
        self.assert_avatars()
        await self.say("就用这张头像")
        self.assert_avatars(bili=[make_avatar("白龙娘", "挥手")])

    async def test_outcome_is_available_to_normal_followups_but_cannot_authorize_actions(self):
        self.start_chat()
        self.service.store.record_turn("换个头像", "我这边改不了头像，得你自己动手。")
        self.bili.set_avatar.side_effect = ProfileIssue("B 站要求在个人中心完成验证。")
        self.service.model.json.side_effect = [
            {"reply": "你说的是两个平台的头像。"}, {"reply": "QQ 收到了，B 站还需要验证。"},
            {"reply": "昵称没动。"}, {"reply": "你想换哪边的头像？"},
        ]
        await self.say(_UNKNOWN)
        await self.say(_FOLLOW_UP)
        for message in ("我说的两个指什么来着？", "这两个都改好了没？", "那昵称呢，你刚才也改了吗？"):
            await self.say(message)
            context = self.service.model.json.await_args.args[1]
            self.assertEqual(context[-1]["content"], message)
            self.assertIn("B 站要求在个人中心完成验证", repr(context))
            self.assertIn("QQ 已接收头像", repr(context))
            self.assertIn("昵称未动", repr(context))
            self.assertNotIn("我这边改不了头像", repr(context))
            self.assertNotIn("跳芭蕾", repr(context))
        self.assertEqual(self.service.model.json.await_count, 3)
        meal = make_avatar("大肥鱼", "吃饭")
        self.assert_avatars(qq=[meal], bili=[meal])
        await self.say("都换成晚安")
        self.assert_avatars(qq=[meal], bili=[meal])

    async def test_session_timeout_and_restart_do_not_restore_write_scope(self):
        self.start_chat()
        await self.say(_UNKNOWN)
        self.service.profiles.topic = replace(self.service.profiles.topic, expires=time.monotonic() - 1)
        await self.say(_FOLLOW_UP)
        await self.say(_UNKNOWN)
        old = self.service
        self.service = Service(old.home, old.settings, old.store, old.display, old.model, self.qq, Mock())
        self.service.profiles.bili = self.bili
        await self.say(_FOLLOW_UP)
        self.assert_avatars()

    async def test_many_proactive_shares_do_not_erase_last_real_conversation(self):
        self.start_chat()
        store = self.service.store
        store.record_turn("我想把生日礼物选成蓝色", "我也更喜欢蓝色。")
        for i in range(30):
            store.record_assistant(f"一条主动分享 {i}")
        await self.say("还记得当时我们选的是什么颜色吗？")
        prompt = self.service.model.json.await_args.args[1]
        self.assertIn("我想把生日礼物选成蓝色", repr(prompt))
        self.assertIn("我也更喜欢蓝色", repr(prompt))
        self.assertIn("一条主动分享 29", repr(prompt))
        self.assertNotIn("一条主动分享 20", repr(prompt))
        self.assertLessEqual(len(prompt), 24)

    async def test_bili_confirmation_code_and_requested_name_stay_out_of_model_context(self):
        self.start_chat()
        await self.service.on_message("把B站昵称改成「蓝色纸飞机」")
        code = self.service.profiles.plan.code
        await self.service.on_message(f"确认改名 {code}？")
        self.service.model.json.assert_not_called()
        self.bili.set_name.assert_not_called()
        prompt = repr(self.service._private_chat_context("刚才那件事进行到哪了？"))
        self.assertIn("尚未提交", prompt)
        self.assertNotIn("蓝色纸飞机", prompt)
        self.assertNotIn(code, prompt)
        self.assertFalse(self.service.store.history())
