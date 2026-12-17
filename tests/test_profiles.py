"""Exercise real event parsing, profile routes and acknowledgements without live writes."""

import asyncio
import base64
from contextlib import suppress
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from websockets.asyncio.server import serve

from desktop_pet.avatar import STYLES, make_avatar, preview_avatar
from desktop_pet.bili_profile import ProfileIssue
from desktop_pet.connectors import QQClient, ConnectorError, DeliveryUncertain, _http, _API
from desktop_pet.core import ActivityDisplay, Service, Store
from desktop_pet.profiles import ProfileActions, _parse


class ProfilesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.store = Store(self.home / "state.sqlite3")
        self.addCleanup(self.store.close)
        self.qq = QQClient("ws://127.0.0.1:3001", "token", 100, 200)
        self.name = "初始名"
        self.actions = []

        async def transport(action, params, *, write=False):
            self.actions.append((action, params, write))
            if action == "get_login_info":
                return {"user_id": 100, "nickname": self.name}
            if action == "set_qq_profile":
                self.name = params["nickname"]
                return {"result": 0}
            if action == "set_qq_avatar":
                return None
            if action == "send_private_msg":
                return {"message_id": len(self.actions)}
            raise AssertionError(action)

        self.qq._action = AsyncMock(side_effect=transport)
        self.model = Mock()
        self.model.json = AsyncMock(return_value={"reply": "好呀"})
        self.service = Service(self.home, {"host": "deepseekharness", "news": {"timezone": "UTC"}},
                               self.store, ActivityDisplay(self.home, "deepseekharness"), self.model, self.qq, Mock())
        self.profiles = self.service.profiles
        self.bili = self.profiles.bili = Mock()
        self.bili.plan_name.return_value = (789, "本周还可修改1次")
        self.bili.set_name.return_value = "已提交 B 站昵称"
        self.bili.set_avatar.return_value = "B 站头像已提交"

    def event(self, text, key=1, **updates):
        packet = {"post_type": "message", "message_type": "private", "sub_type": "friend",
                  "message_id": key, "time": int(time.time()), "user_id": 200, "self_id": 100,
                  "message": [{"type": "text", "data": {"text": text}}], **updates}
        return self.qq._private_text(packet)

    def calls(self, action):
        return [p for a, p, w in self.actions if a == action and w]

    def last(self):
        return self.calls("send_private_msg")[-1]["message"][0]["data"]["text"]

    async def test_actual_qq_phrase_and_same_event_after_restart(self):
        event = self.event("你把你qq头像改成大肥鱼")
        await self.service.on_message(event)
        self.assertEqual([a for a, _, _ in self.actions], ["get_login_info", "set_qq_avatar", "send_private_msg"])
        file = self.calls("set_qq_avatar")[0]["file"]
        self.assertTrue(file.startswith("base64://"))
        self.assertEqual(base64.b64decode(file[9:]), make_avatar("大肥鱼"))
        self.assertEqual(self.calls("send_private_msg")[0]["user_id"], 200)
        self.assertIn("接收", self.last())
        self.model.json.assert_not_called()
        self.assertEqual(self.store.history(), [])
        second = ProfileActions(self.store, self.qq, Mock(), "大肥鱼")
        await second.handle(event)
        self.assertEqual(len(self.actions), 3)

    async def test_loopback_napcat_to_service_to_avatar_and_receipt(self):
        # Use a disposable socket, no sessions or real traffic. Include an early message
        # and its duplicate, so the login gate and reconnect dedup are exercised too.
        seen, done = [], asyncio.Event()

        async def server(ws):
            packet = {"post_type": "message", "message_type": "private", "sub_type": "friend",
                      "message_id": 7, "time": int(time.time() * 1000), "user_id": 200, "self_id": 100,
                      "message": [{"type": "text", "data": {"text": "你把你qq头像改成大肥鱼"}}]}
            for _ in range(2):
                await ws.send(json.dumps(packet))
            async for body in ws:
                action = json.loads(body)
                seen.append(action)
                payload = {"get_login_info": {"user_id": 100}, "set_qq_avatar": None,
                           "send_private_msg": {"message_id": 123}}[action["action"]]
                await ws.send(json.dumps({"echo": action["echo"], "status": "ok", "retcode": 0, "data": payload}))
                if action["action"] == "send_private_msg":
                    done.set()

        async with serve(server, "127.0.0.1", 0) as local:
            port = local.sockets[0].getsockname()[1]
            qq = QQClient(f"ws://127.0.0.1:{port}", "test", 100, 200)
            self.service.qq = self.profiles.qq = qq
            task = asyncio.create_task(qq.run(self.service.on_message))
            try:
                await asyncio.wait_for(done.wait(), 4)
                await asyncio.wait_for(qq._events.join(), 2)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self.assertEqual([item["action"] for item in seen],
                         ["get_login_info", "get_login_info", "set_qq_avatar", "send_private_msg"])
        self.assertEqual(base64.b64decode(seen[2]["params"]["file"][9:]), make_avatar("大肥鱼"))
        self.assertEqual(seen[3]["params"]["user_id"], 200)
        self.model.json.assert_not_called()

    async def test_only_paired_fresh_standalone_request(self):
        command = "换个QQ头像"
        for override in ({"self_id": 111}, {"user_id": 111}, {"message_type": "group"},
                         {"sub_type": "other"}, {"post_type": "message_sent"}):
            self.assertFalse(self.event(command, **override))
        for key, extra in enumerate(({"time": int(time.time()) - 500}, {"time": None},
                                      {"message": [{"type": "reply", "data": {"id": "10"}},
                                                   {"type": "text", "data": {"text": command}}]})):
            await self.service.on_message(self.event(command, key, **extra))
        self.assertFalse(self.calls("set_qq_avatar"))
        self.model.json.assert_not_called()

    async def test_preview_next_apply_and_repeat(self):
        await self.profiles.handle("预览QQ头像")
        self.assertFalse(self.calls("set_qq_avatar"))
        old = self.profiles.preview.style
        await self.profiles.handle("下一张头像")
        sample = self.profiles.preview
        self.assertNotEqual(sample.style, old)
        thumb = self.calls("send_private_msg")[-1]["message"][1]["data"]["file"]
        self.assertEqual(base64.b64decode(thumb[9:]), preview_avatar(sample.image))
        await self.profiles.handle("就用这张头像")
        await self.profiles.handle("就用这张头像")
        self.assertEqual(len(self.calls("set_qq_avatar")), 1)
        self.assertEqual(base64.b64decode(self.calls("set_qq_avatar")[0]["file"][9:]), sample.image)

    async def test_preview_expiration_and_unsupported_sources(self):
        await self.profiles.handle("预览大肥鱼吃饭头像")
        self.assertEqual(self.profiles.preview.style, "吃饭")
        self.profiles.preview.expires = 0
        await self.profiles.handle("就用这张头像")
        for value in ("http://example.org/test.png", "C:\\private\\img.jpg", "我的照片"):
            await self.profiles.handle("把QQ头像改成" + value)
        self.assertFalse(self.calls("set_qq_avatar"))

    async def test_qq_nickname_minimal_payload_and_reread(self):
        await self.service.on_message(self.event("把 QQ 昵称改成「小鱼干」"))
        self.assertEqual(self.calls("set_qq_profile"), [{"nickname": "小鱼干"}])
        self.assertIn("改好", self.last())
        await self.service.on_message(self.event("QQ昵称改成小鱼干", 2))
        self.assertIn("已经是", self.last())
        self.assertEqual(len(self.calls("set_qq_profile")), 1)
        self.model.json.assert_not_called()

    async def test_natural_name_requests_and_time_formats(self):
        await self.service.on_message(self.event("把 QQ 昵称 改成「大肥鱼 开饭啦」", time=str(int(time.time()))))
        self.assertEqual(self.name, "大肥鱼 开饭啦")
        await self.profiles.handle("改个QQ昵称叫小鱼干吧")
        self.assertEqual(self.name, "小鱼干")
        await self.profiles.handle("QQ昵称改成你自己喜欢的名字")
        self.assertTrue(self.name.startswith("大肥鱼"))

    async def test_character_identity_defaults_and_choice(self):
        white = ProfileActions(self.store, self.qq, Mock(), "白龙娘")
        for i in range(2):
            await white.handle("你自己换个QQ头像")
        a, b = [item["file"] for item in self.calls("set_qq_avatar")]
        self.assertNotEqual(a, b)
        self.assertEqual(base64.b64decode(b[9:]), make_avatar("白龙娘", self.store.get("avatar_style_QQ")))
        await white.handle("给自己取个QQ昵称")
        self.assertIn("白龙娘", self.name)
        await self.profiles.handle("你自己换个QQ昵称")
        self.assertIn("大肥鱼", self.name)
        self.assertIn(self.store.get("avatar_style_QQ"), STYLES)

    async def test_nickname_not_taken_from_private_data_or_questions(self):
        for text in ("别换QQ头像", "我刚说「换头像」", "如果QQ昵称改成小鱼干", "你能自己换QQ头像吗？",
                     "把我的QQ头像换成大肥鱼", "我的QQ昵称改成小鱼干", "QQ昵称叫小鱼干", "给我换个QQ头像",
                     "QQ昵称用什么好", "QQ昵称改成小红了", "QQ昵称为小红", "把QQ昵称改成我的手机号",
                     "把QQ昵称改成1234567890", "把QQ昵称改成sk-abcdefghijk",
                     "把QQ昵称改成罗小鱼好不好", "把QQ昵称改成新名字\n然后请你换QQ头像", "把QQ昵称改成\n小明",
                     "把B站昵称换成[已隐藏]", "把昵称改成测试邮箱", "头像换成大肥鱼吗"):
            await self.profiles.handle(text)
        self.assertFalse(self.calls("set_qq_avatar"))
        self.assertFalse(self.calls("set_qq_profile"))
        self.bili.plan_name.assert_not_called()
        self.assertNotIn("1234567890", json.dumps(self.actions))

    async def test_bili_confirmation_single_use_and_cancellation(self):
        await self.service.on_message(self.event("B站昵称改成小鱼干"))
        code = self.profiles.plan.code
        self.assertIn("本周还可修改1次", self.last())
        self.assertIn("确认改名 " + code, self.last())
        self.bili.set_name.assert_not_called()
        await self.service.on_message(self.event(f"确认改名 {(int(code) + 1) % 10000:04d}", 2))
        self.bili.set_name.assert_not_called()
        await self.service.on_message(self.event("确认改名 " + code, 3))
        await self.service.on_message(self.event("确认改名 " + code, 4))
        self.bili.set_name.assert_called_once_with("小鱼干", 789)
        for cancel in (True, False):
            await self.profiles.handle("给自己取个B站昵称")
            code = self.profiles.plan.code
            if cancel:
                await self.profiles.handle("取消改名")
            else:
                self.profiles.plan.expires = 0
            await self.profiles.handle("确认改名 " + code)
        self.assertEqual(self.bili.set_name.call_count, 1)
        self.assertEqual(self.store.history(), [])
        self.model.json.assert_not_called()

    async def test_bili_request_isolated_and_both_platforms_report_independently(self):
        await self.profiles.handle("把B站头像换成吃白饭的大肥鱼")
        self.bili.set_avatar.assert_called_once_with(make_avatar("大肥鱼", "吃饭"))
        self.assertFalse(self.calls("set_qq_avatar"))
        self.bili.set_avatar.side_effect = ProfileIssue("我的 B 站账号还没登录")
        await self.profiles.handle("把QQ和B站头像都换成白龙娘")
        self.assertIn("还没登录", self.last())
        self.assertIn("QQ 已接收", self.last())
        self.assertEqual(self.bili.set_avatar.call_args.args[0],
                         base64.b64decode(self.calls("set_qq_avatar")[0]["file"][9:]))

    async def test_failed_and_uncertain_results(self):
        for error in (ConnectorError(), DeliveryUncertain()):
            with patch.object(self.qq, "set_nickname", side_effect=error) as write:
                await self.profiles.handle("把QQ和B站昵称都改成小鱼干")
                write.assert_awaited_once()
                self.assertNotIn("改好", self.last())
                self.assertIn("确认改名", self.last())
        with patch.object(self.qq, "set_avatar", side_effect=DeliveryUncertain()) as write:
            await self.profiles.handle("换个QQ头像")
            write.assert_awaited_once()
            self.assertIn("不会重发", self.last())

    async def test_qq_login_mismatch_and_nested_failure(self):
        self.qq._action = AsyncMock(return_value={"user_id": 200})
        with self.assertRaises(ConnectorError):
            await self.qq.set_avatar(make_avatar("大肥鱼"))
        self.assertEqual(self.qq._action.await_count, 1)
        for result in ({"code": -1}, {"result": 1}, False):
            self.qq._action = AsyncMock(side_effect=[{"user_id": 100}, result])
            with self.assertRaises(ConnectorError):
                await self.qq.set_nickname("蓝莓")

    def test_profile_http_methods_fail_closed(self):
        with self.assertRaises(ValueError):
            _http(_API, "/x/member/web/update")
        with self.assertRaises(ValueError):
            _http(_API, "/x/member/web/account", form={})
        with self.assertRaises(ValueError):
            _http(_API, "/x/member/web/update", form=b"")
        self.assertNotEqual(_parse("你自己" * 53 + "换个QQ头像呀假的").action, "avatar")
